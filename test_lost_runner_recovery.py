"""First-principles tests for two-step lost-runner recovery and durable turn fences."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from bridge import Origin, Store
import collab
from fixtures.close_backend import CloseBackend
from omp_bridge import HostBridge
import recovery
import release
import runner
import test_native_ended_owner as fixtures


def _make_dead_pid():
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait(timeout=5)
    return proc.pid


def _spawn_live_holder():
    proc = subprocess.Popen(
        [
            sys.executable,
            '-u',
            '-c',
            'import sys; sys.stdout.write("ready\\n"); sys.stdout.flush(); sys.stdin.read()',
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    proc.stdout.readline()
    return proc


def _close_live_holder(proc):
    for pipe in (proc.stdin, proc.stdout):
        try:
            if pipe and not pipe.closed:
                pipe.close()
        except OSError:
            pass
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _spawn_zombie():
    proc = subprocess.Popen(
        [sys.executable, '-c', 'pass'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        status, info = recovery._read_ps_row(proc.pid)
        if status == 'ok' and info['stat'].startswith('Z'):
            return proc
        time.sleep(0.02)
    proc.wait(timeout=5)
    raise RuntimeError('Failed to observe zombie state for test child')


class LostRunnerLivenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'tasks.sqlite3')
        self.origin = Origin('default', 'sess-1', 'key-1', 'cli')

    def _active_task(self, *, state='running', pid=0, runner_identity=None, write=True):
        task = self.store.create(self.origin, 'local', 'omp', str(self.root / 'work'), 'SECRET_PROMPT', write)
        fields = dict(state=state, runner_pid=pid, launch_turn=1, launch_id='launch-1', acpx_record_id='rec-1')
        if runner_identity is not None:
            fields['runner_identity'] = runner_identity
        return self.store.update(task['id'], **fields)

    def test_still_active_unverified_and_invalid_runners_fail_closed_side_effect_free(self):
        live = _spawn_live_holder()
        self.addCleanup(_close_live_holder, live)
        ident = recovery.capture_runner_identity(pid=live.pid, turn=1, launch_id='launch-1', epoch=1)
        self.assertIsNotNone(ident)
        self.assertEqual(
            set(ident),
            {'pid', 'started_at', 'command_sha256', 'turn', 'launch_id', 'epoch'},
        )
        self.assertNotIn(str(self.root), json.dumps(ident))
        self.assertNotIn('SECRET', json.dumps(ident))

        live_task = self._active_task(state='running', pid=live.pid, runner_identity=ident)
        liveness = recovery.inspect_runner_liveness(live_task)
        self.assertFalse(liveness['proven_dead'])
        self.assertEqual(liveness['reason_code'], 'runner_alive')
        self.assertFalse(recovery._runner_inactive(live_task))
        self.assertFalse(recovery.recovery_card(live_task)['capabilities']['settle_lost_runner'])
        with patch.object(recovery.subprocess, 'run', side_effect=AssertionError('check_liveness=False must not shell out to ps')):
            self.assertFalse(recovery.recovery_card(live_task, check_liveness=False)['capabilities']['settle_lost_runner'])
        with self.assertRaises(ValueError):
            release.settle_lost_runner(self.store, self.origin, live_task['id'], 1)
        self.assertEqual(self.store.get(live_task['id']), live_task)
        self.assertIsNone(live.poll())

        # Invalid or missing runner_pid values fail closed without mutating state.
        for bad_pid in (None, 0, -1, True, False, '123', 1.5):
            with self.subTest(bad_pid=bad_pid):
                bad_task = self.store.create(self.origin, 'local', 'omp', str(self.root / f'bad-{type(bad_pid).__name__}-{bad_pid}'), 'prompt', False)
                bad_task = self.store.update(bad_task['id'], state='cancelling', runner_pid=bad_pid, launch_id='l-bad')
                before = self.store.get(bad_task['id'])
                self.assertFalse(recovery.inspect_runner_liveness(before)['proven_dead'])
                self.assertFalse(recovery.recovery_card(before)['capabilities']['settle_lost_runner'])
                with self.assertRaises(ValueError):
                    release.settle_lost_runner(self.store, self.origin, bad_task['id'], 1)
                self.assertEqual(self.store.get(bad_task['id']), before)

        # PermissionError and malformed/failing ps outputs fail closed.
        dead_pid = _make_dead_pid()
        dead_task = self._active_task(state='cancelling', pid=dead_pid, write=False)
        dead_card = recovery.recovery_card(dead_task)
        self.assertTrue(dead_card['capabilities']['settle_lost_runner'])
        self.assertIn('settle_lost_runner(task_id, expected_turn)', dead_card['next_action'])
        self.assertIn('unknown/HOLD', dead_card['next_action'])
        self.assertIn('release_only(task_id, expected_turn)', dead_card['next_action'])

        perm_task = self._active_task(state='cancelling', pid=dead_pid, write=False)
        with patch.object(recovery.os, 'kill', side_effect=PermissionError('eperm')):
            self.assertFalse(recovery.inspect_runner_liveness(perm_task)['proven_dead'])
            self.assertFalse(recovery.recovery_card(perm_task)['capabilities']['settle_lost_runner'])
            with self.assertRaises(ValueError):
                release.settle_lost_runner(self.store, self.origin, perm_task['id'], 1)
        self.assertEqual(self.store.get(perm_task['id']), perm_task)

        perm_ident_task = self._active_task(
            state='running',
            pid=dead_pid,
            runner_identity=dict(ident, pid=dead_pid),
            write=False,
        )
        with patch.object(recovery.os, 'kill', side_effect=PermissionError('eperm')):
            self.assertFalse(recovery.inspect_runner_liveness(perm_ident_task)['proven_dead'])
            self.assertFalse(recovery.recovery_card(perm_ident_task)['capabilities']['settle_lost_runner'])
            with self.assertRaises(ValueError):
                release.settle_lost_runner(self.store, self.origin, perm_ident_task['id'], 1)

        bad_ps_cases = [
            subprocess.CompletedProcess(['ps'], 2, stdout='', stderr='ps failure'),
            subprocess.CompletedProcess(['ps'], 1, stdout='', stderr='ps: illegal option'),
            subprocess.CompletedProcess(['ps'], 0, stdout='not a valid ps row\n', stderr=''),
            subprocess.CompletedProcess(['ps'], 0, stdout=f'{live.pid} S+ Thu Nov 26 03:33:02 2026 cmd\n{live.pid} S+ Thu Nov 26 03:33:02 2026 cmd\n', stderr=''),
            subprocess.CompletedProcess(['ps'], 0, stdout=f'{live.pid + 1} S+ Thu Nov 26 03:33:02 2026 python\n', stderr=''),
            subprocess.CompletedProcess(['ps'], 0, stdout=f'{live.pid} S+ Thu Nov 26 03:33:02 2026\n', stderr=''),
        ]
        for proc_res in bad_ps_cases:
            with self.subTest(rc=proc_res.returncode, out=proc_res.stdout):
                with patch.object(recovery.subprocess, 'run', return_value=proc_res):
                    self.assertFalse(recovery.inspect_runner_liveness(live_task)['proven_dead'])
                    self.assertIsNone(recovery.capture_runner_identity(pid=live.pid))
                    with self.assertRaises(ValueError):
                        release.settle_lost_runner(self.store, self.origin, live_task['id'], 1)
                self.assertEqual(self.store.get(live_task['id']), live_task)

        with patch.object(recovery.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ps', 5)):
            self.assertFalse(recovery.inspect_runner_liveness(live_task)['proven_dead'])
            with self.assertRaises(ValueError):
                release.settle_lost_runner(self.store, self.origin, live_task['id'], 1)

        # Non-active states, release_epoch, and stale expected_turn reject side-effect-free.
        for bad_state in ('queued', 'waiting_reply', 'completed', 'cancelled', 'closing', 'closed', 'unknown'):
            t = self.store.create(self.origin, 'local', 'omp', str(self.root / f'st-{bad_state}'), 'p', False)
            t = self.store.update(t['id'], state=bad_state, runner_pid=dead_pid)
            with self.assertRaises(ValueError):
                release.settle_lost_runner(self.store, self.origin, t['id'], 1)
            self.assertEqual(self.store.get(t['id']), t)

        fenced_rel = self._active_task(state='cancelling', pid=dead_pid, write=False)
        with self.store.connect() as db:
            raw = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (fenced_rel['id'],)).fetchone()[0])
            raw['release_epoch'] = 1
            db.execute('UPDATE tasks SET data=? WHERE id=?', (json.dumps(raw), fenced_rel['id']))
        before_fenced = self.store.get(fenced_rel['id'])
        with self.assertRaises(ValueError):
            release.settle_lost_runner(self.store, self.origin, fenced_rel['id'], 1)
        self.assertEqual(self.store.get(fenced_rel['id']), before_fenced)

        stale_turn = self._active_task(state='running', pid=dead_pid, write=False)
        with self.assertRaises(ValueError):
            release.settle_lost_runner(self.store, self.origin, stale_turn['id'], 2)
        self.assertEqual(self.store.get(stale_turn['id']), stale_turn)

    def test_pid_reuse_legacy_live_pid_and_zombie_pid(self):
        # 1) PID reuse with recorded runner_identity proves death without signaling reused PID.
        unrelated = _spawn_live_holder()
        self.addCleanup(_close_live_holder, unrelated)
        stale_ident = {
            'pid': unrelated.pid,
            'started_at': 'Mon Jan 01 00:00:00 2024',
            'command_sha256': hashlib.sha256(b'python3 runner.py --task old').hexdigest(),
            'turn': 1,
            'launch_id': 'launch-1',
            'epoch': 1,
        }
        reused_task = self._active_task(state='running', pid=unrelated.pid, runner_identity=stale_ident)
        with patch.object(recovery.os, 'kill', side_effect=AssertionError('must not signal reused PID')):
            liveness = recovery.inspect_runner_liveness(reused_task)
            self.assertTrue(liveness['proven_dead'])
            self.assertEqual(liveness['reason_code'], 'pid_reused')
            reused_card = recovery.recovery_card(reused_task)
            self.assertTrue(reused_card['capabilities']['settle_lost_runner'])
            self.assertIn('settle_lost_runner(task_id, expected_turn)', reused_card['next_action'])
            receipt = release.settle_lost_runner(self.store, self.origin, reused_task['id'], 1)
        self.assertEqual(receipt['reason_code'], 'pid_reused')
        self.assertIsNone(unrelated.poll(), 'unrelated live process on reused PID must remain untouched')
        self.assertEqual(self.store.get(reused_task['id'])['state'], 'unknown')

        # 2) Legacy live PID (no runner_identity) fails closed on both Step 1 and Step 2.
        legacy_live_task = self._active_task(state='cancelling', pid=unrelated.pid, runner_identity=None, write=False)
        self.assertFalse(recovery._runner_inactive(legacy_live_task))
        self.assertFalse(recovery.recovery_card(legacy_live_task)['capabilities']['settle_lost_runner'])
        with self.assertRaises(ValueError):
            release.settle_lost_runner(self.store, self.origin, legacy_live_task['id'], 1)
        self.assertEqual(self.store.get(legacy_live_task['id']), legacy_live_task)
        unknown_legacy = self.store.update(legacy_live_task['id'], state='unknown')
        with self.assertRaises(ValueError):
            release.release_only_task(self.store, self.origin, unknown_legacy['id'], 1, abandon=True)
        self.assertEqual(self.store.get(unknown_legacy['id']), unknown_legacy)

        # 3) Zombie PID (stat 'Z*' without EPERM) proves death for both legacy and identity-bearing tasks.
        zombie = _spawn_zombie()
        self.addCleanup(zombie.wait, 5)
        zombie_task = self._active_task(state='cancelling', pid=zombie.pid, runner_identity=None, write=False)
        with patch.object(recovery.os, 'kill', side_effect=PermissionError('eperm')):
            self.assertFalse(recovery.inspect_runner_liveness(zombie_task)['proven_dead'])
            self.assertFalse(recovery.recovery_card(zombie_task)['capabilities']['settle_lost_runner'])
        z_live = recovery.inspect_runner_liveness(zombie_task)
        self.assertTrue(z_live['proven_dead'])
        self.assertEqual(z_live['reason_code'], 'pid_zombie')
        self.assertTrue(recovery.recovery_card(zombie_task)['capabilities']['settle_lost_runner'])
        z_receipt = release.settle_lost_runner(self.store, self.origin, zombie_task['id'], 1)
        self.assertEqual(z_receipt['reason_code'], 'pid_zombie')
        self.assertEqual(self.store.get(zombie_task['id'])['state'], 'unknown')

        zombie2 = _spawn_zombie()
        self.addCleanup(zombie2.wait, 5)
        z2_ident = {
            'pid': zombie2.pid,
            'started_at': 'Thu Nov 26 03:33:02 2026',
            'command_sha256': hashlib.sha256(b'python3 runner.py').hexdigest(),
            'turn': 1,
            'launch_id': 'launch-1',
            'epoch': 1,
        }
        z2_task = self._active_task(state='running', pid=zombie2.pid, runner_identity=z2_ident, write=False)
        with patch.object(recovery.os, 'kill', side_effect=PermissionError('eperm')):
            self.assertFalse(recovery.inspect_runner_liveness(z2_task)['proven_dead'])
            self.assertFalse(recovery.recovery_card(z2_task)['capabilities']['settle_lost_runner'])
        self.assertTrue(recovery.recovery_card(z2_task)['capabilities']['settle_lost_runner'])
        self.assertEqual(release.settle_lost_runner(self.store, self.origin, z2_task['id'], 1)['reason_code'], 'pid_zombie')

    def test_runner_claim_records_path_free_identity_and_clears_on_turn_advance(self):
        task = self.store.create(self.origin, 'local', 'omp', str(self.root), 'SECRET_RUN_PROMPT', False)
        claimed = self.store.claim_launch(task['id'], 1, 1)

        class FakeBackend:
            def run(self, store, current, emit):
                from backend_contract import TurnResult
                self.running_snapshot = store.get(current['id'])
                return TurnResult('completed', 0, 'end_turn')

        stdout = io.StringIO()
        fake = FakeBackend()
        with patch.object(runner, 'backend_for', return_value=fake), \
                patch.object(recovery, '_runner_inactive', side_effect=AssertionError('publish/emit must pass check_liveness=False')), \
                redirect_stdout(stdout):
            rc = runner.run_task(
                self.store.path, task['id'],
                turn=1, launch_id=claimed['launch_id'], epoch=1,
            )
        self.assertEqual(rc, 0)
        published_lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        self.assertTrue(published_lines)
        self.assertTrue(all(ev['recovery']['capabilities']['settle_lost_runner'] is False for ev in published_lines))
        ident = fake.running_snapshot['runner_identity']
        self.assertEqual(ident['pid'], os.getpid())
        self.assertEqual(ident['turn'], 1)
        self.assertEqual(ident['launch_id'], claimed['launch_id'])
        self.assertEqual(ident['epoch'], 1)
        self.assertRegex(ident['command_sha256'], r'^[0-9a-f]{64}$')
        self.assertTrue(ident['started_at'])
        dumped = json.dumps(ident)
        self.assertNotIn(str(self.root), dumped)
        self.assertNotIn('SECRET_RUN_PROMPT', dumped)

        next_turn = self.store.reply(task['id'], self.origin, '', 'next', expected_turn=1, command_id='r1')
        self.assertEqual(next_turn['turn'], 2)
        self.assertNotIn('runner_identity', next_turn)

    def test_concurrent_settle_vs_settle_vs_finish_turn_vs_release_only_and_esrch_recheck(self):
        # 1) Concurrent settle_lost_runner: both succeed idempotently, only one :settled event emitted.
        dead_pid = _make_dead_pid()
        task = self._active_task(state='cancelling', pid=dead_pid)
        barrier = threading.Barrier(2)

        def run_settle():
            barrier.wait(3)
            return release.settle_lost_runner(self.store, self.origin, task['id'], 1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1, r2 = list(pool.map(lambda _: run_settle(), range(2)))
        self.assertEqual(r1, r2)
        settled_events = [e for e in self.store.events(task['id'], self.origin) if e['token'] == '1:settled']
        self.assertEqual(len(settled_events), 1)

        # 2) Concurrent finish_turn wins while settle_lost_runner is inspecting liveness.
        t_race = self._active_task(state='running', pid=dead_pid, write=False)
        entered, release_gate = threading.Event(), threading.Event()
        orig_inspect = release.inspect_runner_liveness

        def slow_inspect(snap):
            if snap['id'] == t_race['id']:
                entered.set()
                release_gate.wait(3)
            return orig_inspect(snap)

        with patch.object(release, 'inspect_runner_liveness', side_effect=slow_inspect), \
                ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(release.settle_lost_runner, self.store, self.origin, t_race['id'], 1)
            self.assertTrue(entered.wait(3))
            self.assertTrue(self.store.finish_turn(t_race['id'], 1, 'completed', 0, 'end_turn'))
            release_gate.set()
            with self.assertRaisesRegex(ValueError, 'snapshot changed'):
                fut.result(timeout=3)
        self.assertEqual(self.store.get(t_race['id'])['state'], 'completed')

        # 3) Concurrent release_only after settle_lost_runner works and keeps settle_lost_runner idempotent.
        t_rel = self._active_task(state='cancelling', pid=dead_pid, write=False)
        r_step1 = release.settle_lost_runner(self.store, self.origin, t_rel['id'], 1)
        with patch.object(release, 'NativeBackend', return_value=CloseBackend()):
            r_step2 = release.release_only_task(self.store, self.origin, t_rel['id'], 1)
        self.assertEqual(r_step2['state'], 'released')
        self.assertEqual(self.store.get(t_rel['id'])['state'], 'closed')
        self.assertEqual(release.settle_lost_runner(self.store, self.origin, t_rel['id'], 1), r_step1)

        # 4) Re-check ESRCH inside BEGIN IMMEDIATE rejects if PID becomes observable.
        t_esrch = self._active_task(state='running', pid=dead_pid, write=False)
        calls = [0]

        def kill_flaky(pid, sig):
            calls[0] += 1
            if calls[0] == 1:
                raise ProcessLookupError()
            return None

        with patch.object(recovery.os, 'kill', side_effect=kill_flaky), \
                patch.object(release.os, 'kill', side_effect=kill_flaky):
            with self.assertRaisesRegex(ValueError, 'observable inside transaction'):
                release.settle_lost_runner(self.store, self.origin, t_esrch['id'], 1)
        self.assertEqual(self.store.get(t_esrch['id'])['state'], 'running')

        # 5) Re-check OSError/PermissionError inside BEGIN IMMEDIATE fails closed as ValueError.
        calls_eperm = [0]

        def kill_eperm_second(pid, sig):
            calls_eperm[0] += 1
            if calls_eperm[0] == 1:
                raise ProcessLookupError()
            raise PermissionError('eperm inside tx')

        with patch.object(recovery.os, 'kill', side_effect=kill_eperm_second), \
                patch.object(release.os, 'kill', side_effect=kill_eperm_second):
            with self.assertRaisesRegex(ValueError, 'verified dead inside transaction'):
                release.settle_lost_runner(self.store, self.origin, t_esrch['id'], 1)
        self.assertEqual(self.store.get(t_esrch['id'])['state'], 'running')


class TwoStepAndFenceTests(unittest.TestCase):
    setUp = fixtures.EndedOwnerTests.setUp
    row = fixtures.EndedOwnerTests.row
    start = fixtures.EndedOwnerTests.start
    action = fixtures.EndedOwnerTests.action
    end_owner = fixtures.EndedOwnerTests.end_owner

    def test_strict_two_step_separation_and_unknown_descendants_contract(self):
        dead_pid = _make_dead_pid()
        task = self.start(write=True)
        self.store.update(
            task['id'],
            state='cancelling',
            runner_pid=dead_pid,
            launch_id='l-2step',
            acpx_record_id='rec-2step',
        )

        # Step 2 (release_only) rejects cancelling/running side-effect-free even with dead PID or abandon=True.
        rel_mod = importlib.import_module('callcli_plugin.release')
        for abandon in (False, True):
            before = self.store.get(task['id'])
            with patch.object(rel_mod, 'NativeBackend') as backend:
                with self.assertRaises(ValueError):
                    self.action('release_only', task, expected_turn=1, abandon=abandon)
                backend.assert_not_called()
            self.assertEqual(self.store.get(task['id']), before)

        # No turn_fences table before Step 1.
        with self.store.ro_connect() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='turn_fences'"
            ).fetchone())

        # Step 1 settles to unknown/HOLD retaining write lock without forging release_epoch or descendant stop proof.
        step1 = self.action('settle_lost_runner', task, expected_turn=1)
        self.assertEqual(set(step1), {'resource_recovery', 'receipt'})
        self.assertEqual(step1['resource_recovery'], {
            'task_id': task['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        receipt = step1['receipt']
        self.assertEqual(receipt['operation'], 'settle_lost_runner')
        self.assertIs(receipt['all_descendants_proven_stopped'], False)
        self.assertIs(receipt['arbitraryDetachedDescendantsProven'], False)
        settled_task = self.store.get(task['id'])
        self.assertEqual(settled_task['state'], 'unknown')
        self.assertEqual(settled_task['runner_pid'], 0)
        self.assertEqual(settled_task['turn_fenced'], 1)
        self.assertNotIn('release_epoch', settled_task)
        self.assertNotIn('resource_state', settled_task)
        self.assertNotIn('native_cleanup', settled_task)
        self.assertEqual(settled_task['runner_loss']['all_descendants_proven_stopped'], False)
        card1 = self.action('status', task)['recovery']
        self.assertTrue(card1['capabilities']['release_only'])
        self.assertFalse(card1['capabilities']['settle_lost_runner'])

        events = self.action('events', task)['events']
        settled_ev = [e for e in events if e['token'] == '1:settled'][0]
        self.assertEqual(settled_ev['kind'], 'unknown')
        self.assertIs(settled_ev['attention_required'], True)
        self.assertIs(settled_ev['all_descendants_proven_stopped'], False)

        # Write lock is retained between Step 1 and Step 2.
        with self.assertRaisesRegex(ValueError, 'Workspace is already owned by task '):
            self.start(write=True)

        # Step 2 (release_only) runs resolve->close->probe and releases write lock cleanly.
        backend = CloseBackend()
        with patch.object(rel_mod, 'NativeBackend', return_value=backend):
            step2 = self.action('release_only', task, expected_turn=1)
        self.assertEqual(step2['task']['state'], 'closed')
        self.assertEqual(step2['receipt']['business_state'], 'unknown')
        self.assertEqual(step2['receipt']['state'], 'released')
        self.assertEqual((backend.closes, backend.probes), (1, 1))
        successor = self.start(write=True)
        self.assertEqual(successor['state'], 'queued')

    def test_legacy_swarm_cancellation_preserves_metadata_and_pending_intervention(self):
        dead_pid = _make_dead_pid()
        task = self.start(write=True)
        tid = task['id']
        # Exercise an AGY native Swarm cancellation with a missing legacy runner,
        # no runner_identity, in-flight send_started dialogue, native_cleanup_receipts open row,
        # pending intervention, original native_session_id / native_cancel_id.
        self.store.update(
            tid,
            agent='agy',
            agy_swarm='native',
            agy_mode='swarm',
            launch_turn=1,
            launch_id='launch-anon-1652',
            control_epoch=1,
            state='running',
            runner_pid=dead_pid,
            native_phase='background_pending',
            native_session_id='native-sid-anon',
            native_input={'accepting': True, 'turn': 1, 'launch_id': 'launch-anon-1652', 'epoch': 1},
            native_observation={'turn': 1, 'input_available': True, 'history_degraded': False},
        )
        self.store.dialogue(tid, self.mod.capture_origin(lambda k, d='': self.env.get(k, d), 'default'),
                            'SECRET_DIALOGUE', expected_turn=1, command_id='dlg-send')
        self.store.native_dialogue_claim(tid, 1, 'launch-anon-1652', 1)
        self.store.native_dialogue_state(tid, 1, 'launch-anon-1652', 1, 'dlg-send', 'send_started')
        self.store.native_cleanup_owner(tid, 1, 'launch-anon-1652', 1)
        self.store.intervene(tid, self.mod.capture_origin(lambda k, d='': self.env.get(k, d), 'default'),
                             'SECRET_INTERVENE', 'iv-pending', expected_turn=1)
        self.store.request_cancel(tid, self.mod.capture_origin(lambda k, d='': self.env.get(k, d), 'default'))
        # Re-establish pending intervention alongside cancelling + native_cancel_id to mirror both cases cleanly.
        self.store.update(
            tid,
            state='cancelling',
            native_cancel_id='cancel-id-anon',
            intervention={'command_id': 'iv-pending', 'prompt': 'SECRET_INTERVENE', 'source_turn': 1, 'status': 'pending'},
        )
        # Restore iv-pending in commands as pending too.
        with self.store.connect() as db:
            raw = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (tid,)).fetchone()[0])
            raw['commands']['iv-pending']['status'] = 'pending'
            raw['commands']['dlg-send']['status'] = 'send_started'
            db.execute('UPDATE tasks SET data=? WHERE id=?', (json.dumps(raw), tid))
        self.store.event(tid, '1:stage:1', 'stage', 'working', turn=1)
        before = self.store.get(tid)

        # Cross-route recovery_status before Step 1.
        self.env.update(HERMES_SESSION_ID='current', HERMES_SESSION_KEY='other-route')
        pre_rec = self.action('recovery_status', task)
        self.assertEqual(pre_rec['resource_recovery'], {
            'task_id': tid, 'turn': 1, 'business_state': 'cancelling',
            'resource_state': 'cancelling', 'write': True, 'receipt': None,
        })

        # Step 1 via current-profile cross-route caller returns narrow projection ONLY.
        res1 = self.action('settle_lost_runner', task, expected_turn=1)
        self.assertEqual(set(res1), {'resource_recovery', 'receipt'})
        self.assertEqual(res1['resource_recovery'], {
            'task_id': tid, 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        dumped_res1 = json.dumps(res1)
        for hidden in ('SECRET_', 'current', 'other-route', '"old"', 'route', 'chat', 'topic',
                       'native-sid-anon', str(self.root)):
            self.assertNotIn(hidden, dumped_res1)
        after1 = self.store.get(tid)
        self.assertEqual(after1['state'], 'unknown')
        self.assertEqual(after1['runner_pid'], 0)
        self.assertEqual(after1['prompt'], '')
        self.assertEqual(after1['turn_fenced'], 1)
        self.assertEqual(after1['native_phase'], 'unknown')
        self.assertIs(after1['native_input']['accepting'], False)
        self.assertIs(after1['native_observation']['input_available'], False)
        self.assertEqual(after1['commands']['dlg-send']['status'], 'unknown')
        self.assertEqual(after1['commands']['iv-pending']['status'], 'pending')
        self.assertEqual(after1['intervention']['status'], 'pending')
        for preserved in ('origin', 'controller', 'control_epoch', 'native_session_id', 'native_cancel_id', 'launch_id', 'cwd', 'write'):
            self.assertEqual(after1[preserved], before[preserved])
        self.assertNotIn('native_cleanup', after1)
        self.assertNotIn('resource_state', after1)
        self.assertNotIn('release_epoch', after1)

        # Pending intervention stays non-resumable on original owner too.
        orig_origin = self.mod.Origin(**before['origin'])
        self.assertEqual(self.store.advance_intervention(tid, orig_origin), (after1, False))
        self.assertEqual(
            self.store.intervene(tid, orig_origin, 'SECRET_INTERVENE', 'iv-pending', expected_turn=1),
            (after1, False),
        )
        with self.assertRaises(ValueError):
            self.store.intervene(tid, orig_origin, 'SECRET_INTERVENE', 'iv-new', expected_turn=1)
        self.assertEqual(self.store.get(tid), after1)

        # Between Step 1 & Step 2: recovery_status is strictly read-only and reports unknown/unknown/None.
        db_bytes = self.store.path.read_bytes()
        mid_rec = self.action('recovery_status', task)
        self.assertEqual(self.store.path.read_bytes(), db_bytes)
        self.assertEqual(mid_rec['resource_recovery'], {
            'task_id': tid, 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        self.assertEqual(mid_rec['diagnostic']['native_phase'], 'unknown')
        self.assertEqual(mid_rec['diagnostic']['intervention_status'], 'pending')

        # Write lock retained until explicit abandon=True on native task.
        with self.assertRaises(ValueError):
            self.start(write=True)
        rel_mod = importlib.import_module('callcli_plugin.release')
        with patch.object(rel_mod, 'NativeBackend', side_effect=AssertionError('ACPX forbidden on native')):
            held = self.action('release_only', task, expected_turn=1, abandon=False)
            self.assertEqual(held['receipt']['reason_code'], 'exact_close_unavailable')
            abandoned = self.action('release_only', task, expected_turn=1, abandon=True)
        self.assertEqual(abandoned['receipt']['state'], 'released')
        self.assertEqual(abandoned['task']['origin'], before['origin'])
        self.assertEqual(abandoned['task']['controller'], before['controller'])
        self.assertEqual(abandoned['task']['native_session_id'], 'native-sid-anon')
        self.assertEqual(abandoned['task']['native_cancel_id'], 'cancel-id-anon')

        post_bytes = self.store.path.read_bytes()
        post_rec = self.action('recovery_status', task)
        self.assertEqual(self.store.path.read_bytes(), post_bytes)
        self.assertEqual(post_rec['resource_recovery']['business_state'], 'unknown')
        self.assertEqual(post_rec['resource_recovery']['resource_state'], 'released')
        self.assertEqual(self.start(write=True)['state'], 'queued')

    def test_exact_turn_fence_blocks_python_store_and_raw_sqlite_while_allowing_exact_exceptions(self):
        dead_pid = _make_dead_pid()
        task = self.start(write=True)
        tid = task['id']
        self.store.update(tid, state='running', runner_pid=dead_pid, launch_id='l-fence', acpx_record_id='rec-fence')
        other = self.start(write=False)

        raw_conn = sqlite3.connect(self.store.path)
        self.addCleanup(raw_conn.close)

        self.action('settle_lost_runner', task, expected_turn=1)
        settled = self.store.get(tid)

        # Python Store guards reject/ignore late turn writes.
        self.assertFalse(self.store.event(tid, 'late:1', 'stage', 'late', turn=1))
        self.assertFalse(self.store.event(tid, 'late:0', 'stage', 'late', turn=0))
        self.assertFalse(self.store.event(tid, 'late:noturn', 'stage', 'late'))
        self.assertFalse(self.store.finish_turn(tid, 1, 'completed', 0, 'end_turn'))
        self.assertEqual(self.store.finish_launch(tid, 1, 'l-fence', 'late-proc')['process_id'], settled['process_id'])
        self.assertFalse(self.store.native_owner_diagnostics(tid, 1, 'l-fence', 1, extra='late'))
        self.assertEqual(self.store.native_begin_unload(tid, 1, 'l-fence', 1, {}), 'stale')
        with self.assertRaises(ValueError):
            self.store.update(tid, state='running')
        with self.assertRaises(ValueError):
            self.store.claim_launch(tid, 1)
        with self.assertRaises(ValueError):
            self.store.begin_close(tid, self.mod.capture_origin(lambda k, d='': self.env.get(k, d), 'default'))

        # Raw pre-opened sqlite3 connection cannot insert/update/delete fenced turn events or tasks.
        for sql, params in (
            ('INSERT INTO events VALUES (?,?,?)', (tid, 'raw:1', json.dumps({'turn': 1, 'kind': 'stage'}))),
            ('INSERT INTO events VALUES (?,?,?)', (tid, 'raw:0', json.dumps({'turn': 0, 'kind': 'stage'}))),
            ('INSERT INTO events VALUES (?,?,?)', (tid, 'raw:null', json.dumps({'kind': 'stage'}))),
            ('INSERT INTO events VALUES (?,?,?)', (tid, 'raw:badjson', '{malformed')),
            ('UPDATE events SET data=? WHERE task=?', (json.dumps({'turn': 1, 'kind': 'tampered'}), tid)),
            ('DELETE FROM events WHERE task=?', (tid,)),
            ('UPDATE tasks SET data=? WHERE id=?', (json.dumps(dict(settled, state='running')), tid)),
            ('UPDATE tasks SET data=? WHERE id=?', ('{malformed', tid)),
            ('UPDATE tasks SET owner=? WHERE id=?', ('forged', tid)),
            ('DELETE FROM tasks WHERE id=?', (tid,)),
            ('INSERT OR REPLACE INTO tasks VALUES (?,?,?)', (tid, json.dumps(settled['origin']), json.dumps(dict(settled, state='running')))),
        ):
            with self.subTest(sql=sql, params=params):
                with self.assertRaises(sqlite3.IntegrityError):
                    raw_conn.execute(sql, params)
                raw_conn.rollback()

        # Exception 1: exact no-op UPDATE succeeds.
        raw_data = raw_conn.execute('SELECT data FROM tasks WHERE id=?', (tid,)).fetchone()[0]
        raw_conn.execute('UPDATE tasks SET data=? WHERE id=?', (raw_data, tid))
        raw_conn.commit()

        # Exception 2: pre-fence close_diagnostic-only on unknown succeeds (and resolve failure uses it).
        rel_mod = importlib.import_module('callcli_plugin.release')
        class ResolveFailBackend(CloseBackend):
            def resolve(self, policy):
                raise rel_mod.BackendFailure('load', 'backend_unavailable', {'operation': 'resolve', 'substep': 'load_runtime'})

        with patch.object(rel_mod, 'NativeBackend', return_value=ResolveFailBackend()):
            held = self.action('release_only', task, expected_turn=1)
        self.assertEqual(held['receipt']['stage'], 'load')
        self.assertEqual(self.store.get(tid)['close_diagnostic']['substep'], 'load_runtime')

        # Attempting to change state alongside close_diagnostic is aborted by SQL trigger.
        with_diag = self.store.get(tid)
        with self.assertRaises(sqlite3.IntegrityError):
            raw_conn.execute(
                'UPDATE tasks SET data=? WHERE id=?',
                (json.dumps(dict(with_diag, state='running', close_diagnostic={'stage': 'load'})), tid),
            )
        raw_conn.rollback()

        # Exception 3: Release._publish via release_fences works seamlessly after turn_fences was installed first.
        with patch.object(rel_mod, 'NativeBackend', return_value=CloseBackend()):
            released = self.action('release_only', task, expected_turn=1)
        self.assertEqual(released['task']['state'], 'closed')
        self.assertEqual(released['receipt']['state'], 'released')

        # Also verify the reverse order: release_fences already installed on another task BEFORE Step 1 on a new task.
        second = self.start(write=True)
        self.store.update(second['id'], state='running', runner_pid=dead_pid, launch_id='l-sec', acpx_record_id='rec-sec')
        self.action('settle_lost_runner', second, expected_turn=1)
        with patch.object(rel_mod, 'NativeBackend', return_value=CloseBackend()):
            self.assertEqual(self.action('release_only', second, expected_turn=1)['task']['state'], 'closed')

        # Unrelated tasks remain completely writable.
        self.store.update(other['id'], state='running')
        self.assertTrue(self.store.event(other['id'], '1:ok', 'stage', 'still works', turn=1))
        self.assertEqual(self.store.get(other['id'])['state'], 'running')

    def test_auth_readonly_and_all_three_surfaces_hermes_cli_omp(self):
        dead_pid = _make_dead_pid()

        # 1) Hermes surface: auth gates + recovery_status byte-identical + Step 1 -> Step 2.
        h_task = self.start(write=True)
        self.store.update(h_task['id'], state='cancelling', runner_pid=dead_pid, acpx_record_id='rec-h')
        for bad_profile in ('foreign', 'standalone', 'omp-extension'):
            self.ctx.profile_name = bad_profile
            with self.assertRaises(PermissionError):
                self.action('settle_lost_runner', h_task, expected_turn=1)
        self.ctx.profile_name = 'default'
        self.env.update(HERMES_SESSION_ID='current', HERMES_SESSION_KEY='other-route')
        with self.assertRaises(PermissionError):
            self.action('status', h_task)
        before_bytes = self.store.path.read_bytes()
        r_pre = self.action('recovery_status', h_task)
        self.assertEqual(self.store.path.read_bytes(), before_bytes)
        self.assertEqual(r_pre['resource_recovery']['resource_state'], 'cancelling')
        res_h1 = self.action('settle_lost_runner', h_task, expected_turn=1)
        self.assertEqual(set(res_h1), {'resource_recovery', 'receipt'})
        self.assertEqual(res_h1['resource_recovery'], {
            'task_id': h_task['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        for hidden in ('current', 'other-route', '"old"', 'route', str(self.root)):
            self.assertNotIn(hidden, json.dumps(res_h1))
        mid_bytes = self.store.path.read_bytes()
        r_mid = self.action('recovery_status', h_task)
        self.assertEqual(self.store.path.read_bytes(), mid_bytes)
        self.assertEqual((r_mid['resource_recovery']['business_state'], r_mid['resource_recovery']['resource_state']), ('unknown', 'unknown'))
        self.assertIsNone(r_mid['resource_recovery']['receipt'])
        with patch.object(importlib.import_module('callcli_plugin.release'), 'NativeBackend', return_value=CloseBackend()):
            self.action('release_only', h_task, expected_turn=1)
        post_bytes = self.store.path.read_bytes()
        r_post = self.action('recovery_status', h_task)
        self.assertEqual(self.store.path.read_bytes(), post_bytes)
        self.assertEqual((r_post['resource_recovery']['business_state'], r_post['resource_recovery']['resource_state']), ('unknown', 'released'))
        self.assertEqual(self.store.get(h_task['id'])['origin'], h_task['origin'])

        # 2) Standalone Collaboration API + CLI main() surface.
        cli_db = self.root / 'cli.sqlite3'
        c = collab.Collaboration(cli_db, launch=lambda t: None)
        c1 = c.connect('omp')['client_id']
        c2 = c.connect('pi')['client_id']
        ct = c.start(c1, agent='omp', cwd=str(self.root), prompt='PRIVATE_CLI_PROMPT', write=True)
        c.store.update(ct['id'], state='running', runner_pid=dead_pid, acpx_record_id='rec-cli')
        with self.assertRaises(PermissionError):
            c.settle_lost_runner(c2 + '-invalid', ct['id'], expected_turn=1)
        cli_before = cli_db.read_bytes()
        self.assertEqual(c.recovery_status(c2, ct['id'])['resource_recovery']['resource_state'], 'running')
        self.assertEqual(cli_db.read_bytes(), cli_before)

        out = io.StringIO()
        with patch.object(collab, 'Collaboration', return_value=c), redirect_stdout(out):
            rc = collab.main(['--db', str(cli_db), '--client', c2, 'settle_lost_runner', '--task', ct['id'], '--expected-turn', '1'])
        self.assertEqual(rc, 0, out.getvalue())
        cli_step1 = json.loads(out.getvalue())
        self.assertEqual(set(cli_step1), {'resource_recovery', 'receipt'})
        self.assertEqual(cli_step1['resource_recovery']['resource_state'], 'unknown')
        self.assertEqual(cli_step1['receipt']['operation'], 'settle_lost_runner')
        self.assertEqual(cli_step1['receipt']['turn_fenced'], 1)
        self.assertIs(cli_step1['receipt']['all_descendants_proven_stopped'], False)
        self.assertNotIn(c1, out.getvalue())
        self.assertNotIn(c2, out.getvalue())
        self.assertNotIn('PRIVATE_CLI_PROMPT', out.getvalue())
        self.assertNotIn(str(self.root), out.getvalue())
        self.assertEqual(c.store.get(ct['id'])['state'], 'unknown')

        with patch.object(release, 'NativeBackend', return_value=CloseBackend()):
            cli_step2 = c.release_only(c2, ct['id'], expected_turn=1)
        self.assertEqual(cli_step2['state'], 'closed')
        self.assertEqual(c.recovery_status(c2, ct['id'])['resource_recovery']['resource_state'], 'released')

        # 3) OMP HostBridge surface (cross-host recovery_status -> settle_lost_runner -> release_only, no secret leak).
        omp_db = self.root / 'omp.sqlite3'
        hb = HostBridge(omp_db, launch=lambda t: None)
        h1 = {'session_id': 'SECRET_OMP_S1', 'agent_id': 'SECRET_OMP_A1'}
        h2 = {'session_id': 'SECRET_OMP_S2', 'agent_id': 'SECRET_OMP_A2'}
        k1 = hb.bind(h1)
        k2 = hb.bind(h2)
        ot = hb.handle(h1, k1, {'action': 'start', 'agent': 'agy', 'cwd': str(self.root), 'prompt': 'SECRET_OMP_PROMPT', 'write': True})['task']
        hb.store.update(ot['id'], state='cancelling', runner_pid=dead_pid, agy_swarm='native', native_session_id='nat-omp')

        with self.assertRaises(PermissionError):
            hb.handle(h2, k1, {'action': 'settle_lost_runner', 'task_id': ot['id'], 'expected_turn': 1})
        omp_before = omp_db.read_bytes()
        obs = hb.observe(h2, {'action': 'recovery_status', 'task_id': ot['id']})
        self.assertEqual(omp_db.read_bytes(), omp_before)
        self.assertEqual(obs['resource_recovery']['resource_state'], 'cancelling')

        s1 = hb.handle(h2, k2, {'action': 'settle_lost_runner', 'task_id': ot['id'], 'expected_turn': 1})
        self.assertEqual(set(s1), {'resource_recovery', 'receipt'})
        self.assertEqual(s1['resource_recovery']['business_state'], 'unknown')
        self.assertEqual(s1['resource_recovery']['resource_state'], 'unknown')
        self.assertEqual(s1['receipt']['operation'], 'settle_lost_runner')
        self.assertEqual(s1['receipt']['turn_fenced'], 1)
        self.assertIs(s1['receipt']['all_descendants_proven_stopped'], False)
        for secret in (*h1.values(), *h2.values(), k1, k2, 'SECRET_OMP_PROMPT', 'nat-omp', str(self.root)):
            self.assertNotIn(secret, json.dumps(s1))

        s2 = hb.handle(h2, k2, {'action': 'release_only', 'task_id': ot['id'], 'expected_turn': 1, 'abandon': True})
        self.assertEqual(s2['task']['resource_state'], 'released')
        self.assertEqual(hb.observe(h2, {'action': 'recovery_status', 'task_id': ot['id']})['resource_recovery']['resource_state'], 'released')

    def test_narrow_return_projection_contract_and_zero_leak_across_hermes_cli_omp(self):
        canary_dir = self.root / 'CANARY_PRIVATE_DIR'
        canary_dir.mkdir()
        forbidden_keys = {
            'task', 'recovery', 'close_receipt', 'actor', 'origin', 'controller', 'origin_context',
            'cwd', 'prompt', 'questions', 'answers', 'commands', 'intervention', 'error',
            'settlement_note', 'runner_pid', 'lost_pid', 'launch_id', 'native_session_id',
            'acpx_record_id', 'runtime_links', 'host_binding', 'owned_by_bound_host', 'group',
            'resource', 'skills', 'runner_loss', 'settled_at', 'liveness_check', 'risk',
        }

        def assert_no_forbidden_keys(obj):
            if isinstance(obj, dict):
                self.assertFalse(forbidden_keys & set(obj), f'Unexpected leaked keys: {forbidden_keys & set(obj)}')
                for v in obj.values():
                    assert_no_forbidden_keys(v)
            elif isinstance(obj, list):
                for v in obj:
                    assert_no_forbidden_keys(v)

        def seed_sensitive_fields(store, tid, launch_id):
            store.update(
                tid,
                state='cancelling',
                runner_pid=_make_dead_pid(),
                resource='CANARY_RESOURCE_SECRET',
                group='CANARY_GROUP_SECRET',
                questions=['CANARY_QUESTION_ID'],
                answers={'CANARY_QUESTION_ID': 'CANARY_ANSWER_SECRET'},
                error='CANARY_ERROR_SECRET',
                settlement_note='CANARY_NOTE_SECRET',
                native_session_id='CANARY_NATIVE_SESS',
                acpx_record_id='CANARY_ACPX_REC',
                launch_id=launch_id or 'CANARY_LAUNCH_ID',
                commands={
                    'CANARY_CMD_ID': {
                        'kind': 'dialogue', 'command_id': 'CANARY_CMD_ID', 'prompt': 'CANARY_CMD_PROMPT',
                        'status': 'send_started', 'turn': 1,
                    },
                },
                intervention={
                    'command_id': 'CANARY_IV_ID', 'prompt': 'CANARY_IV_PROMPT',
                    'source_turn': 1, 'status': 'pending',
                },
            )

        expected_receipt = {
            'operation': 'settle_lost_runner',
            'state': 'unknown',
            'phase': 'hold',
            'stage': 'runner',
            'reason_code': 'pid_not_found',
            'turn_fenced': 1,
            'prior_state': 'cancelling',
            'business_state': 'unknown',
            'resource_state': 'unknown',
            'external_close_attempted': False,
            'all_descendants_proven_stopped': False,
            'arbitraryDetachedDescendantsProven': False,
        }

        # 1) Hermes cross-route settle_lost_runner + tamper + Step 2 replay.
        self.env.update(
            HERMES_SESSION_ID='CANARY_OLD_SESSION',
            HERMES_SESSION_KEY='CANARY_OLD_ROUTE',
            HERMES_SESSION_CHAT_ID='CANARY_OLD_CHAT',
            HERMES_SESSION_THREAD_ID='CANARY_OLD_THREAD',
        )
        t_h = self.c.handle({
            'action': 'start', 'agent': 'agy', 'model': 'ocs', 'cwd': str(canary_dir),
            'prompt': 'CANARY_PROMPT_SECRET', 'write': True, 'group': 'CANARY_GROUP_SECRET',
        })['task']
        seed_sensitive_fields(self.store, t_h['id'], 'CANARY_LAUNCH_ID')
        self.env.update(
            HERMES_SESSION_ID='CANARY_CALLER_SESSION',
            HERMES_SESSION_KEY='CANARY_CALLER_ROUTE',
            HERMES_SESSION_CHAT_ID='CANARY_CALLER_CHAT',
            HERMES_SESSION_THREAD_ID='CANARY_CALLER_THREAD',
        )
        res_h = self.action('settle_lost_runner', t_h, expected_turn=1)
        expected_rr_h = {
            'task_id': t_h['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        }
        self.assertEqual(set(res_h), {'resource_recovery', 'receipt'})
        self.assertEqual(res_h['resource_recovery'], expected_rr_h)
        self.assertEqual(res_h['receipt'], expected_receipt)
        self.assertEqual(res_h['resource_recovery'], self.action('recovery_status', t_h)['resource_recovery'])
        assert_no_forbidden_keys(res_h)
        dumped_h = json.dumps(res_h)
        for secret in ('CANARY_', str(canary_dir), str(self.root)):
            self.assertNotIn(secret, dumped_h)

        # Maliciously tampered turn_fences.receipt & tasks.data must still sanitize strictly to closed defaults.
        with self.store.connect() as db:
            db.execute(
                'UPDATE turn_fences SET receipt=? WHERE task=?',
                (json.dumps({
                    'operation': 'settle-lost-runner',
                    'state': 'CANARY_TAMPER_STATE',
                    'phase': 'CANARY_TAMPER_PHASE',
                    'stage': 'CANARY_TAMPER_STAGE',
                    'reason_code': 'CANARY_TAMPER_REASON',
                    'turn_fenced': True,
                    'previous_state': ['CANARY_TAMPER_PRIOR'],
                    'business_state': 'CANARY_TAMPER_BIZ',
                    'resource_state': 'CANARY_TAMPER_RES',
                    'external_close_attempted': ['CANARY_TAMPER_EXT'],
                    'all_descendants_proven_stopped': 'yes',
                    'arbitraryDetachedDescendantsProven': 1,
                    'actor': {'session_id': 'CANARY_TAMPER_ACTOR'},
                    'risk': 'CANARY_TAMPER_RISK',
                    'extra': 'CANARY_TAMPER_EXTRA',
                }), t_h['id']),
            )
        tampered_direct = recovery.lost_runner_settlement_projection(
            {'id': {'nested': 'CANARY_TAMPER_ID'}, 'state': {'bad': 'CANARY_S'}, 'turn': True, 'write': 'yes'},
            {'operation': 'settle-lost-runner', 'previous_state': 'running', 'actor': 'CANARY_TAMPER_A', 'risk': 'CANARY_TAMPER_R'},
            {'state': 'released', 'operation': 'CANARY_BAD_OP', 'business_state': 'CANARY_BAD_B', 'external_close_attempted': 'nope'},
            task_id='literal-task-id',
        )
        self.assertEqual(tampered_direct, {
            'resource_recovery': {
                'task_id': 'literal-task-id', 'turn': None, 'business_state': 'unknown',
                'resource_state': 'released', 'write': False,
                'receipt': {'state': 'released', 'operation': 'unknown', 'business_state': 'unknown', 'external_close_attempted': None},
            },
            'receipt': {
                'operation': 'settle_lost_runner', 'state': 'unknown', 'phase': 'hold', 'stage': 'runner',
                'reason_code': 'unknown', 'turn_fenced': None, 'prior_state': 'running',
                'business_state': 'unknown', 'resource_state': 'unknown',
                'external_close_attempted': False, 'all_descendants_proven_stopped': False,
                'arbitraryDetachedDescendantsProven': False,
            },
        })
        self.assertNotIn('CANARY_', json.dumps(tampered_direct))
        replayed_tamper = self.action('settle_lost_runner', t_h, expected_turn=1)
        self.assertNotIn('CANARY_', json.dumps(replayed_tamper))
        self.assertIsNone(replayed_tamper['receipt']['turn_fenced'])
        self.assertEqual(replayed_tamper['receipt']['reason_code'], 'unknown')

        # Restore clean fence receipt, run Step 2 release_only (retaining old return shape), and replay Step 1.
        with self.store.connect() as db:
            db.execute('UPDATE turn_fences SET receipt=? WHERE task=?', (json.dumps(expected_receipt), t_h['id']))
        rel_h = self.action('release_only', t_h, expected_turn=1, abandon=True)
        self.assertEqual(set(rel_h), {'task', 'receipt', 'recovery'})
        self.assertEqual(rel_h['task']['resource_state'], 'released')
        replay_after_rel = self.action('settle_lost_runner', t_h, expected_turn=1)
        self.assertEqual(set(replay_after_rel), {'resource_recovery', 'receipt'})
        self.assertEqual(replay_after_rel['resource_recovery'], {
            'task_id': t_h['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'released', 'write': True,
            'receipt': {
                'state': 'released', 'operation': 'explicit-abandonment',
                'business_state': 'unknown', 'external_close_attempted': False,
            },
        })
        self.assertEqual(replay_after_rel['receipt'], expected_receipt)
        self.assertNotIn('CANARY_', json.dumps(replay_after_rel))

        # 2) CLI cross-caller settle_lost_runner (API + collab.main).
        cli_db = self.root / 'canary_cli.sqlite3'
        cli_fac = collab.Collaboration(cli_db, launch=lambda t: None)
        cli_old = 'CANARY_OLD_CLIENT'
        cli_caller = 'CANARY_CALLER_CLIENT'
        with cli_fac.store.connect() as db:
            db.execute('INSERT INTO clients VALUES (?,?)', (cli_old, 'omp'))
            db.execute('INSERT INTO clients VALUES (?,?)', (cli_caller, 'pi'))
        t_cli = cli_fac.start(cli_old, agent='omp', cwd=str(canary_dir), prompt='CANARY_PROMPT_SECRET', write=True)
        seed_sensitive_fields(cli_fac.store, t_cli['id'], 'CANARY_LAUNCH_ID')
        out_cli = io.StringIO()
        with patch.object(collab, 'Collaboration', return_value=cli_fac), redirect_stdout(out_cli):
            rc = collab.main(['--db', str(cli_db), '--client', cli_caller, 'settle_lost_runner',
                              '--task', t_cli['id'], '--expected-turn', '1'])
        self.assertEqual(rc, 0, out_cli.getvalue())
        res_cli = json.loads(out_cli.getvalue())
        self.assertEqual(set(res_cli), {'resource_recovery', 'receipt'})
        self.assertEqual(res_cli['resource_recovery'], {
            'task_id': t_cli['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        self.assertEqual(res_cli['receipt'], expected_receipt)
        assert_no_forbidden_keys(res_cli)
        for secret in ('CANARY_', str(canary_dir), cli_old, cli_caller):
            self.assertNotIn(secret, out_cli.getvalue())

        # 3) OMP cross-host settle_lost_runner (omp_bridge.py subprocess).
        omp_db = self.root / 'canary_omp.sqlite3'
        hb = HostBridge(omp_db, launch=lambda t: None)
        host_old = {'session_id': 'CANARY_OLD_OMP_SESS', 'agent_id': 'CANARY_OLD_OMP_AGENT'}
        host_new = {'session_id': 'CANARY_OMP_SESS', 'agent_id': 'CANARY_OMP_AGENT'}
        cap_old = hb.bind(host_old)
        cap_new = hb.bind(host_new)
        t_omp = hb.handle(host_old, cap_old, {
            'action': 'start', 'agent': 'agy', 'cwd': str(canary_dir),
            'prompt': 'CANARY_PROMPT_SECRET', 'write': True, 'group': 'CANARY_GROUP_SECRET',
        })['task']
        seed_sensitive_fields(hb.store, t_omp['id'], 'CANARY_LAUNCH_ID')
        proc_omp = subprocess.run(
            [sys.executable, '-B', str(Path(__file__).with_name('omp_bridge.py'))],
            input=json.dumps({
                'db': str(omp_db), 'host': host_new, 'capability': cap_new,
                'args': {'action': 'settle_lost_runner', 'task_id': t_omp['id'], 'expected_turn': 1},
            }),
            text=True, capture_output=True, timeout=5,
        )
        self.assertEqual(proc_omp.returncode, 0, proc_omp.stdout + proc_omp.stderr)
        res_omp = json.loads(proc_omp.stdout)
        self.assertEqual(set(res_omp), {'resource_recovery', 'receipt'})
        self.assertEqual(res_omp['resource_recovery'], {
            'task_id': t_omp['id'], 'turn': 1, 'business_state': 'unknown',
            'resource_state': 'unknown', 'write': True, 'receipt': None,
        })
        self.assertEqual(res_omp['receipt'], expected_receipt)
        assert_no_forbidden_keys(res_omp)
        for secret in ('CANARY_', str(canary_dir), cap_old, cap_new):
            self.assertNotIn(secret, proc_omp.stdout)

        # Cross-surface parity across Hermes, CLI, and OMP.
        self.assertEqual(res_h['receipt'], res_cli['receipt'])
        self.assertEqual(res_cli['receipt'], res_omp['receipt'])
        self.assertEqual(set(res_h['resource_recovery']), set(res_cli['resource_recovery']))
        self.assertEqual(set(res_cli['resource_recovery']), set(res_omp['resource_recovery']))


if __name__ == '__main__':
    unittest.main()
