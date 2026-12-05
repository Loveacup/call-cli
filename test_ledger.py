"""S14 coordination ledger, single-slot free-form dialogue gate, and ordering tests."""
import contextlib
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from backend_contract import TurnResult
from backends import backend_for
from bridge import Origin, Store
from collab import Collaboration
from omp_bridge import HostBridge
import pulse
import release
from runner import run_task
from fixtures.close_backend import CloseBackend


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _ledger_entries(ledger_obj):
    if isinstance(ledger_obj, list):
        return list(ledger_obj)
    if isinstance(ledger_obj, dict):
        return [dict(entry, command_id=entry.get('command_id', cid)) for cid, entry in ledger_obj.items()]
    raise AssertionError(f'Expected list or dict coordination_ledger, got {type(ledger_obj)!r}')


def _find_ledger_entry(task_or_ledger, cid):
    ledger_obj = (
        task_or_ledger.get('coordination_ledger')
        if isinstance(task_or_ledger, dict) and 'coordination_ledger' in task_or_ledger
        else None
    )
    if ledger_obj is None and not (isinstance(task_or_ledger, dict) and 'id' in task_or_ledger and 'state' in task_or_ledger):
        ledger_obj = task_or_ledger
    if ledger_obj is None:
        return None, 'missing coordination_ledger'
    if isinstance(ledger_obj, list):
        matches = [e for e in ledger_obj if isinstance(e, dict) and e.get('command_id') == cid]
        if len(matches) != 1:
            return None, f'expected 1 entry for {cid!r}, got {len(matches)}'
        return matches[0], None
    if isinstance(ledger_obj, dict):
        if cid not in ledger_obj:
            return None, f'missing {cid!r} in coordination_ledger'
        return ledger_obj[cid], None
    return None, f'unexpected coordination_ledger type {type(ledger_obj)!r}'


def _ledger_entry(task_or_ledger, cid):
    entry, err = _find_ledger_entry(task_or_ledger, cid)
    if err:
        raise AssertionError(err)
    return entry


def _walk_mappings(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_mappings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_mappings(item)


def _assert_entry_safe(testcase, entry, *, forbidden_text=None):
    for mapping in _walk_mappings(entry):
        testcase.assertNotIn('prompt', mapping, f'Ledger entry leaked prompt key: {entry!r}')
        testcase.assertNotIn('state', mapping, f'Ledger entry contains forbidden state key: {entry!r}')
    if forbidden_text:
        testcase.assertNotIn(forbidden_text, json.dumps(entry))


class _PluginCtx:
    profile_name = 'default'
    enabled = True

    def get_config(self, key, default=None):
        return self.enabled if key == 'enabled' else default

    def register_tool(self, **kwargs):
        self.registration = kwargs

    def dispatch_tool(self, name, args, **kwargs):
        if not hasattr(self, 'calls'):
            self.calls = []
        self.calls.append((name, args))
        return json.dumps({'session_id': f'proc-owned-{len(self.calls)}', 'pid': 123, 'notify_on_complete': True})


def _load_plugin():
    import importlib.util
    if 'callcli_plugin' in sys.modules:
        return sys.modules['callcli_plugin']
    spec = importlib.util.spec_from_file_location(
        'callcli_plugin',
        Path(__file__).with_name('__init__.py'),
        submodule_search_locations=[str(Path(__file__).parent)],
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _SurfaceHarness:
    """Uniform adapter over Store, Collaboration, Coordinator, and HostBridge dialogue surfaces."""

    def __init__(self, surface, root):
        self.surface = surface
        self.root = Path(root)
        if surface == 'store':
            self.store = Store(self.root / 'tasks.sqlite3')
            self.origin = Origin('default', 's1', 'k1', 'telegram', 'chat', 't1')
        elif surface == 'collaboration':
            self.collab = Collaboration(self.root / 'tasks.sqlite3', launch=lambda t: None)
            self.client = self.collab.connect('omp')['client_id']
            self.store = self.collab.store
        elif surface == 'coordinator':
            mod = _load_plugin()
            self.ctx = _PluginCtx()
            env = {'HERMES_SESSION_ID': 's1', 'HERMES_SESSION_KEY': 'k1'}
            self.coord = mod.Coordinator(self.ctx, self.root, lambda k, d='': env.get(k, d))
            self.store = mod.Store(self.root / 'call-cli' / 'tasks.sqlite3')
        elif surface == 'host_bridge':
            self.bridge = HostBridge(self.root / 'tasks.sqlite3', launch=lambda t: None)
            self.host = {'session_id': 'native-a', 'agent_id': 'main-a'}
            self.cap = self.bridge.bind(self.host)
            self.store = self.bridge.store
        else:
            raise ValueError(f'Unknown surface: {surface}')

    def start_bound(self, *, blockers=(), questions=()):
        if self.surface == 'store':
            task = self.store.create(self.origin, 'local', 'agy', str(self.root), 'owned', False)
            task = self.store.update(task['id'], state='running', agy_swarm='native', launch_id='launch-1', runner_pid=123)
        elif self.surface == 'collaboration':
            task = self.collab.start(self.client, agent='agy', cwd=str(self.root), prompt='owned')
            task = self.store.update(task['id'], state='running', runner_pid=123)
        elif self.surface == 'coordinator':
            task = self.coord.handle({'action': 'start', 'agent': 'agy', 'cwd': str(self.root), 'prompt': 'owned'})['task']
            task = self.store.update(task['id'], state='running', runner_pid=123)
        else:
            task = self.bridge.handle(
                self.host, self.cap, {'action': 'start', 'agent': 'agy', 'cwd': str(self.root), 'prompt': 'owned'}
            )['task']
            task = self.store.update(task['id'], state='running', runner_pid=123)

        tid = task['id']
        launch_id = task['launch_id']
        self.store.native_input_open(tid, 1, launch_id, 1)
        for token, text in questions:
            self.store.event(tid, token, 'question', text, turn=1, interaction_seq=0)
        if blockers:
            self.store.update(
                tid,
                native_observation={
                    'turn': 1,
                    'input_available': True,
                    'question_ids': [tok for tok, _ in questions],
                    'question_blockers': [
                        {
                            'interaction_seq': seq,
                            'reason': 'incomplete_question',
                            'available_actions': ['observe', 'dialogue', 'cancel'],
                            'blocks_completion': True,
                        }
                        for seq in blockers
                    ],
                },
            )
        return tid, launch_id

    def dialogue(self, tid, **kwargs):
        if self.surface == 'store':
            prompt = kwargs.pop('prompt', '')
            return self.store.dialogue(tid, self.origin, prompt, **kwargs)
        if self.surface == 'collaboration':
            prompt = kwargs.pop('prompt', '')
            return self.collab.dialogue(self.client, tid, prompt, **kwargs)
        payload = {'action': 'dialogue', 'task_id': tid, **{k: v for k, v in kwargs.items() if v is not None}}
        if self.surface == 'coordinator':
            return self.coord.handle(payload)['task']
        return self.bridge.handle(self.host, self.cap, payload)['task']


class FreeFormDialogueGateTests(unittest.TestCase):
    SURFACES = ('store', 'collaboration', 'coordinator', 'host_bridge')

    def test_single_slot_free_form_gate_idempotency_withdraw_and_claim(self):
        for surface in self.SURFACES:
            with self.subTest(surface=surface), tempfile.TemporaryDirectory() as tmp:
                h = _SurfaceHarness(surface, tmp)
                tid, launch_id = h.start_bound()

                first = h.dialogue(tid, prompt='first free', expected_turn=1, command_id='d_free1')
                self.assertEqual(first['commands']['d_free1']['status'], 'accepted')

                # 1(b): Idempotent replay succeeds and returns existing task unchanged.
                replayed = h.dialogue(tid, prompt='first free', expected_turn=1, command_id='d_free1')
                self.assertEqual(replayed, first)
                with self.assertRaises(ValueError):
                    h.dialogue(tid, prompt='changed free', expected_turn=1, command_id='d_free1')

                # 1(a): Second free-form dialogue in same bound turn fails naming d_free1.
                with self.assertRaises(ValueError) as ctx:
                    h.dialogue(tid, prompt='second free', expected_turn=1, command_id='d_free2')
                self.assertIn('d_free1', str(ctx.exception))
                snap = h.store.get(tid)
                self.assertNotIn('d_free2', snap['commands'])
                self.assertEqual(snap['commands']['d_free1']['status'], 'accepted')

                # 1(c) withdraw path: withdrawing d_free1 opens the free-form slot.
                wd = h.dialogue(tid, expected_turn=1, command_id='w_free1', target_command_id='d_free1', withdraw=True)
                self.assertEqual(wd['commands']['d_free1']['status'], 'withdrawn')
                second = h.dialogue(tid, prompt='second free', expected_turn=1, command_id='d_free2')
                self.assertEqual(second['commands']['d_free2']['status'], 'accepted')

                with self.assertRaises(ValueError) as ctx2:
                    h.dialogue(tid, prompt='third free', expected_turn=1, command_id='d_free3')
                self.assertIn('d_free2', str(ctx2.exception))

                # 1(c) claim path: claiming d_free2 opens the free-form slot.
                claimed = h.store.native_dialogue_claim(tid, 1, launch_id, 1)
                self.assertEqual(claimed['command_id'], 'd_free2')
                self.assertEqual(claimed['status'], 'claimed')
                third = h.dialogue(tid, prompt='third free', expected_turn=1, command_id='d_free3')
                self.assertEqual(third['commands']['d_free3']['status'], 'accepted')

                with self.assertRaises(ValueError) as ctx3:
                    h.dialogue(tid, prompt='fourth free', expected_turn=1, command_id='d_free4')
                self.assertIn('d_free3', str(ctx3.exception))

    def test_bound_target_cannot_bypass_free_form_slot_and_supersede_is_atomic(self):
        for surface in self.SURFACES:
            with self.subTest(surface=surface), tempfile.TemporaryDirectory() as tmp:
                h = _SurfaceHarness(surface, tmp)
                tid, _ = h.start_bound(questions=[('1:q1', 'Q1 Format?'), ('1:q2', 'Q2 Path?')])

                q_res = h.dialogue(tid, prompt='JSON', expected_turn=1, command_id='d_q', question_id='1:q1')
                self.assertEqual(q_res['commands']['d_q']['status'], 'accepted')
                free_res = h.dialogue(tid, prompt='steer free', expected_turn=1, command_id='d_free')
                self.assertEqual(free_res['commands']['d_free']['status'], 'accepted')

                # 1(d): Passing target_command_id=d_q does not vacate d_free, so d_free still rejects.
                with self.assertRaises(ValueError) as ctx:
                    h.dialogue(
                        tid,
                        prompt='new free',
                        expected_turn=1,
                        command_id='d_free2',
                        target_command_id='d_q',
                    )
                self.assertIn('d_free', str(ctx.exception))
                mid = h.store.get(tid)
                self.assertEqual(mid['commands']['d_q']['status'], 'accepted')
                self.assertEqual(mid['commands']['d_free']['status'], 'accepted')
                self.assertNotIn('d_free2', mid['commands'])

                # 1(e): Superseding d_free atomically updates d_free and admits d_free2.
                before_sup = time.time()
                sup = h.dialogue(
                    tid,
                    prompt='superseded free',
                    expected_turn=1,
                    command_id='d_free2',
                    target_command_id='d_free',
                )
                after_sup = time.time()

                d_free = sup['commands']['d_free']
                d_free2 = sup['commands']['d_free2']
                self.assertEqual(d_free['status'], 'superseded')
                self.assertEqual(d_free['superseded_by'], 'd_free2')
                self.assertTrue(_is_num(d_free.get('superseded_at')))
                self.assertTrue(before_sup <= d_free['superseded_at'] <= after_sup)
                self.assertEqual(d_free2['status'], 'accepted')
                self.assertTrue(_is_num(d_free2.get('accepted_at')))
                self.assertTrue(before_sup <= d_free2['accepted_at'] <= after_sup)
                self.assertEqual(sup['commands']['d_q']['status'], 'accepted')

                # Failed supersede (overlapping bound question d_q) must not mutate d_free2.
                with self.assertRaises(ValueError):
                    h.dialogue(
                        tid,
                        prompt='bad supersede',
                        expected_turn=1,
                        command_id='d_bad_sup',
                        target_command_id='d_free2',
                        question_id='1:q1',
                    )
                after_fail = h.store.get(tid)
                self.assertEqual(after_fail['commands']['d_free2']['status'], 'accepted')
                self.assertNotIn('d_bad_sup', after_fail['commands'])

    def test_multi_question_and_blocker_dialogues_coexist_with_free_form_and_withdraw(self):
        for surface in self.SURFACES:
            with self.subTest(surface=surface):
                with tempfile.TemporaryDirectory() as tmp1:
                    h = _SurfaceHarness(surface, tmp1)
                    tid, _ = h.start_bound(
                        questions=[('1:q1', 'Q1?'), ('1:q2', 'Q2?'), ('1:q3', 'Q3?')],
                        blockers=(0, 1),
                    )
                    h.dialogue(tid, prompt='free first', expected_turn=1, command_id='d_free')
                    h.dialogue(tid, prompt='ans q1', expected_turn=1, command_id='d_q1', question_id='1:q1')
                    h.dialogue(
                        tid,
                        prompt='ans q2 q3',
                        expected_turn=1,
                        command_id='d_q23',
                        question_ids=['1:q2', '1:q3'],
                    )
                    h.dialogue(tid, prompt='blk 0', expected_turn=1, command_id='d_blk0', blocker_interaction_seq=0)
                    res = h.dialogue(tid, prompt='blk 1', expected_turn=1, command_id='d_blk1', blocker_interaction_seq=1)
                    for cid in ('d_free', 'd_q1', 'd_q23', 'd_blk0', 'd_blk1'):
                        self.assertEqual(res['commands'][cid]['status'], 'accepted')

                    # Withdraw remains unobstructed while free-form is accepted.
                    wd_q = h.dialogue(tid, expected_turn=1, command_id='w_q1', target_command_id='d_q1', withdraw=True)
                    self.assertEqual(wd_q['commands']['d_q1']['status'], 'withdrawn')
                    self.assertEqual(wd_q['commands']['d_free']['status'], 'accepted')
                    wd_free = h.dialogue(tid, expected_turn=1, command_id='w_free', target_command_id='d_free', withdraw=True)
                    self.assertEqual(wd_free['commands']['d_free']['status'], 'withdrawn')

                with tempfile.TemporaryDirectory() as tmp2:
                    h2 = _SurfaceHarness(surface, tmp2)
                    tid2, _ = h2.start_bound(
                        questions=[('1:q1', 'Q1?'), ('1:q2', 'Q2?'), ('1:q3', 'Q3?')],
                        blockers=(0,),
                    )
                    h2.dialogue(tid2, prompt='ans q1', expected_turn=1, command_id='d_q1', question_id='1:q1')
                    h2.dialogue(
                        tid2,
                        prompt='ans q2 q3',
                        expected_turn=1,
                        command_id='d_q23',
                        question_ids=['1:q2', '1:q3'],
                    )
                    h2.dialogue(tid2, prompt='blk 0', expected_turn=1, command_id='d_blk0', blocker_interaction_seq=0)
                    res2 = h2.dialogue(tid2, prompt='free last', expected_turn=1, command_id='d_free')
                    for cid in ('d_q1', 'd_q23', 'd_blk0', 'd_free'):
                        self.assertEqual(res2['commands'][cid]['status'], 'accepted')


class LedgerOrderingAndPersistenceTests(unittest.TestCase):
    def test_2a_immediate_sqlite_persistence_before_any_event_or_finish_turn(self):
        import ledger
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'tasks.sqlite3'
            store = Store(db_path)
            origin = Origin('default', 's1', 'k1', 'cli', '', '')

            # Dialogue accept -> supersede -> withdraw
            t_dlg = store.create(origin, 'local', 'agy', tmp, 'owned', False)
            store.update(t_dlg['id'], state='running', agy_swarm='native', launch_id='l1', runner_pid=123)
            store.native_input_open(t_dlg['id'], 1, 'l1', 1)

            b1 = time.time()
            store.dialogue(t_dlg['id'], origin, 'SECRET_D1', expected_turn=1, command_id='d1')
            a1 = time.time()
            ro_snap1 = Store(db_path, read_only=True).get(t_dlg['id'])
            c_d1 = ro_snap1['commands']['d1']
            self.assertEqual(c_d1['status'], 'accepted')
            self.assertTrue(_is_num(c_d1.get('accepted_at')) and b1 <= c_d1['accepted_at'] <= a1)
            l_d1 = _ledger_entry(ro_snap1, 'd1')
            self.assertEqual((l_d1['status'], l_d1['effect'], l_d1['delivered']), ('accepted', 'unsent', False))
            self.assertEqual(l_d1['accepted_at'], c_d1['accepted_at'])
            _assert_entry_safe(self, l_d1, forbidden_text='SECRET_D1')

            b2 = time.time()
            store.dialogue(t_dlg['id'], origin, 'SECRET_D2', expected_turn=1, command_id='d2', target_command_id='d1')
            a2 = time.time()
            ro_snap2 = Store(db_path, read_only=True).get(t_dlg['id'])
            c_d1_sup = ro_snap2['commands']['d1']
            c_d2 = ro_snap2['commands']['d2']
            self.assertEqual((c_d1_sup['status'], c_d1_sup['superseded_by']), ('superseded', 'd2'))
            self.assertTrue(_is_num(c_d1_sup.get('superseded_at')) and b2 <= c_d1_sup['superseded_at'] <= a2)
            self.assertEqual(c_d2['status'], 'accepted')
            self.assertTrue(_is_num(c_d2.get('accepted_at')) and b2 <= c_d2['accepted_at'] <= a2)
            self.assertEqual(_ledger_entry(ro_snap2, 'd1')['status'], 'superseded')
            self.assertEqual(_ledger_entry(ro_snap2, 'd1')['effect'], 'unsent')
            self.assertEqual(_ledger_entry(ro_snap2, 'd2')['status'], 'accepted')

            b3 = time.time()
            store.dialogue(t_dlg['id'], origin, expected_turn=1, command_id='w2', target_command_id='d2', withdraw=True)
            a3 = time.time()
            ro_snap3 = Store(db_path, read_only=True).get(t_dlg['id'])
            c_d2_wd = ro_snap3['commands']['d2']
            self.assertEqual(c_d2_wd['status'], 'withdrawn')
            self.assertTrue(_is_num(c_d2_wd.get('withdrawn_at')) and b3 <= c_d2_wd['withdrawn_at'] <= a3)
            l_d2_wd = _ledger_entry(ro_snap3, 'd2')
            self.assertEqual((l_d2_wd['status'], l_d2_wd['effect'], l_d2_wd['delivered']), ('withdrawn', 'unsent', False))

            # Intervene on queued task -> immediately queued_at + accepted_at + coordination_ledger
            t_q = store.create(origin, 'local', 'omp', tmp, 'queued task', False)
            bq = time.time()
            store.intervene(t_q['id'], origin, 'SECRET_IV_Q', command_id='iv_q', expected_turn=1)
            aq = time.time()
            ro_q = Store(db_path, read_only=True).get(t_q['id'])
            c_ivq = ro_q['commands']['iv_q']
            self.assertEqual(c_ivq['status'], 'queued')
            self.assertTrue(_is_num(c_ivq.get('accepted_at')) and bq <= c_ivq['accepted_at'] <= aq)
            self.assertTrue(_is_num(c_ivq.get('queued_at')) and c_ivq['accepted_at'] <= c_ivq['queued_at'] <= aq)
            l_ivq = _ledger_entry(ro_q, 'iv_q')
            self.assertEqual((l_ivq['status'], l_ivq['effect'], l_ivq['delivered']), ('queued', 'unsent', False))
            self.assertEqual(l_ivq['accepted_at'], c_ivq['accepted_at'])
            _assert_entry_safe(self, l_ivq, forbidden_text='SECRET_IV_Q')

            # Intervene on running task -> pending -> cancel withdraws -> withdrawn_at
            t_r = store.create(origin, 'local', 'omp', tmp, 'running task', False)
            store.update(t_r['id'], state='running')
            br = time.time()
            store.intervene(t_r['id'], origin, 'SECRET_IV_R', command_id='iv_r', expected_turn=1)
            ar = time.time()
            ro_r = Store(db_path, read_only=True).get(t_r['id'])
            c_ivr = ro_r['commands']['iv_r']
            self.assertEqual(c_ivr['status'], 'pending')
            self.assertTrue(_is_num(c_ivr.get('accepted_at')) and br <= c_ivr['accepted_at'] <= ar)
            self.assertEqual(_ledger_entry(ro_r, 'iv_r')['status'], 'pending')
            self.assertEqual(_ledger_entry(ro_r, 'iv_r')['effect'], 'unsent')

            bw = time.time()
            store.request_cancel(t_r['id'], origin)
            aw = time.time()
            ro_rw = Store(db_path, read_only=True).get(t_r['id'])
            c_ivr_wd = ro_rw['commands']['iv_r']
            self.assertEqual(c_ivr_wd['status'], 'withdrawn')
            self.assertTrue(_is_num(c_ivr_wd.get('withdrawn_at')) and bw <= c_ivr_wd['withdrawn_at'] <= aw)
            self.assertEqual(_ledger_entry(ro_rw, 'iv_r')['status'], 'withdrawn')

            # Intervene on completed task -> immediately queued for turn 2
            t_c = store.create(origin, 'local', 'omp', tmp, 'done task', False)
            store.update(t_c['id'], state='completed')
            bc = time.time()
            store.intervene(t_c['id'], origin, 'SECRET_IV_C', command_id='iv_c', expected_turn=1)
            ac = time.time()
            ro_c = Store(db_path, read_only=True).get(t_c['id'])
            c_ivc = ro_c['commands']['iv_c']
            self.assertEqual(c_ivc['status'], 'queued')
            self.assertTrue(_is_num(c_ivc.get('accepted_at')) and bc <= c_ivc['accepted_at'] <= ac)
            self.assertTrue(_is_num(c_ivc.get('queued_at')) and c_ivc['accepted_at'] <= c_ivc['queued_at'] <= ac)
            self.assertIn(_ledger_entry(ro_c, 'iv_c')['effect'], ledger.COORDINATION_EFFECTS)
            self.assertEqual(_ledger_entry(ro_c, 'iv_c')['status'], 'queued')

            # Pending intervention resumed via advance_intervention -> immediately queued_at + ledger persisted
            t_adv = store.create(origin, 'local', 'omp', tmp, 'adv task', False)
            store.update(t_adv['id'], state='running')
            store.intervene(t_adv['id'], origin, 'SECRET_IV_ADV', command_id='iv_adv', expected_turn=1)
            store.update(t_adv['id'], state='cancelled')
            badv = time.time()
            _, launched = store.advance_intervention(t_adv['id'], origin)
            aadv = time.time()
            self.assertTrue(launched)
            ro_adv = Store(db_path, read_only=True).get(t_adv['id'])
            c_adv = ro_adv['commands']['iv_adv']
            self.assertEqual((ro_adv['turn'], c_adv['status']), (2, 'queued'))
            self.assertTrue(_is_num(c_adv.get('accepted_at')))
            self.assertTrue(_is_num(c_adv.get('queued_at')) and c_adv['accepted_at'] <= c_adv['queued_at'] <= aadv and badv <= c_adv['queued_at'])
            self.assertEqual(_ledger_entry(ro_adv, 'iv_adv')['status'], 'queued')

    def test_2b_native_dialogue_run_task_spy_persists_ledger_before_stage_events(self):
        import ledger
        violations = []
        captured_events = []
        original_event = Store.event

        def spy(store_self, task_id, token, kind, text='', **metadata):
            captured_events.append((token, kind, text))
            # Inspect fresh SQLite read-only snapshot BEFORE delegating to original_event.
            if kind == 'stage':
                for cid in ('revise', 'ans-both'):
                    if text == f'Dialogue {cid} claimed; not yet sent.':
                        snap = Store(store_self.path, read_only=True).get(task_id)
                        entry, err = _find_ledger_entry(snap, cid)
                        if err:
                            violations.append(f'{cid} claimed stage: {err}')
                        else:
                            if entry.get('status') != 'claimed':
                                violations.append(f'{cid} claimed stage emitted with status={entry.get("status")!r}')
                            clat = entry.get('claim_latency_s')
                            if not _is_num(clat) or clat < 0.0:
                                violations.append(f'{cid} claimed stage missing non-negative claim_latency_s: {clat!r}')
                            if 'prompt' in entry or 'state' in entry:
                                violations.append(f'{cid} claimed entry leaked prompt/state: {entry!r}')
                    elif text == f'Dialogue {cid} returned; verify the requested result independently.':
                        snap = Store(store_self.path, read_only=True).get(task_id)
                        entry, err = _find_ledger_entry(snap, cid)
                        if err:
                            violations.append(f'{cid} returned stage: {err}')
                        else:
                            if entry.get('status') != 'returned':
                                violations.append(f'{cid} returned stage emitted with status={entry.get("status")!r}')
                            if entry.get('delivered') is not True:
                                violations.append(f'{cid} returned stage emitted with delivered={entry.get("delivered")!r}')
                            clat = entry.get('claim_latency_s')
                            dlat = entry.get('delivery_latency_s')
                            if not _is_num(clat) or not _is_num(dlat) or dlat < clat:
                                violations.append(f'{cid} returned stage bad latencies claim={clat!r}, delivery={dlat!r}')
                            if entry.get('effect') == 'unsent' or entry.get('effect') not in ledger.COORDINATION_EFFECTS:
                                violations.append(f'{cid} returned stage invalid effect={entry.get("effect")!r}')
                            if 'prompt' in entry or 'state' in entry:
                                violations.append(f'{cid} returned entry leaked prompt/state: {entry!r}')
            return original_event(store_self, task_id, token, kind, text, **metadata)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / 'agy'
            executable.write_text('#!' + sys.executable + '\n' + (Path(__file__).parent / 'fixtures/agy_native_agent.py').read_text())
            executable.chmod(0o700)
            with patch.dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                            AGY_NATIVE_FIXTURE=str(root), AGY_NATIVE_DIALOGUE='1'), \
                    patch('updates.DEFAULT_LOCK_ROOT', root / 'locks'), \
                    patch('updates.ensure_current', return_value={'decision': 'fixture'}), \
                    patch.object(Store, 'event', spy), \
                    contextlib.redirect_stdout(io.StringIO()):
                c = Collaboration(root / 'tasks.db', launch=lambda task: None)
                client = c.connect('omp')['client_id']
                task = c.start(client, agent='agy', cwd=directory, prompt='owned', write=True)
                (root / 'task-id').write_text(task['id'])
                thread = threading.Thread(
                    target=lambda: run_task(c.store.path, task['id'], turn=1, launch_id=task['launch_id'], epoch=1),
                    daemon=True,
                )
                thread.start()
                try:
                    deadline = time.monotonic() + 6
                    state = None
                    while time.monotonic() < deadline and thread.is_alive():
                        state = c.status(client, task['id'])
                        if len(state.get('questions', [])) == 2:
                            break
                        time.sleep(0.01)
                    self.assertIsNotNone(state)
                    questions = list(state['questions'])
                    self.assertEqual(len(questions), 2)

                    c.dialogue(client, task['id'], 'SECRET_REVISE_PROMPT', expected_turn=1, command_id='revise')
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline and thread.is_alive():
                        st = c.status(client, task['id'])
                        if st['commands']['revise']['status'] == 'returned':
                            break
                        time.sleep(0.01)
                    self.assertEqual(c.status(client, task['id'])['commands']['revise']['status'], 'returned')

                    c.dialogue(
                        client,
                        task['id'],
                        'SECRET_ANSWERS_PROMPT',
                        expected_turn=1,
                        command_id='ans-both',
                        question_ids=questions,
                    )
                    thread.join(10)
                    self.assertFalse(thread.is_alive())
                    final = Store(c.store.path, read_only=True).get(task['id'])
                    self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
                finally:
                    if thread.is_alive():
                        c.cancel(client, task['id'])
                        thread.join(5)

        self.assertEqual(violations, [])
        self.assertTrue(captured_events)
        texts = [text for _, kind, text in captured_events if kind == 'stage']
        for cid in ('revise', 'ans-both'):
            self.assertIn(f'Dialogue {cid} claimed; not yet sent.', texts)
            self.assertIn(f'Dialogue {cid} returned; verify the requested result independently.', texts)

        revise_entry = _ledger_entry(final, 'revise')
        ans_entry = _ledger_entry(final, 'ans-both')
        self.assertEqual(revise_entry['effect'], 'shifted_to_progress')
        self.assertEqual(ans_entry['effect'], 'question_answered')
        _assert_entry_safe(self, revise_entry, forbidden_text='SECRET_REVISE_PROMPT')
        _assert_entry_safe(self, ans_entry, forbidden_text='SECRET_ANSWERS_PROMPT')

    def test_2c_intervene_run_task_turn2_spy_persists_target_started_before_2_1(self):
        violations = []
        captured_events = []
        original_event = Store.event

        def spy(store_self, task_id, token, kind, text='', **metadata):
            captured_events.append((token, kind, text))
            if token == '2:1' and kind == 'started':
                snap = Store(store_self.path, read_only=True).get(task_id)
                entry, err = _find_ledger_entry(snap, 'iv2')
                if err:
                    violations.append(f'2:1 started: {err}')
                else:
                    if entry.get('status') != 'target_started':
                        violations.append(f'2:1 started emitted with status={entry.get("status")!r}')
                    if entry.get('delivered') is not True:
                        violations.append(f'2:1 started emitted with delivered={entry.get("delivered")!r}')
                    clat = entry.get('claim_latency_s')
                    if not _is_num(clat) or clat < 0.0:
                        violations.append(f'2:1 started missing non-negative claim_latency_s: {clat!r}')
                    if 'prompt' in entry or 'state' in entry:
                        violations.append(f'2:1 started entry leaked prompt/state: {entry!r}')
            return original_event(store_self, task_id, token, kind, text, **metadata)

        def fake_run(store_arg, task_arg, emit):
            if task_arg['turn'] == 1:
                emit('tool', 'call_t1 read_file read completed')
                return TurnResult('completed', 0, 'end_turn')
            emit('tool', 'call_t2 write_file edit completed')
            emit('answer', 'Turn 2 updated file')
            return TurnResult('completed', 0, 'end_turn')

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'tasks.sqlite3'
            store = Store(db_path)
            origin = Origin('default', 's1', 'k1', 'cli', '', '')
            t1 = store.create(origin, 'local', 'omp', tmp, 'turn 1', True)
            c1 = store.claim_launch(t1['id'], 1, 1)
            with patch.object(backend_for('omp'), 'run', fake_run), contextlib.redirect_stdout(io.StringIO()):
                rc1 = run_task(db_path, t1['id'], turn=1, launch_id=c1['launch_id'], epoch=1)
            self.assertEqual(rc1, 0)

            store.intervene(t1['id'], origin, 'SECRET_IV2_PROMPT', command_id='iv2', expected_turn=1)
            c2 = store.claim_launch(t1['id'], 2, 1)
            with patch.object(backend_for('omp'), 'run', fake_run), \
                    patch.object(Store, 'event', spy), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc2 = run_task(db_path, t1['id'], turn=2, launch_id=c2['launch_id'], epoch=1)

            self.assertEqual(rc2, 0)
            self.assertEqual(violations, [])
            self.assertIn(('2:1', 'started', 'local/omp'), captured_events)

            final = Store(db_path, read_only=True).get(t1['id'])
            entry = _ledger_entry(final, 'iv2')
            self.assertEqual(entry['status'], 'target_completed')
            self.assertIs(entry['delivered'], True)
            self.assertTrue(_is_num(entry.get('delivery_latency_s')))
            self.assertGreaterEqual(entry['delivery_latency_s'], entry['claim_latency_s'])
            self.assertEqual(entry['effect'], 'shifted_to_progress')
            _assert_entry_safe(self, entry, forbidden_text='SECRET_IV2_PROMPT')


class LedgerClassificationAndCloseTests(unittest.TestCase):
    def _base_task(self, *, state='completed', write=True, turn=1, stop_reason='end_turn', exit_code=0, commands=None):
        return {
            'id': 'task-ledger-1',
            'agent': 'agy',
            'agy_swarm': 'native',
            'state': state,
            'write': write,
            'turn': turn,
            'launch_id': 'launch-1',
            'control_epoch': 1,
            'stop_reason': stop_reason,
            'exit_code': exit_code,
            'questions': [],
            'commands': commands or {},
        }

    def _dlg(self, cid, *, status='returned', seq=1, base=None, question_id=None, question_ids=None,
             prompt='SECRET_DLG_PROMPT', turn=1):
        base = (time.time() - 30.0) if base is None else base
        cmd = {
            'kind': 'dialogue',
            'command_id': cid,
            'intent': {'prompt': prompt, 'expected_turn': turn, 'question_id': question_id},
            'prompt': prompt,
            'question_id': question_id,
            'question': {'id': question_id} if question_id is not None else None,
            'status': status,
            'interaction_seq': seq,
            'turn': turn,
            'launch_id': 'launch-1',
            'epoch': 1,
            'accepted_at': base,
        }
        if question_ids is not None:
            cmd['question_ids'] = list(question_ids)
            cmd['questions'] = [{'id': qid} for qid in question_ids]
            cmd['intent']['question_ids'] = sorted(question_ids)
        if status in {'claimed', 'send_started', 'returned', 'cancelled', 'unknown'}:
            cmd['claimed_at'] = base + 0.5
        if status in {'send_started', 'returned', 'cancelled', 'unknown'}:
            cmd['send_started_at'] = base + 0.6
        if status == 'returned':
            cmd['returned_at'] = base + 5.0
        elif status == 'withdrawn':
            cmd['withdrawn_at'] = base + 0.2
        elif status == 'superseded':
            cmd['superseded_at'] = base + 0.2
            cmd['superseded_by'] = cid + '_next'
        return cmd

    def _iv(self, cid, *, status='target_completed', source_turn=1, target_turn=2, base=None,
            prompt='SECRET_IV_PROMPT'):
        base = (time.time() - 30.0) if base is None else base
        cmd = {
            'command_id': cid,
            'prompt': prompt,
            'source_turn': source_turn,
            'target_turn': target_turn if status not in {'pending', 'withdrawn'} else None,
            'status': status,
            'clear_timeout': False,
            'expected_turn': source_turn,
            'accepted_at': base,
        }
        if cmd['target_turn'] is None:
            del cmd['target_turn']
        if status in {'queued', 'target_started', 'target_completed', 'target_cancelled', 'target_unknown'}:
            cmd['queued_at'] = base + 0.3
        if status in {'target_started', 'target_completed', 'target_cancelled', 'target_unknown'}:
            cmd['target_started_at'] = base + 0.8
        if status == 'target_completed':
            cmd['target_completed_at'] = base + 6.0
        elif status == 'withdrawn':
            cmd['withdrawn_at'] = base + 0.2
        elif status == 'superseded':
            cmd['superseded_at'] = base + 0.2
        return cmd

    def test_coordination_effects_enum_exact(self):
        import ledger
        self.assertEqual(
            ledger.COORDINATION_EFFECTS,
            frozenset({
                'question_answered',
                'shifted_to_progress',
                'no_observable_shift',
                'late_tail_note',
                'unsent',
            }),
        )

    def test_unsent_classification_across_dialogue_and_intervene_statuses(self):
        import ledger
        now = time.time()
        base = now - 30.0
        for status in ('not_sent', 'superseded', 'cancelled', 'withdrawn', 'unknown', 'accepted'):
            with self.subTest(kind='dialogue', status=status):
                task = self._base_task(
                    state='running' if status == 'accepted' else 'unknown',
                    commands={'d1': self._dlg('d1', status=status, base=base)},
                )
                events = [{'seq': 1, 'token': '1:1', 'turn': 1, 'kind': 'started', 'text': 'local/agy', 'ts': base - 1}]
                res1 = ledger.build_coordination_ledger(task, events)
                res2 = ledger.build_coordination_ledger(task, events)
                self.assertEqual(res1, res2)
                entry = _ledger_entry(res1, 'd1')
                self.assertEqual(entry['effect'], 'unsent')
                self.assertEqual(entry['status'], status)
                self.assertIs(entry['delivered'], False)
                _assert_entry_safe(self, entry, forbidden_text='SECRET_DLG_PROMPT')

        for status in ('pending', 'withdrawn', 'superseded', 'release-revoked'):
            with self.subTest(kind='intervene', status=status):
                task = self._base_task(
                    state='running' if status == 'pending' else 'unknown',
                    commands={'iv1': self._iv('iv1', status=status, base=base)},
                )
                events = [{'seq': 1, 'token': '1:1', 'turn': 1, 'kind': 'started', 'text': 'local/omp', 'ts': base - 1}]
                res = ledger.build_coordination_ledger(task, events)
                entry = _ledger_entry(res, 'iv1')
                self.assertEqual(entry['effect'], 'unsent')
                self.assertEqual(entry['status'], status)
                self.assertIs(entry['delivered'], False)
                _assert_entry_safe(self, entry, forbidden_text='SECRET_IV_PROMPT')

    def test_question_answered_classification(self):
        import ledger
        now = time.time()
        base = now - 30.0
        cases = [
            ('single_zero_tools', dict(question_id='1:q1'), []),
            ('multi_zero_tools', dict(question_ids=['1:q1', '1:q2']), []),
            (
                'single_with_tools',
                dict(question_id='1:q1'),
                [
                    {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_e1 write_file edit completed', 'ts': base + 2.0},
                    {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Adopted choice', 'ts': base + 3.0},
                ],
            ),
        ]
        for label, qkw, extra_events in cases:
            with self.subTest(case=label):
                task = self._base_task(commands={'dq': self._dlg('dq', status='returned', seq=1, base=base, **qkw)})
                events = [
                    {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                    {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 0, 'kind': 'question', 'text': 'Q1?', 'ts': base - 2},
                    {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue dq claimed; not yet sent.', 'ts': base + 0.55},
                    *extra_events,
                    {'seq': 10, 'token': '1:10', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue dq returned; verify the requested result independently.', 'ts': base + 5.05},
                    {'seq': 11, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 7.0},
                ]
                entry = _ledger_entry(ledger.build_coordination_ledger(task, events), 'dq')
                self.assertEqual(entry['effect'], 'question_answered')
                self.assertIs(entry['delivered'], True)
                _assert_entry_safe(self, entry, forbidden_text='SECRET_DLG_PROMPT')

    def test_shifted_to_progress_classification(self):
        import ledger
        now = time.time()
        base = now - 30.0

        # Dialogue + edit tool
        t_edit = self._base_task(commands={'d1': self._dlg('d1', status='returned', seq=1, base=base)})
        ev_edit = [
            {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
            {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
            {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_e1 write_file edit completed', 'ts': base + 2.0},
            {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
            {'seq': 5, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
        ]
        self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_edit, ev_edit), 'd1')['effect'], 'shifted_to_progress')

        # Dialogue + non-churning tools & real stage
        t_stage = self._base_task(commands={'d1': self._dlg('d1', status='returned', seq=1, base=base)})
        ev_stage = [
            {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
            {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
            {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_r1 read_file read completed', 'ts': base + 1.5},
            {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_x1 execute execute completed', 'ts': base + 2.0},
            {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Tests verified', 'ts': base + 3.0},
            {'seq': 6, 'token': '1:6', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
            {'seq': 7, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
        ]
        self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_stage, ev_stage), 'd1')['effect'], 'shifted_to_progress')

        # Delivered intervene (target_started & target_completed) + edit / non-churning tools+stage
        for iv_status, task_state in (('target_completed', 'completed'), ('target_started', 'running')):
            with self.subTest(iv_status=iv_status):
                t_iv = self._base_task(
                    state=task_state,
                    turn=2,
                    stop_reason='end_turn' if task_state == 'completed' else None,
                    exit_code=0 if task_state == 'completed' else None,
                    commands={'iv1': self._iv('iv1', status=iv_status, source_turn=1, target_turn=2, base=base)},
                )
                ev_iv = [
                    {'seq': 1, 'token': '1:1', 'turn': 1, 'kind': 'started', 'text': 'local/omp', 'ts': base - 10},
                    {'seq': 2, 'token': '1:settled', 'turn': 1, 'kind': 'cancelled', 'text': 'cancelled', 'ts': base - 2},
                    {'seq': 3, 'token': '2:1', 'turn': 2, 'kind': 'started', 'text': 'local/omp', 'ts': base + 0.85},
                    {'seq': 4, 'token': '2:2', 'turn': 2, 'kind': 'tool', 'text': 'edit edit completed', 'ts': base + 2.0},
                    {'seq': 5, 'token': '2:3', 'turn': 2, 'kind': 'stage', 'text': 'Patched module', 'ts': base + 3.0},
                ]
                if task_state == 'completed':
                    ev_iv.append({'seq': 6, 'token': '2:settled', 'turn': 2, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0})
                entry = _ledger_entry(ledger.build_coordination_ledger(t_iv, ev_iv), 'iv1')
                self.assertEqual(entry['effect'], 'shifted_to_progress')
                self.assertIs(entry['delivered'], True)

    def test_no_observable_shift_classification(self):
        import ledger
        now = time.time()
        base = now - 40.0

        # (i) Write-enabled running task with >20 read/search tools, 0 edit tools, 0 real stages
        with self.subTest(case='churn_warning'):
            t_churn = self._base_task(
                state='running',
                write=True,
                stop_reason=None,
                exit_code=None,
                commands={'d_churn': self._dlg('d_churn', status='returned', seq=1, base=base)},
            )
            post_tools = [
                {
                    'seq': 10 + i,
                    'token': f'1:{10 + i}',
                    'turn': 1,
                    'interaction_seq': 1,
                    'kind': 'tool',
                    'text': f'call_r{i} {"read_file read" if i % 2 == 0 else "grep search"} completed',
                    'ts': base + 1.0 + i * 0.1,
                }
                for i in range(25)
            ]
            # Bookkeeping stages and quiet_notice must not mask churn.
            ev_churn = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d_churn claimed; not yet sent.', 'ts': base + 0.55},
                {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Quiet review', 'quiet_notice': True, 'ts': base + 0.8},
                *post_tools,
                {'seq': 40, 'token': '1:40', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d_churn returned; verify the requested result independently.', 'ts': base + 5.05},
            ]
            post_summary = pulse.summarize_events(
                [e for e in ev_churn if e.get('interaction_seq') == 1],
                window=900,
                now=now,
            )
            self.assertTrue(pulse.should_warn_churn(t_churn, post_summary, 0))
            entry = _ledger_entry(ledger.build_coordination_ledger(t_churn, ev_churn), 'd_churn')
            self.assertEqual(entry['effect'], 'no_observable_shift')

        # (ii-a) Mid-turn zero-tool verbal answer followed by another dialogue
        with self.subTest(case='mid_turn_verbal_followed_by_dialogue'):
            t_mid = self._base_task(
                state='completed',
                commands={
                    'd1': self._dlg('d1', status='returned', seq=1, base=base),
                    'd2': self._dlg('d2', status='returned', seq=2, base=base + 10),
                },
            )
            ev_mid = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 0, 'kind': 'tool', 'text': 'call_pre write_file edit completed', 'ts': base - 2},
                {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
                {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'answer', 'text': 'Acknowledged, checking next.', 'ts': base + 2.0},
                {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
                {'seq': 6, 'token': '1:6', 'turn': 1, 'interaction_seq': 2, 'kind': 'stage', 'text': 'Dialogue d2 claimed; not yet sent.', 'ts': base + 10.55},
                {'seq': 7, 'token': '1:7', 'turn': 1, 'interaction_seq': 2, 'kind': 'tool', 'text': 'call_e2 write_file edit completed', 'ts': base + 12.0},
                {'seq': 8, 'token': '1:8', 'turn': 1, 'interaction_seq': 2, 'kind': 'stage', 'text': 'Dialogue d2 returned; verify the requested result independently.', 'ts': base + 15.05},
                {'seq': 9, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 16.0},
            ]
            res_mid = ledger.build_coordination_ledger(t_mid, ev_mid)
            self.assertEqual(_ledger_entry(res_mid, 'd1')['effect'], 'no_observable_shift')
            self.assertEqual(_ledger_entry(res_mid, 'd2')['effect'], 'shifted_to_progress')

        # (ii-b) Zero-tool verbal answer followed by cancelled / unknown settlement
        for end_state in ('cancelled', 'unknown'):
            with self.subTest(case='zero_tool_unclean_settlement', end_state=end_state):
                t_unclean = self._base_task(
                    state=end_state,
                    stop_reason='cancelled' if end_state == 'cancelled' else None,
                    exit_code=0 if end_state == 'cancelled' else 1,
                    commands={'d1': self._dlg('d1', status='returned', seq=1, base=base)},
                )
                ev_unclean = [
                    {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                    {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 0, 'kind': 'tool', 'text': 'call_pre write_file edit completed', 'ts': base - 2},
                    {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
                    {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'answer', 'text': 'Looking into it.', 'ts': base + 2.0},
                    {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
                    {'seq': 6, 'token': '1:settled', 'turn': 1, 'kind': end_state, 'text': end_state, 'ts': base + 7.0},
                ]
                self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_unclean, ev_unclean), 'd1')['effect'], 'no_observable_shift')

        # (iii) Only failed tool calls (status=='failed') and 0 real stages
        with self.subTest(case='only_failed_tools_dialogue'):
            t_fail = self._base_task(commands={'d1': self._dlg('d1', status='returned', seq=1, base=base)})
            ev_fail = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
                {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_f1 write_file edit failed', 'ts': base + 2.0},
                {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'tooluse_f2 execute execute failed', 'ts': base + 3.0},
                {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
                {'seq': 6, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
            ]
            self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_fail, ev_fail), 'd1')['effect'], 'no_observable_shift')

        with self.subTest(case='only_failed_tools_intervene'):
            t_iv_fail = self._base_task(
                turn=2,
                commands={'iv1': self._iv('iv1', status='target_completed', source_turn=1, target_turn=2, base=base)},
            )
            ev_iv_fail = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'kind': 'started', 'text': 'local/omp', 'ts': base - 10},
                {'seq': 2, 'token': '1:settled', 'turn': 1, 'kind': 'cancelled', 'text': 'cancelled', 'ts': base - 2},
                {'seq': 3, 'token': '2:1', 'turn': 2, 'kind': 'started', 'text': 'local/omp', 'ts': base + 0.85},
                {'seq': 4, 'token': '2:2', 'turn': 2, 'kind': 'tool', 'text': 'edit edit pending', 'ts': base + 1.5},
                {'seq': 5, 'token': '2:3', 'turn': 2, 'kind': 'tool', 'text': 'failed', 'ts': base + 2.0},
                {'seq': 6, 'token': '2:settled', 'turn': 2, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
            ]
            self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_iv_fail, ev_iv_fail), 'iv1')['effect'], 'no_observable_shift')

    def test_late_tail_note_classification(self):
        import ledger
        now = time.time()
        base = now - 30.0

        # 1. Last claimed free-form dialogue, pre_tools > 0, clean completed / waiting_reply (end_turn)
        for prior_kind, prior_ev in (
            ('pre_tools', {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 0, 'kind': 'tool', 'text': 'call_p1 write_file edit completed', 'ts': base - 3}),
            ('pre_stages', {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 0, 'kind': 'stage', 'text': 'Workers finished implementation', 'ts': base - 3}),
        ):
            for end_state in ('completed', 'waiting_reply'):
                with self.subTest(prior=prior_kind, end_state=end_state):
                    task = self._base_task(
                        state=end_state,
                        stop_reason='end_turn',
                        exit_code=0,
                        commands={'d_tail': self._dlg('d_tail', status='returned', seq=1, base=base)},
                    )
                    if end_state == 'waiting_reply':
                        task['questions'] = ['1:q_open']
                    events = [
                        {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                        prior_ev,
                        {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d_tail claimed; not yet sent.', 'ts': base + 0.55},
                        {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'answer', 'text': 'Closing summary confirmed.', 'ts': base + 3.0},
                        {'seq': 5, 'token': '1:5', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d_tail returned; verify the requested result independently.', 'ts': base + 5.05},
                        {'seq': 6, 'token': '1:settled', 'turn': 1, 'kind': end_state, 'text': 'settled', 'ts': base + 6.0},
                    ]
                    entry = _ledger_entry(ledger.build_coordination_ledger(task, events), 'd_tail')
                    self.assertEqual(entry['effect'], 'late_tail_note')
                    self.assertIs(entry['delivered'], True)

        # 2. Target_completed intervene with 0 post tools, prior work in turn 1, closing answer, clean end_turn
        with self.subTest(case='target_completed_intervene_tail'):
            t_iv_tail = self._base_task(
                state='completed',
                turn=2,
                stop_reason='end_turn',
                exit_code=0,
                commands={'iv_tail': self._iv('iv_tail', status='target_completed', source_turn=1, target_turn=2, base=base)},
            )
            ev_iv_tail = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'kind': 'started', 'text': 'local/omp', 'ts': base - 10},
                {'seq': 2, 'token': '1:2', 'turn': 1, 'kind': 'tool', 'text': 'call_t1 write_file edit completed', 'ts': base - 6},
                {'seq': 3, 'token': '1:settled', 'turn': 1, 'kind': 'cancelled', 'text': 'cancelled', 'ts': base - 2},
                {'seq': 4, 'token': '2:1', 'turn': 2, 'kind': 'started', 'text': 'local/omp', 'ts': base + 0.85},
                {'seq': 5, 'token': '2:2', 'turn': 2, 'kind': 'answer', 'text': 'Already complete; summary confirmed.', 'ts': base + 3.0},
                {'seq': 6, 'token': '2:settled', 'turn': 2, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
            ]
            entry = _ledger_entry(ledger.build_coordination_ledger(t_iv_tail, ev_iv_tail), 'iv_tail')
            self.assertEqual(entry['effect'], 'late_tail_note')
            self.assertIs(entry['delivered'], True)

        # 3. Without prior work (pre_tools == 0 and pre_stages == 0), 0 post tools cannot be late_tail_note
        with self.subTest(case='no_prior_work_is_not_late_tail_note'):
            t_no_prior = self._base_task(commands={'d1': self._dlg('d1', status='returned', seq=1, base=base)})
            ev_no_prior = [
                {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 5},
                {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 claimed; not yet sent.', 'ts': base + 0.55},
                {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'answer', 'text': 'Just a note.', 'ts': base + 3.0},
                {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue d1 returned; verify the requested result independently.', 'ts': base + 5.05},
                {'seq': 5, 'token': '1:settled', 'turn': 1, 'kind': 'completed', 'text': 'done', 'ts': base + 6.0},
            ]
            self.assertEqual(_ledger_entry(ledger.build_coordination_ledger(t_no_prior, ev_no_prior), 'd1')['effect'], 'no_observable_shift')

    def test_legacy_commands_without_accepted_at_never_fabricate_timestamps_or_latencies(self):
        import ledger
        now = time.time()
        base = now - 30.0
        legacy_dlg = {
            'kind': 'dialogue',
            'command_id': 'leg_d',
            'intent': {'prompt': 'PRIVATE_LEGACY_DLG', 'expected_turn': 1, 'question_id': None},
            'prompt': 'PRIVATE_LEGACY_DLG',
            'question_id': None,
            'question': None,
            'status': 'returned',
            'interaction_seq': 1,
            'turn': 1,
            'launch_id': 'l1',
            'epoch': 1,
        }
        legacy_iv = {
            'command_id': 'leg_iv',
            'prompt': 'PRIVATE_LEGACY_IV',
            'source_turn': 1,
            'target_turn': 2,
            'status': 'target_completed',
            'clear_timeout': False,
            'expected_turn': 1,
        }
        task = self._base_task(turn=2, commands={'leg_d': legacy_dlg, 'leg_iv': legacy_iv})
        events = [
            {'seq': 1, 'token': '1:1', 'turn': 1, 'interaction_seq': 0, 'kind': 'started', 'text': 'local/agy', 'ts': base - 10},
            {'seq': 2, 'token': '1:2', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue leg_d claimed; not yet sent.', 'ts': base - 8},
            {'seq': 3, 'token': '1:3', 'turn': 1, 'interaction_seq': 1, 'kind': 'tool', 'text': 'call_e1 write_file edit completed', 'ts': base - 7},
            {'seq': 4, 'token': '1:4', 'turn': 1, 'interaction_seq': 1, 'kind': 'stage', 'text': 'Dialogue leg_d returned; verify the requested result independently.', 'ts': base - 6},
            {'seq': 5, 'token': '1:settled', 'turn': 1, 'kind': 'cancelled', 'text': 'cancelled', 'ts': base - 5},
            {'seq': 6, 'token': '2:1', 'turn': 2, 'kind': 'started', 'text': 'local/agy', 'ts': base + 1},
            {'seq': 7, 'token': '2:2', 'turn': 2, 'kind': 'tool', 'text': 'call_e2 write_file edit completed', 'ts': base + 2},
            {'seq': 8, 'token': '2:settled', 'turn': 2, 'kind': 'completed', 'text': 'done', 'ts': base + 3},
        ]
        result = ledger.build_coordination_ledger(task, events)
        for cid, secret in (('leg_d', 'PRIVATE_LEGACY_DLG'), ('leg_iv', 'PRIVATE_LEGACY_IV')):
            entry = _ledger_entry(result, cid)
            self.assertIsNone(entry['accepted_at'])
            self.assertIsNone(entry['claim_latency_s'])
            self.assertIsNone(entry['delivery_latency_s'])
            self.assertEqual(entry['effect'], 'shifted_to_progress')
            _assert_entry_safe(self, entry, forbidden_text=secret)

    def test_close_task_seals_coordination_ledger_into_tasks_and_release_fences(self):
        import ledger
        # 1. Native AGY dialogue completion -> release.close_task
        with self.subTest(surface='native_agy_dialogue'), tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / 'agy'
            executable.write_text('#!' + sys.executable + '\n' + (Path(__file__).parent / 'fixtures/agy_native_agent.py').read_text())
            executable.chmod(0o700)
            with patch.dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                            AGY_NATIVE_FIXTURE=str(root), AGY_NATIVE_DIALOGUE='1'), \
                    patch('updates.DEFAULT_LOCK_ROOT', root / 'locks'), \
                    patch('updates.ensure_current', return_value={'decision': 'fixture'}), \
                    contextlib.redirect_stdout(io.StringIO()):
                c = Collaboration(root / 'tasks.db', launch=lambda task: None)
                client = c.connect('omp')['client_id']
                task = c.start(client, agent='agy', cwd=directory, prompt='owned', write=True)
                (root / 'task-id').write_text(task['id'])
                thread = threading.Thread(
                    target=lambda: run_task(c.store.path, task['id'], turn=1, launch_id=task['launch_id'], epoch=1),
                    daemon=True,
                )
                thread.start()
                try:
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline and thread.is_alive():
                        st = c.status(client, task['id'])
                        if len(st.get('questions', [])) == 2:
                            break
                        time.sleep(0.01)
                    questions = list(c.status(client, task['id'])['questions'])
                    c.dialogue(client, task['id'], 'SECRET_CLOSE_REVISE', expected_turn=1, command_id='revise')
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline and thread.is_alive():
                        if c.status(client, task['id'])['commands']['revise']['status'] == 'returned':
                            break
                        time.sleep(0.01)
                    c.dialogue(client, task['id'], 'SECRET_CLOSE_ANS', expected_turn=1, command_id='ans-both', question_ids=questions)
                    thread.join(10)
                    self.assertFalse(thread.is_alive())
                finally:
                    if thread.is_alive():
                        c.cancel(client, task['id'])
                        thread.join(5)

            origin = Origin(**c.store.get(task['id'])['origin'])
            receipt = release.close_task(c.store, origin, task['id'], expected_turn=1)
            self.assertEqual(receipt['state'], 'released')

            with c.store.ro_connect() as db:
                t_row = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task['id'],)).fetchone()[0])
                f_row = json.loads(db.execute('SELECT data FROM release_fences WHERE task=?', (task['id'],)).fetchone()[0])
            self.assertEqual(t_row['state'], 'closed')
            self.assertIn('coordination_ledger', t_row)
            self.assertEqual(t_row['coordination_ledger'], f_row['coordination_ledger'])
            self.assertEqual(_ledger_entry(f_row, 'revise')['effect'], 'shifted_to_progress')
            self.assertEqual(_ledger_entry(f_row, 'ans-both')['effect'], 'question_answered')
            for entry in _ledger_entries(f_row['coordination_ledger']):
                _assert_entry_safe(self, entry)
            self.assertNotIn('SECRET_CLOSE_REVISE', json.dumps(f_row['coordination_ledger']))
            self.assertNotIn('SECRET_CLOSE_ANS', json.dumps(f_row['coordination_ledger']))

        # 2. ACPX exact-record intervened task -> release.close_task
        with self.subTest(surface='acpx_intervene'), tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'tasks.sqlite3'
            store = Store(db_path)
            origin = Origin('default', 's1', 'k1', 'cli', '', '')
            t = store.create(origin, 'local', 'omp', tmp, 'initial', True)
            store.update(t['id'], acpx_record_id='rec-close-1')
            c1 = store.claim_launch(t['id'], 1, 1)

            def fake_run(store_arg, task_arg, emit):
                if task_arg['turn'] == 1:
                    emit('tool', 'call_t1 read_file read completed')
                    return TurnResult('completed', 0, 'end_turn')
                emit('tool', 'call_t2 write_file edit completed')
                emit('answer', 'Turn 2 finished')
                return TurnResult('completed', 0, 'end_turn')

            with patch.object(backend_for('omp'), 'run', fake_run), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_task(db_path, t['id'], turn=1, launch_id=c1['launch_id'], epoch=1), 0)
                store.intervene(t['id'], origin, 'SECRET_CLOSE_IV', command_id='iv_close', expected_turn=1)
                c2 = store.claim_launch(t['id'], 2, 1)
                self.assertEqual(run_task(db_path, t['id'], turn=2, launch_id=c2['launch_id'], epoch=1), 0)

            receipt = release.close_task(store, origin, t['id'], expected_turn=2, backend=CloseBackend(verified=True))
            self.assertEqual(receipt['state'], 'released')

            with store.ro_connect() as db:
                t_row = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (t['id'],)).fetchone()[0])
                f_row = json.loads(db.execute('SELECT data FROM release_fences WHERE task=?', (t['id'],)).fetchone()[0])
            self.assertEqual(t_row['state'], 'closed')
            self.assertIn('coordination_ledger', t_row)
            self.assertEqual(t_row['coordination_ledger'], f_row['coordination_ledger'])
            iv_entry = _ledger_entry(f_row, 'iv_close')
            self.assertEqual(iv_entry['status'], 'target_completed')
            self.assertIs(iv_entry['delivered'], True)
            self.assertEqual(iv_entry['effect'], 'shifted_to_progress')
            self.assertIn(iv_entry['effect'], ledger.COORDINATION_EFFECTS)
            _assert_entry_safe(self, iv_entry, forbidden_text='SECRET_CLOSE_IV')

        # 3. Legacy unsealed task without coordination_ledger -> release.close_task seals it
        with self.subTest(surface='legacy_unsealed_close'), tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'tasks.sqlite3'
            store = Store(db_path)
            origin = Origin('default', 's1', 'k1', 'cli', '', '')
            t = store.create(origin, 'local', 'omp', tmp, 'legacy', True)
            store.update(
                t['id'],
                state='completed',
                acpx_record_id='rec-legacy-1',
                commands={
                    'leg_iv': {
                        'command_id': 'leg_iv',
                        'prompt': 'SECRET_LEGACY_CLOSE',
                        'source_turn': 1,
                        'target_turn': 1,
                        'status': 'target_completed',
                    }
                },
            )
            store.event(t['id'], '1:1', 'tool', 'call_e1 write_file edit completed', turn=1)
            store.event(t['id'], '1:settled', 'completed', 'done', turn=1)
            self.assertNotIn('coordination_ledger', store.get(t['id']))

            receipt = release.close_task(store, origin, t['id'], expected_turn=1, backend=CloseBackend(verified=True))
            self.assertEqual(receipt['state'], 'released')

            with store.ro_connect() as db:
                t_row = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (t['id'],)).fetchone()[0])
                f_row = json.loads(db.execute('SELECT data FROM release_fences WHERE task=?', (t['id'],)).fetchone()[0])
            self.assertEqual(t_row['state'], 'closed')
            self.assertIn('coordination_ledger', t_row)
            self.assertEqual(t_row['coordination_ledger'], f_row['coordination_ledger'])
            leg_entry = _ledger_entry(f_row, 'leg_iv')
            self.assertIsNone(leg_entry['accepted_at'])
            self.assertIsNone(leg_entry['claim_latency_s'])
            self.assertIsNone(leg_entry['delivery_latency_s'])
            self.assertEqual(leg_entry['effect'], 'shifted_to_progress')
            _assert_entry_safe(self, leg_entry, forbidden_text='SECRET_LEGACY_CLOSE')


if __name__ == '__main__':
    unittest.main()
