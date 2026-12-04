"""Public offline Swarm bridge with native ACP fixture, no provider."""
import contextlib
import io
import json
import os
from pathlib import Path
import select
import sqlite3
import sys
import tempfile
import textwrap
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from bridge import Origin, Store
from collab import Collaboration
from agy_native import _classify_swarm_slice
from runner import run_task


@contextlib.contextmanager
def _in_process_ro_connect(self):
    """Avoid Apple libsqlite3 same-process ?mode=ro + BEGIN IMMEDIATE disk I/O errors in threaded tests."""
    with contextlib.closing(sqlite3.connect(self.path, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        yield db


def _needs_in_process_ro_workaround():
    if sys.platform != 'darwin':
        return False
    exe = os.path.realpath(sys.executable)
    return (
        exe.startswith('/usr/bin/')
        or exe.startswith('/System/Library/')
        or '/CommandLineTools/' in exe
        or '/Xcode.app/' in exe
    )


def _in_process_ro_patch(enabled=True):
    if enabled and _needs_in_process_ro_workaround():
        return patch.object(Store, 'ro_connect', _in_process_ro_connect)
    return contextlib.nullcontext()


def _make_fake_clock():
    clock = [0.0]
    timer = SimpleNamespace(
        monotonic=lambda: clock[0],
        time=lambda: 1000.0 + clock[0],
        sleep=time.sleep,
    )
    return clock, timer


def _wait_until(predicate, msg='Expected state did not arrive', timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(msg)


def _obs_matches(c, client, task_id, *, reason, last_success_at):
    obs = c.status(client, task_id).get('native_observation') or {}
    return obs.get('response_pending_reason') == reason and obs.get('last_success_at') == last_success_at


def _advance_fake_clock(clock, c, client, task_id, target, *, step=50.0):
    while clock[0] < target:
        nxt = min(target, clock[0] + step)
        clock[0] = nxt
        _wait_until(
            lambda exp=1000.0 + nxt: c.status(client, task_id).get('native_observation', {}).get('last_success_at') == exp,
            f'Fake clock did not observe pass at {nxt}',
        )
    settle = target + 0.5
    clock[0] = settle
    _wait_until(
        lambda exp=1000.0 + settle: c.status(client, task_id).get('native_observation', {}).get('last_success_at') == exp,
        f'Fake clock did not complete pass after {target}',
    )

class SwarmThinTests(unittest.TestCase):
    @contextlib.contextmanager
    def workspace(self, fault='normal', in_process_ro=False):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            executable=root/'agy'
            executable.write_text('#!'+sys.executable+'\n'+(Path(__file__).parent/'fixtures/agy_native_agent.py').read_text())
            executable.chmod(0o700)
            with patch.dict(os.environ,PATH=str(root)+os.pathsep+os.environ['PATH'],AGY_NATIVE_FIXTURE=directory,
                    AGY_SWARM_THIN=fault), patch('updates.DEFAULT_LOCK_ROOT',root/'locks'), \
                    patch('updates.ensure_current',return_value={'decision':'fixture'}), \
                    _in_process_ro_patch(in_process_ro), \
                    contextlib.redirect_stdout(io.StringIO()):
                c=Collaboration(root/'tasks.db',launch=lambda task:None)
                client=c.connect('hermes')['client_id']
                task=c.start(client,agent='agy',model='ocs',cwd=directory,prompt='Write the requested short result',write=True)
                thread=threading.Thread(target=run_task,args=(c.store.path,task['id']),kwargs=dict(turn=1,launch_id=task['launch_id'],epoch=1))
                thread.start()
                try:yield root,c,client,task,thread
                finally:
                    if thread.is_alive():c.cancel(client,task['id']);thread.join(20)
                    self.assertFalse(thread.is_alive())

    def test_native_public_answer_without_member_receipts_completes_and_closes(self):
        with self.workspace() as (root,c,client,task,thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'completed',status.get('settlement_note'))
            self.assertEqual((root/'result.txt').read_text(),'initial')
            self.assertEqual([e['text'] for e in c.events(client,task['id']) if e['kind']=='answer'],['Native final initial'])
            prompt=(root/'prompt').read_text()
            self.assertTrue(prompt.startswith('/swarm\n'))
            self.assertNotIn('CALLCLI_RESULT',prompt)
            self.assertNotIn('report to @coordinator',prompt)
            self.assertNotIn('agy_worker_model',status)
            self.assertFalse(status['native_cleanup']['all_descendants_proven_stopped'])
            self.assertEqual(c.close(client,task['id'])['state'],'closed')

    def test_question_answer_and_revision_stay_on_original_owner(self):
        with self.workspace('question', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not c.status(client,task['id']).get('questions') and time.monotonic()<deadline: time.sleep(.01)
            question=c.status(client,task['id'])['questions'][0]
            c.dialogue(client,task['id'],'use revised label',expected_turn=1,command_id='revision',question_id=question)
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'completed',status.get('settlement_note'))
            self.assertEqual(status['questions'],[])
            self.assertEqual(status['commands']['revision']['status'],'returned')
            self.assertEqual((root/'result.txt').read_text(),'revised')
            self.assertEqual(status['native_result']['interaction_seq'],1)
            self.assertEqual(c.close(client,task['id'])['state'],'closed')
            requests=[json.loads(line) for line in (root/'requests.jsonl').read_text().splitlines()]
            self.assertEqual(sum(r.get('method')=='session/new' for r in requests),1)
            self.assertEqual(sum(r.get('method')=='session/prompt' for r in requests),2)
            self.assertFalse(any(r.get('method')=='session/cancel' for r in requests))

    def test_cancel_is_forwarded_once_without_business_or_member_cleanup_replay(self):
        with self.workspace('block') as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not (root/'active').exists() and time.monotonic()<deadline: time.sleep(.01)
            self.assertTrue((root/'active').exists())
            c.cancel(client,task['id'])
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'cancelled')
            self.assertTrue(status['native_cancel']['session_unloaded'])
            self.assertFalse(status['native_cleanup']['all_descendants_proven_stopped'])
            requests=[json.loads(line) for line in (root/'requests.jsonl').read_text().splitlines()]
            self.assertEqual(sum(r.get('method')=='session/cancel' for r in requests),1)
            self.assertEqual(sum(r.get('method')=='session/prompt' for r in requests),1)
            self.assertEqual(sum(r.get('method')=='session/close' for r in requests),1)
            self.assertEqual(c.close(client,task['id'])['state'],'closed')
            second=c.start(client,prompt='non-conflicting after verified cancel',cwd=str(root),write=True)
            c.cancel(client,second['id'])

    def test_fatal_and_empty_response_never_become_success(self):
        for fault in ('fatal','empty'):
            with self.subTest(fault=fault),self.workspace(fault) as (root,c,client,task,thread):
                thread.join(20)
                self.assertFalse(thread.is_alive())
                status=c.status(client,task['id'])
                self.assertEqual(status['state'],'unknown')
                self.assertNotIn('native_cleanup',status)
                self.assertEqual(c.close(client,task['id'])['state'],'unknown')

    def test_missing_swarm_command_never_sends_plain_prompt(self):
        with self.workspace('no-command') as (root,c,client,task,thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'unknown')
            self.assertIn('not advertised',status.get('settlement_note',''))
            requests=[json.loads(line) for line in (root/'requests.jsonl').read_text().splitlines()]
            self.assertFalse(any(r.get('method')=='session/prompt' for r in requests))

    def test_active_public_tool_retains_owner_and_writer_until_result(self):
        with self.workspace('async', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not any(e['kind']=='stage' for e in c.events(client,task['id'])) and time.monotonic()<deadline: time.sleep(.01)
            self.assertEqual(c.status(client,task['id'])['state'],'running')
            other=c.connect('hermes')['client_id']
            with self.assertRaises(PermissionError): c.events(other,task['id'])
            with self.assertRaises(ValueError): c.start(client,prompt='writer conflict',cwd=str(root),write=True)
            (root/'finish').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(c.status(client,task['id'])['state'],'completed')
            self.assertEqual((root/'result.txt').read_text(),'initial')

    def test_enriched_old_tool_does_not_erase_complete_public_answer(self):
        with self.workspace('enrich') as (root,c,client,task,thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(c.status(client,task['id'])['state'],'completed')

    def test_late_old_answer_cannot_complete_unanswered_revision(self):
        with self.workspace('late-old', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not c.status(client,task['id']).get('questions') and time.monotonic()<deadline: time.sleep(.01)
            q=c.status(client,task['id'])['questions'][0]
            c.dialogue(client,task['id'],'new requirement',expected_turn=1,command_id='new',question_id=q)
            deadline=time.monotonic()+20
            while c.status(client,task['id'])['commands']['new']['status']!='returned' and time.monotonic()<deadline: time.sleep(.01)
            time.sleep(.3)
            self.assertEqual(c.status(client,task['id'])['state'],'running')
            self.assertNotIn('native_cleanup',c.status(client,task['id']))
            c.cancel(client,task['id']);thread.join(20)

    def test_unterminated_background_final_answer_is_published_before_completion(self):
        with self.workspace('replay-no-newline') as (root,c,client,task,thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(c.status(client,task['id'])['state'],'completed')
            self.assertEqual([e['text'] for e in c.events(client,task['id']) if e['kind']=='answer'],['Native final replay'])

    def test_board_working_progress_keeps_owner_and_accepts_revision_until_final_result(self):
        with self.workspace('board-working', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not any('Run /swarm board' in e['text'] for e in c.events(client,task['id'])) and time.monotonic()<deadline: time.sleep(.01)
            time.sleep(.2)
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'running')
            self.assertNotIn('native_result',status)
            self.assertNotIn('native_cleanup',status)
            self.assertTrue(status['native_input']['accepting'])
            requests=[json.loads(line) for line in (root/'requests.jsonl').read_text().splitlines()]
            self.assertFalse(any(r.get('method')=='session/close' for r in requests))
            c.dialogue(client,task['id'],'return actual revised result',expected_turn=1,command_id='actual')
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(c.status(client,task['id'])['state'],'completed')
            self.assertEqual((root/'result.txt').read_text(),'revised')
            self.assertEqual(c.close(client,task['id'])['state'],'closed')

    def test_stage_only_and_board_only_each_keep_dialogue_open(self):
        for fault in ('status-working','board-only'):
            with self.subTest(fault=fault),self.workspace(fault, in_process_ro=True) as (root,c,client,task,thread):
                deadline=time.monotonic()+20
                while not any(e['kind']=='stage' if fault=='status-working' else e['kind']=='answer' for e in c.events(client,task['id'])):
                    if time.monotonic()>deadline: self.fail('Native progress missing')
                    time.sleep(.01)
                time.sleep(.15)
                status=c.status(client,task['id'])
                self.assertEqual(status['state'],'running')
                self.assertTrue(status['native_input']['accepting'])
                self.assertNotIn('native_cleanup',status)
                c.dialogue(client,task['id'],'return final revised result',expected_turn=1,command_id='finish')
                thread.join(20)
                self.assertEqual(c.status(client,task['id'])['state'],'completed')
                self.assertEqual((root/'result.txt').read_text(),'revised')

    def test_handoff_only_announces_required_action_once_and_keeps_waiting(self):
        with self.workspace('board-only', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            notices=[]
            while time.monotonic()<deadline:
                notices=[e for e in c.events(client,task['id'])
                         if 'waiting for your input' in (e.get('text') or '')]
                if notices: break
                time.sleep(.01)
            self.assertTrue(notices,'handoff must announce the required coordinator action')
            time.sleep(.3)
            notices=[e for e in c.events(client,task['id'])
                     if 'waiting for your input' in (e.get('text') or '')]
            self.assertEqual(len(notices),1,'the announcement must be one-shot, not repeated')
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'running')
            self.assertNotIn('native_result',status)

    def test_classify_swarm_slice_exposes_has_fresh_working_status(self):
        add_tool=dict(sessionUpdate='tool_call',toolCallId='a1',title='swarm',kind='other',status='completed',swarm=dict(action='add',name='worker-1'))
        working_status=dict(sessionUpdate='tool_call',toolCallId='s1',title='swarm',kind='other',status='completed',swarm=dict(action='status'),native_work_pending=True)
        terminal_status=dict(sessionUpdate='tool_call',toolCallId='s2',title='swarm',kind='other',status='completed',swarm=dict(action='status'),native_work_pending=False)
        self.assertIs(_classify_swarm_slice([add_tool,working_status],'Run /swarm board')['has_fresh_working_status'],True)
        self.assertIs(_classify_swarm_slice([add_tool],'Run /swarm board')['has_fresh_working_status'],False)
        self.assertIs(_classify_swarm_slice([add_tool,working_status,terminal_status],'Run /swarm board')['has_fresh_working_status'],False)

    def test_working_status_suppresses_handoff_action_notice(self):
        with self.workspace('board-working', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while c.status(client,task['id']).get('native_observation',{}).get('response_pending_reason')!='native_handoff_only' and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(c.status(client,task['id']).get('native_observation',{}).get('response_pending_reason'),'native_handoff_only')
            time.sleep(.25)
            notices=[e for e in c.events(client,task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(notices,[],'needs_coordinator_action must not fire while worker status is working')
            self.assertEqual(c.status(client,task['id'])['state'],'running')

    def test_swarm_working_status_grace_expires_without_new_slices(self):
        for label, env_patch, before_grace, at_grace, settle_after in (
            ('default_grace', {}, 119.0, 120.0, 125.0),
            ('env_override', {'CALL_CLI_HANDOFF_GRACE': '30'}, 29.0, 30.0, 35.0),
        ):
            clock, timer = _make_fake_clock()
            with self.subTest(case=label), patch.dict(os.environ, env_patch), \
                    patch('agy_native.time', timer), self.workspace('board-working', in_process_ro=True) as (root, c, client, task, thread):
                _wait_until(
                    lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                    f'{label}: handoff_only at T=0 not observed',
                )
                _advance_fake_clock(clock, c, client, task['id'], before_grace)
                self.assertEqual(
                    [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                    [],
                    f'{label}: needs_coordinator_action fired before grace expired at {before_grace}s',
                )
                clock[0] = at_grace
                _wait_until(
                    lambda: any(e.get('needs_coordinator_action') for e in c.events(client, task['id'])),
                    f'{label}: needs_coordinator_action did not fire after grace expired at {at_grace}s',
                )
                _advance_fake_clock(clock, c, client, task['id'], settle_after)
                notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
                self.assertEqual(len(notices), 1)
                self.assertIs(notices[0]['needs_coordinator_action'], True)
                self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def test_normal_final_answer_may_mention_board_instruction(self):
        with self.workspace('final-board-mention') as (root,c,client,task,thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status=c.status(client,task['id'])
            self.assertEqual(status['state'],'completed')
            self.assertIn('Run /swarm board',status['native_result']['result'])
            self.assertEqual(c.close(client,task['id'])['state'],'closed')

    def test_new_status_observation_supersedes_historical_working(self):
        with self.workspace('status-new-id', in_process_ro=True) as (root,c,client,task,thread):
            deadline=time.monotonic()+20
            while not any(e['kind']=='answer' for e in c.events(client,task['id'])) and time.monotonic()<deadline: time.sleep(.01)
            time.sleep(.15)
            self.assertEqual(c.status(client,task['id'])['state'],'running')
            c.dialogue(client,task['id'],'return final revised result',expected_turn=1,command_id='finish')
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(c.status(client,task['id'])['state'],'completed')
            self.assertEqual(c.close(client,task['id'])['state'],'closed')


_CONTINUITY_FAKE_AGY = textwrap.dedent("""\
    #!__PYTHON__
    import json
    import os
    from pathlib import Path
    import select
    import sys
    import time

    root = Path(os.environ['SWARM_CONTINUITY_DIR'])
    mode = os.environ.get('SWARM_CONTINUITY_MODE', 'multiline_wait')
    state_file = root / 'acp_state.json'

    def load_state():
        if state_file.exists():
            return json.loads(state_file.read_text())
        return {'next_seq': 1, 'sessions': {}, 'swarm_sessions': []}

    def save_state(st):
        state_file.write_text(json.dumps(st))

    def send(payload):
        print(json.dumps({'jsonrpc': '2.0', **payload}), flush=True)

    def metadata(sid, active_model='gemini-pro-orchestrator'):
        return {
            'sessionId': sid,
            'models': {
                'currentModelId': active_model,
                'availableModels': [
                    {'modelId': 'gemini-pro-orchestrator'},
                    {'modelId': 'gemini-pro-orchestrator-argon'},
                ],
            },
            'configOptions': [
                {
                    'id': 'model',
                    'currentValue': active_model,
                    'options': [
                        {'value': 'gemini-pro-orchestrator', 'name': 'Orchestrator'},
                        {'value': 'gemini-pro-orchestrator-argon', 'name': 'Orchestrator Argon'},
                    ],
                },
            ],
        }

    def emit_update(sid, update):
        send({'method': 'session/update', 'params': {'sessionId': sid, 'update': update}})

    for raw in sys.stdin:
        msg = json.loads(raw)
        method = msg.get('method')
        with (root / 'requests.jsonl').open('a') as f:
            f.write(json.dumps(msg) + '\\n')

        if method == 'initialize':
            send({
                'id': msg['id'],
                'result': {
                    'protocolVersion': 1,
                    'agentCapabilities': {'loadSession': True, 'sessionCapabilities': {'close': {}, 'resume': {}}},
                },
            })
        elif method == 'session/new':
            st = load_state()
            idx = st['next_seq']
            st['next_seq'] += 1
            sid = f'00000000-0000-4000-8000-{idx:012d}'
            st['sessions'][sid] = {
                'closed': False,
                'history': [],
                'post_prompt_loads': 0,
                'prompted_at': None,
                'model': 'gemini-pro-orchestrator',
                'phase': 0,
            }
            save_state(st)
            send({'id': msg['id'], 'result': metadata(sid)})
            emit_update(sid, {
                'sessionUpdate': 'available_commands_update',
                'availableCommands': [{'name': 'swarm'}, {'name': 'teamwork'}],
            })
        elif method == 'session/set_config_option':
            sid = msg['params']['sessionId']
            st = load_state()
            sess = st['sessions'].get(sid)
            if not sess or sess.get('closed'):
                send({'id': msg['id'], 'error': {'code': -32602, 'message': 'Session not found'}})
            else:
                if msg['params'].get('configId') == 'model':
                    sess['model'] = msg['params']['value']
                    save_state(st)
                send({'id': msg['id'], 'result': metadata(sid, sess.get('model', 'gemini-pro-orchestrator'))})
        elif method == 'session/load':
            sid = msg['params']['sessionId']
            st = load_state()
            sess = st['sessions'].get(sid)
            if not sess or sess.get('closed'):
                send({'id': msg['id'], 'error': {'code': -32602, 'message': 'Session not found'}})
                continue
            if sess.get('prompted_at') is not None:
                sess['post_prompt_loads'] += 1
            for mark in sess.pop('pending_settle', []):
                (root / mark).touch()
            phase = sess.get('phase', 0)
            if sess.get('prompted_at') is not None and sid in st['swarm_sessions']:
                if mode in {'multiline_wait', 'terse_wait_no_board_hint', 'read_board_still_pending', 'partial_kill_still_pending', 'status_unknown_rawoutput'} and phase == 0 and (root / 'release_wakeup').exists():
                    left = (root / 'left.txt').read_text() if (root / 'left.txt').exists() else ''
                    right = (root / 'right.txt').read_text() if (root / 'right.txt').exists() else ''
                    (root / 'result.txt').write_text(f'{left}|{right}')
                    sess['history'].extend([
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'wakeup-read-board',
                            'name': 'read_board',
                            'kind': 'other',
                            'status': 'completed',
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': f'Swarm complete: {left}|{right}\\n'},
                        },
                    ])
                    sess['phase'] = 1
                elif mode == 'wakeup_working_status_with_board_hint':
                    if phase == 0 and (root / 'release_wakeup_1').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-status-working',
                                'name': 'swarm',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'action': 'status'},
                                'rawOutput': {'workers': [
                                    {'name': 'left', 'status': 'completed'},
                                    {'name': 'right', 'status': 'working'},
                                ]},
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {
                                    'type': 'text',
                                    'text': (
                                        'Left finished; right is still working.\\n'
                                        'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                    ),
                                },
                            },
                        ])
                        sess['phase'] = 1
                    elif phase == 1 and (root / 'release_wakeup_2').exists():
                        left = (root / 'left.txt').read_text() if (root / 'left.txt').exists() else ''
                        right = (root / 'right.txt').read_text() if (root / 'right.txt').exists() else ''
                        (root / 'result.txt').write_text(f'{left}|{right}')
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': f'Swarm complete: {left}|{right}\\n'},
                            },
                        ])
                        sess['phase'] = 2
                elif mode == 'dialogue_redispatch' and phase == 1 and (root / 'release_wakeup').exists():
                    left = (root / 'left.txt').read_text() if (root / 'left.txt').exists() else ''
                    right = (root / 'right.txt').read_text() if (root / 'right.txt').exists() else ''
                    (root / 'result.txt').write_text(f'{left}|{right}')
                    sess['history'].extend([
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'wakeup-read-board-2',
                            'name': 'read_board',
                            'kind': 'other',
                            'status': 'completed',
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': f'Swarm complete: {left}|{right}\\n'},
                        },
                    ])
                    sess['phase'] = 2
                elif mode == 'multihop_done':
                    if phase == 0 and (root / 'release_wakeup_1').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-read',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-add-verifier',
                                'name': 'swarm',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'action': 'add', 'name': 'verifier'},
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {
                                    'type': 'text',
                                    'text': (
                                        'Left finished; spawned verifier and waiting for board confirmation.\\n'
                                        'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                    ),
                                },
                            },
                        ])
                        sess['phase'] = 1
                    elif phase == 1 and (root / 'release_wakeup_2').exists():
                        left = (root / 'left.txt').read_text() if (root / 'left.txt').exists() else ''
                        right = (root / 'right.txt').read_text() if (root / 'right.txt').exists() else ''
                        (root / 'result.txt').write_text(f'{left}|{right}')
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-read',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-kill-verifier',
                                'name': 'swarm',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'action': 'kill', 'name': 'verifier'},
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-done-post',
                                'name': 'post_message',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'text': f'[done] verified {left}|{right}'},
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-coord-post',
                                'name': 'post_message',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'text': f'@coordinator [done] verified {left}|{right}'},
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {
                                    'type': 'text',
                                    'text': (
                                        f'Final verified: {left}|{right}.\\n'
                                        'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                    ),
                                },
                            },
                        ])
                        sess['phase'] = 2
                elif mode == 'stale_status_pending':
                    if phase == 0 and (root / 'release_wakeup_1').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-status',
                                'name': 'swarm',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'action': 'status'},
                                'rawOutput': {'workers': [{'name': 'left', 'status': 'working'}]},
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': 'CALLCLI_STAGE still working\\n'},
                            },
                        ])
                        sess['phase'] = 1
                    elif phase == 1 and (root / 'release_wakeup_2').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-read',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': 'Final result without extra status poll\\n'},
                            },
                        ])
                        sess['phase'] = 2
                elif mode == 'bg_fatal' and phase == 0 and (root / 'release_wakeup').exists():
                    sess['history'].append({
                        'sessionUpdate': 'agent_message_chunk',
                        'content': {'type': 'text', 'text': '\\u26a0 Agent execution terminated due to error.\\n'},
                    })
                    sess['phase'] = 1
                elif mode == 'handoff_working_toggle':
                    if phase == 0 and (root / 'release_wakeup_1').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop1-status-working',
                                'name': 'swarm',
                                'kind': 'other',
                                'status': 'completed',
                                'rawInput': {'action': 'status'},
                                'rawOutput': {'workers': [{'name': 'left', 'status': 'working'}]},
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {
                                    'type': 'text',
                                    'text': (
                                        'Left is still working.\\n'
                                        'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                    ),
                                },
                            },
                        ])
                        sess['phase'] = 1
                    elif phase == 1 and (root / 'release_wakeup_2').exists():
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'hop2-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {
                                    'type': 'text',
                                    'text': 'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n',
                                },
                            },
                        ])
                        sess['phase'] = 2
                elif mode == 'periodic_working_polls':
                    next_idx = sess.get('poll_idx', 0) + 1
                    if (root / f'trigger_poll_{next_idx}').exists():
                        sess['history'].append({
                            'sessionUpdate': 'tool_call',
                            'toolCallId': f'poll-status-{next_idx}',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'status'},
                            'rawOutput': {'workers': [{'name': 'worker-1', 'status': 'working'}]},
                        })
                        sess['poll_idx'] = next_idx
                        sess.setdefault('pending_settle', []).append(f'settled_poll_{next_idx}')
                    if (root / 'trigger_final_answer').exists() and not sess.get('final_sent'):
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'final-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': 'Swarm complete: worker-1 finished.\\n'},
                            },
                        ])
                        sess['final_sent'] = True
                elif mode == 'terminal_status_progress':
                    term_status = os.environ.get('SWARM_TEST_TERMINAL_STATUS', 'completed')
                    if (root / 'trigger_terminal').exists() and not sess.get('terminal_sent'):
                        sess['history'].append({
                            'sessionUpdate': 'tool_call',
                            'toolCallId': f'poll-status-terminal-{term_status}',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'status'},
                            'rawOutput': {'workers': [{'name': 'worker-1', 'status': term_status}]},
                        })
                        sess['terminal_sent'] = True
                        sess.setdefault('pending_settle', []).append('settled_terminal')
                    if (root / 'trigger_final_answer').exists() and not sess.get('final_sent'):
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'final-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': f'Swarm complete: worker-1 {term_status}.\\n'},
                            },
                        ])
                        sess['final_sent'] = True
                elif mode == 'interim_public_text':
                    if (root / 'trigger_interim').exists() and not sess.get('interim_sent'):
                        sess['history'].extend([
                            {
                                'sessionUpdate': 'tool_call',
                                'toolCallId': 'interim-read-board',
                                'name': 'read_board',
                                'kind': 'other',
                                'status': 'completed',
                            },
                            {
                                'sessionUpdate': 'agent_message_chunk',
                                'content': {'type': 'text', 'text': 'Worker-1 is still working on deliverable.\\n'},
                            },
                        ])
                        sess['interim_sent'] = True
                        sess.setdefault('pending_settle', []).append('settled_interim')
            save_state(st)
            for item in sess['history']:
                emit_update(sid, item)
            send({'id': msg['id'], 'result': metadata(sid, sess.get('model', 'gemini-pro-orchestrator'))})
        elif method == 'session/prompt':
            sid = msg['params']['sessionId']
            body = msg['params']['prompt'][0]['text']
            st = load_state()
            sess = st['sessions'][sid]
            sess['prompted_at'] = time.time()
            if not body.startswith('CALLCLI_DIALOGUE '):
                (root / 'prompt').write_text(body)
                st['swarm_sessions'].append(sid)
                (root / 'left.txt').write_text('ALPHA')
                (root / 'right.txt').write_text('BETA')
                if mode == 'failed_add':
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_failed',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'failed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': 'Unable to spawn worker left: quota exceeded.\\n'},
                        },
                    ]
                elif mode == 'fg_invalid_output':
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': 'CALLCLI_STAGE launched\\n\\u26a0 Model produced invalid output.\\n'},
                        },
                    ]
                elif mode == 'read_board_still_pending':
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_right',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'right'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_read_board_pending',
                            'name': 'read_board',
                            'kind': 'other',
                            'status': 'completed',
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Checked board; workers left and right still running.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ]
                elif mode == 'partial_kill_still_pending':
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_right',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'right'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_kill_old',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'kill', 'name': 'old_worker'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Stopped old_worker; left and right still running.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ]
                elif mode == 'status_unknown_rawoutput':
                    status_ev = {
                        'sessionUpdate': 'tool_call',
                        'toolCallId': 'call_status_unknown',
                        'name': 'swarm',
                        'kind': 'other',
                        'status': 'completed',
                        'rawInput': {'action': 'status'},
                    }
                    raw_spec = os.environ.get('SWARM_TEST_STATUS_OUTPUT', '__OMIT__')
                    if raw_spec != '__OMIT__':
                        status_ev['rawOutput'] = json.loads(raw_spec)
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        status_ev,
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Checked status; waiting on worker.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ]
                elif mode == 'handoff_working_toggle':
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                    ]
                    if os.environ.get('SWARM_TEST_WITH_WORKING_STATUS') == '1':
                        events.append({
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_status_working',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'status'},
                            'rawOutput': {'workers': [{'name': 'left', 'status': 'working'}]},
                        })
                    events.append({
                        'sessionUpdate': 'agent_message_chunk',
                        'content': {
                            'type': 'text',
                            'text': (
                                'Launched left; waiting on board.\\n'
                                'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                            ),
                        },
                    })
                elif mode in {'periodic_working_polls', 'terminal_status_progress'}:
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_worker_1',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'worker-1'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_status_worker_0',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'status'},
                            'rawOutput': {'workers': [{'name': 'worker-1', 'status': 'working'}]},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Launched worker-1; waiting on board.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ]
                elif mode in {'interim_public_text', 'dialogue_inflight_outcome'}:
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_worker_1',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'worker-1'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Launched worker-1; waiting on board.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ]
                else:
                    fg_text = (
                        '已启动 left 处理任务。\\n'
                        if mode == 'terse_wait_no_board_hint'
                        else (
                            'Launched native swarm workers left and right; waiting on board completion.\\n'
                            'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                        )
                    )
                    events = [
                        {
                            'sessionUpdate': 'user_message_chunk',
                            'content': {'type': 'text', 'text': body},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_left',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'left'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'call_add_right',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'right'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': fg_text},
                        },
                    ]
            else:
                events = [
                    {
                        'sessionUpdate': 'user_message_chunk',
                        'content': {'type': 'text', 'text': body},
                    },
                ]
                if mode == 'dialogue_redispatch':
                    (root / 'left.txt').write_text('GAMMA')
                    sess['phase'] = 1
                    events.extend([
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'dlg-post-left',
                            'name': 'post_message',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'text': '@left update output to GAMMA'},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {
                                'type': 'text',
                                'text': (
                                    'Updated left via board mention; waiting for updated deliverable.\\n'
                                    'Run /swarm board (default shortcut ctrl+b) to open the live board.\\n'
                                ),
                            },
                        },
                    ])
                elif mode == 'dialogue_direct_resolve':
                    (root / 'result.txt').write_text('ALPHA|BETA')
                    events.extend([
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'dlg-read-board',
                            'name': 'read_board',
                            'kind': 'other',
                            'status': 'completed',
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': 'Dialogue resolved: ALPHA|BETA\\n'},
                        },
                    ])
                elif mode == 'dialogue_positive_terminal_status':
                    (root / 'result.txt').write_text('ALPHA|BETA')
                    events.extend([
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'dlg-add-helper',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'add', 'name': 'helper'},
                        },
                        {
                            'sessionUpdate': 'tool_call',
                            'toolCallId': 'dlg-status-terminal',
                            'name': 'swarm',
                            'kind': 'other',
                            'status': 'completed',
                            'rawInput': {'action': 'status'},
                            'rawOutput': {'workers': [{'name': 'helper', 'status': 'completed'}]},
                        },
                        {
                            'sessionUpdate': 'agent_message_chunk',
                            'content': {'type': 'text', 'text': 'Dialogue terminal resolved: ALPHA|BETA\\n'},
                        },
                    ])
                elif mode == 'dialogue_inflight_outcome':
                    (root / 'dialogue_started').touch()
                    while not (root / 'release_dialogue').exists() and not (root / 'cancelled').exists():
                        if select.select([sys.stdin], [], [], 0.01)[0]:
                            pending = sys.stdin.readline()
                            if not pending:
                                break
                            pmsg = json.loads(pending)
                            with (root / 'requests.jsonl').open('a') as f:
                                f.write(json.dumps(pmsg) + '\\n')
                            if pmsg.get('method') == 'session/cancel':
                                (root / 'cancelled').touch()
                                break
                    outcome = os.environ.get('SWARM_TEST_DIALOGUE_OUTCOME', 'rpc_error')
                    if outcome == 'rpc_error':
                        send({'id': msg['id'], 'error': {'code': -32000, 'message': 'dialogue rejected by fixture'}})
                    elif outcome == 'non_end_turn':
                        send({'id': msg['id'], 'result': {'stopReason': 'refusal'}})
                    continue
            for ev in events:
                sess['history'].append(ev)
                if ev.get('sessionUpdate') != 'user_message_chunk':
                    emit_update(sid, ev)
            save_state(st)
            send({'id': msg['id'], 'result': {'stopReason': 'end_turn'}})
        elif method == 'session/cancel':
            (root / 'cancelled').touch()
        elif method == 'session/close':
            sid = msg['params']['sessionId']
            st = load_state()
            if sid in st['sessions']:
                st['sessions'][sid]['closed'] = True
                save_state(st)
            send({'id': msg['id'], 'result': {}})
""")


class SwarmContinuityTests(unittest.TestCase):
    @contextlib.contextmanager
    def continuity_workspace(self, mode='multiline_wait', in_process_ro=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            agy_bin = root / 'agy'
            agy_bin.write_text(_CONTINUITY_FAKE_AGY.replace('__PYTHON__', sys.executable))
            agy_bin.chmod(0o700)
            with patch.dict(
                os.environ,
                PATH=str(root) + os.pathsep + os.environ['PATH'],
                SWARM_CONTINUITY_DIR=directory,
                SWARM_CONTINUITY_MODE=mode,
            ), patch('updates.DEFAULT_LOCK_ROOT', root / 'locks'), \
               patch('updates.ensure_current', return_value={'decision': 'fixture'}), \
               _in_process_ro_patch(in_process_ro), \
               contextlib.redirect_stdout(io.StringIO()):
                c = Collaboration(root / 'tasks.db', launch=lambda task: None)
                client = c.connect('hermes')['client_id']
                task = c.start(
                    client,
                    agent='agy',
                    model='oas',
                    cwd=directory,
                    prompt='Coordinate workers to create left.txt=ALPHA, right.txt=BETA, then combine into result.txt',
                    write=True,
                )
                thread = threading.Thread(
                    target=run_task,
                    args=(c.store.path, task['id']),
                    kwargs=dict(turn=1, launch_id=task['launch_id'], epoch=1),
                )
                thread.start()
                try:
                    yield root, c, client, task, thread
                finally:
                    if thread.is_alive():
                        c.cancel(client, task['id'])
                        thread.join(20)
                    self.assertFalse(thread.is_alive())

    def _until(self, predicate, msg='Expected state did not arrive'):
        # 20s not 5s: these waits only need the runner thread to reach a checkpoint, and a
        # loaded machine (load avg ~5) misses 5s deadlines on assertions that were never wrong.
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.01)
        self.fail(msg)

    def _requests(self, root):
        req_path = root / 'requests.jsonl'
        if not req_path.exists():
            return []
        return [json.loads(line) for line in req_path.read_text().splitlines() if line.strip()]

    def test_multiline_waiting_with_board_hint_keeps_owner_until_background_result(self):
        with self.continuity_workspace('multiline_wait', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
                'Turn 1 did not stay running in native_handoff_only',
            )
            time.sleep(0.15)
            waiting = c.status(client, task['id'])
            self.assertEqual(waiting['state'], 'running')
            self.assertTrue(thread.is_alive())
            self.assertTrue(waiting['native_input']['accepting'])
            self.assertFalse((root / 'result.txt').exists(), 'Turn 1 settled before background swarm wrote result.txt')
            self.assertFalse(any(r.get('method') == 'session/close' for r in self._requests(root)))
            prompt = (root / 'prompt').read_text()
            self.assertIn('Native swarm launch or board status notices', prompt)
            self.assertNotIn('CALLCLI_RESULT', prompt)
            self.assertNotIn('report to @coordinator', prompt)

            (root / 'release_wakeup').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status = c.status(client, task['id'])
            self.assertEqual(status['state'], 'completed', status.get('settlement_note'))
            self.assertTrue(status['native_cleanup']['session_unloaded'])
            self.assertEqual(status['native_session_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual((root / 'result.txt').read_text(), 'ALPHA|BETA')
            self.assertIn('Swarm complete: ALPHA|BETA', status['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_terse_non_english_launch_without_board_hint_keeps_owner(self):
        with self.continuity_workspace('terse_wait_no_board_hint', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            time.sleep(0.15)
            self.assertEqual(c.status(client, task['id'])['state'], 'running')
            self.assertFalse((root / 'result.txt').exists())
            (root / 'release_wakeup').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status = c.status(client, task['id'])
            self.assertEqual(status['state'], 'completed', status.get('settlement_note'))
            self.assertEqual(status['native_session_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual((root / 'result.txt').read_text(), 'ALPHA|BETA')
            self.assertIn('Swarm complete: ALPHA|BETA', status['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_same_owner_dialogue_redispatch_post_message_keeps_owner_until_wakeup(self):
        with self.continuity_workspace('dialogue_redispatch', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            c.dialogue(client, task['id'], 'change left to GAMMA', expected_turn=1, command_id='rev-gamma')
            self._until(lambda: c.status(client, task['id'])['commands']['rev-gamma']['status'] == 'returned')
            time.sleep(0.2)
            mid = c.status(client, task['id'])
            self.assertEqual(mid['state'], 'running', mid.get('settlement_note'))
            self.assertEqual(mid['native_session_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual(mid['native_observation']['response_pending_reason'], 'native_handoff_only')
            self.assertFalse(any(r.get('method') == 'session/close' for r in self._requests(root)))

            (root / 'release_wakeup').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            final = c.status(client, task['id'])
            self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
            self.assertEqual(final['native_session_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual(final['native_result']['interaction_seq'], 1)
            self.assertEqual((root / 'result.txt').read_text(), 'GAMMA|BETA')
            self.assertIn('Swarm complete: GAMMA|BETA', final['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/prompt' for r in requests), 2)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_same_owner_dialogue_direct_resolve_settles_on_same_session(self):
        for mode, expected_text in (
            ('dialogue_direct_resolve', 'Dialogue resolved: ALPHA|BETA'),
            ('dialogue_positive_terminal_status', 'Dialogue terminal resolved: ALPHA|BETA'),
        ):
            with self.subTest(mode=mode), self.continuity_workspace(mode, in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
                )
                c.dialogue(client, task['id'], 'collect now', expected_turn=1, command_id='resolve-now')
                thread.join(20)
                self.assertFalse(thread.is_alive())
                final = c.status(client, task['id'])
                self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
                self.assertEqual(final['native_session_id'], '00000000-0000-4000-8000-000000000001')
                self.assertEqual(final['native_result']['interaction_seq'], 1)
                self.assertIn(expected_text, final['native_result']['result'])
                self.assertEqual((root / 'result.txt').read_text(), 'ALPHA|BETA')
                requests = self._requests(root)
                self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
                self.assertEqual(sum(r.get('method') == 'session/prompt' for r in requests), 2)
                self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
                self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_read_board_partial_kill_and_unknown_status_do_not_resolve_pending_handoff(self):
        cases = [
            ('read_board_still_pending', None),
            ('partial_kill_still_pending', None),
            ('status_unknown_rawoutput', '__OMIT__'),
            ('status_unknown_rawoutput', json.dumps('left: working')),
            ('status_unknown_rawoutput', json.dumps({})),
            ('status_unknown_rawoutput', json.dumps({'workers': []})),
            ('status_unknown_rawoutput', json.dumps({'workers': [{'name': 'left'}]})),
            ('status_unknown_rawoutput', json.dumps({'workers': [{'name': 'left', 'status': 'unknown'}]})),
            ('status_unknown_rawoutput', json.dumps({'workers': [{'name': 'left', 'status': 'waiting'}]})),
        ]
        for mode, raw_spec in cases:
            env_ctx = patch.dict(os.environ, SWARM_TEST_STATUS_OUTPUT=raw_spec) if raw_spec is not None else contextlib.nullcontext()
            with self.subTest(mode=mode, raw_spec=raw_spec), env_ctx, self.continuity_workspace(mode, in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
                    f'{mode} ({raw_spec}) settled prematurely instead of staying running',
                )
                time.sleep(0.15)
                waiting = c.status(client, task['id'])
                self.assertEqual(waiting['state'], 'running')
                self.assertTrue(thread.is_alive())
                self.assertFalse((root / 'result.txt').exists(), f'{mode} ({raw_spec}) wrote result prematurely')
                self.assertFalse(any(r.get('method') == 'session/close' for r in self._requests(root)))

                (root / 'release_wakeup').touch()
                thread.join(20)
                self.assertFalse(thread.is_alive())
                final = c.status(client, task['id'])
                self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
                self.assertEqual(final['native_session_id'], '00000000-0000-4000-8000-000000000001')
                self.assertEqual((root / 'result.txt').read_text(), 'ALPHA|BETA')
                self.assertIn('Swarm complete: ALPHA|BETA', final['native_result']['result'])
                requests = self._requests(root)
                self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
                self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
                self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_wakeup_working_status_with_board_hint_waits_then_stale_working_completes(self):
        with self.continuity_workspace('wakeup_working_status_with_board_hint', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            (root / 'release_wakeup_1').touch()
            self._until(
                lambda: any('right is still working' in e['text'] for e in c.events(client, task['id']) if e['kind'] == 'answer'),
            )
            time.sleep(0.2)
            mid = c.status(client, task['id'])
            self.assertEqual(mid['state'], 'running', mid.get('settlement_note'))
            self.assertTrue(thread.is_alive())
            self.assertFalse((root / 'result.txt').exists())
            self.assertFalse(any(r.get('method') == 'session/close' for r in self._requests(root)))

            (root / 'release_wakeup_2').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            final = c.status(client, task['id'])
            self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
            self.assertEqual(final['native_session_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual((root / 'result.txt').read_text(), 'ALPHA|BETA')
            self.assertIn('Swarm complete: ALPHA|BETA', final['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_multihop_wakeup_done_post_and_final_board_mention_settle_cleanly(self):
        with self.continuity_workspace('multihop_done', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            (root / 'release_wakeup_1').touch()
            self._until(
                lambda: any('Left finished; spawned verifier' in e['text'] for e in c.events(client, task['id']) if e['kind'] == 'answer'),
            )
            time.sleep(0.2)
            mid = c.status(client, task['id'])
            self.assertEqual(mid['state'], 'running', mid.get('settlement_note'))
            self.assertTrue(thread.is_alive())
            self.assertFalse(any(r.get('method') == 'session/close' for r in self._requests(root)))

            (root / 'release_wakeup_2').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            final = c.status(client, task['id'])
            self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
            self.assertTrue(final['native_cleanup']['session_unloaded'])
            self.assertIn('Final verified: ALPHA|BETA.', final['native_result']['result'])
            self.assertIn('Run /swarm board', final['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/new' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_stale_native_work_pending_does_not_hang_completion(self):
        with self.continuity_workspace('stale_status_pending', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            (root / 'release_wakeup_1').touch()
            self._until(
                lambda: any(e['kind'] == 'stage' and 'still working' in e['text'] for e in c.events(client, task['id'])),
            )
            time.sleep(0.15)
            self.assertEqual(c.status(client, task['id'])['state'], 'running')
            (root / 'release_wakeup_2').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            final = c.status(client, task['id'])
            self.assertEqual(final['state'], 'completed', final.get('settlement_note'))
            self.assertIn('Final result without extra status poll', final['native_result']['result'])
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

    def test_cancel_and_error_after_swarm_dispatch_never_hang_or_replay(self):
        with self.continuity_workspace('cancel_while_waiting', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
            )
            c.cancel(client, task['id'])
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status = c.status(client, task['id'])
            self.assertEqual(status['state'], 'cancelled')
            self.assertTrue(status['native_cancel']['session_unloaded'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/cancel' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/prompt' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

        with self.continuity_workspace('failed_add') as (root, c, client, task, thread):
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status = c.status(client, task['id'])
            self.assertEqual(status['state'], 'completed', status.get('settlement_note'))
            self.assertIn('Unable to spawn worker left: quota exceeded.', status['native_result']['result'])
            requests = self._requests(root)
            self.assertEqual(sum(r.get('method') == 'session/prompt' for r in requests), 1)
            self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

        for mode in ('fg_invalid_output', 'bg_fatal'):
            with self.subTest(mode=mode), self.continuity_workspace(mode, in_process_ro=(mode == 'bg_fatal')) as (root, c, client, task, thread):
                if mode == 'bg_fatal':
                    self._until(
                        lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'native_handoff_only',
                    )
                    (root / 'release_wakeup').touch()
                thread.join(20)
                self.assertFalse(thread.is_alive())
                status = c.status(client, task['id'])
                self.assertEqual(status['state'], 'unknown', status.get('settlement_note'))
                self.assertNotIn('native_result', status)
                requests = self._requests(root)
                self.assertEqual(sum(r.get('method') == 'session/prompt' for r in requests), 1)
                if mode == 'fg_invalid_output':
                    self.assertEqual(sum(r.get('method') == 'session/close' for r in requests), 1)
                    self.assertEqual(c.close(client, task['id'])['state'], 'closed')
                else:
                    self.assertNotIn('native_cleanup', status)
                    self.assertEqual(c.close(client, task['id'])['state'], 'unknown')

    def test_handoff_action_notice_suppressed_while_workers_fresh_and_fires_once_when_quiet(self):
        clock, timer = _make_fake_clock()
        with self.subTest(with_working_status=True), patch.dict(
            os.environ, SWARM_TEST_WITH_WORKING_STATUS='1'
        ), patch('agy_native.time', timer), self.continuity_workspace('handoff_working_toggle', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
            )
            _advance_fake_clock(clock, c, client, task['id'], 79.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'needs_coordinator_action must not fire at T<=79 while worker status is working',
            )

            clock[0] = 80.0
            (root / 'release_wakeup_1').touch()
            self._until(
                lambda: any('Left is still working.' in e['text'] for e in c.events(client, task['id']) if e['kind'] == 'answer'),
            )
            clock[0] = 80.5
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('last_success_at') == 1080.5,
            )
            _advance_fake_clock(clock, c, client, task['id'], 150.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'needs_coordinator_action must remain suppressed past 120s after wakeup refreshed working status at T=80',
            )

            clock[0] = 160.0
            (root / 'release_wakeup_2').touch()
            self._until(
                lambda: c.status(client, task['id']).get('native_observation', {}).get('response_pending_reason') == 'board_navigation_only',
            )
            _advance_fake_clock(clock, c, client, task['id'], 199.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'needs_coordinator_action must remain suppressed until 120s after last working refresh (T=200)',
            )

            clock[0] = 200.6
            self._until(
                lambda: any(e.get('needs_coordinator_action') for e in c.events(client, task['id'])),
                'quiet handoff did not emit needs_coordinator_action after grace expired',
            )
            _advance_fake_clock(clock, c, client, task['id'], 205.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertIs(notices[0]['needs_coordinator_action'], True)
            self.assertEqual(notices[0]['pending_reason'], 'board_navigation_only')
            self.assertEqual(c.status(client, task['id'])['state'], 'running')

        clock, timer = _make_fake_clock()
        with self.subTest(with_working_status=False), patch.dict(
            os.environ, SWARM_TEST_WITH_WORKING_STATUS='0'
        ), patch('agy_native.time', timer), self.continuity_workspace('handoff_working_toggle', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
            )
            _advance_fake_clock(clock, c, client, task['id'], 119.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'needs_coordinator_action must stay suppressed within grace when add-only handoff is active',
            )
            clock[0] = 120.0
            self._until(
                lambda: any(e.get('needs_coordinator_action') for e in c.events(client, task['id'])),
                'handoff without working status did not emit needs_coordinator_action after grace',
            )
            _advance_fake_clock(clock, c, client, task['id'], 125.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertIs(notices[0]['needs_coordinator_action'], True)
            self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def test_swarm_add_only_without_status_respects_grace_then_fires_once(self):
        clock, timer = _make_fake_clock()
        with patch.dict(os.environ, SWARM_TEST_WITH_WORKING_STATUS='0'), \
                patch('agy_native.time', timer), \
                self.continuity_workspace('handoff_working_toggle', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                'add-only handoff_only at T=0 not observed',
            )
            _advance_fake_clock(clock, c, client, task['id'], 119.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'needs_coordinator_action must stay suppressed within grace for add-only swarm handoff',
            )
            clock[0] = 120.0
            self._until(
                lambda: any(e.get('needs_coordinator_action') for e in c.events(client, task['id'])),
                'add-only swarm handoff did not emit needs_coordinator_action after grace expired',
            )
            _advance_fake_clock(clock, c, client, task['id'], 125.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertIs(notices[0]['needs_coordinator_action'], True)
            self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def test_dialogue_rearms_handoff_notice_for_second_wave_silence(self):
        clock, timer = _make_fake_clock()
        with patch('agy_native.time', timer), \
                self.continuity_workspace('dialogue_redispatch', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                'wave 1 handoff_only at T=0 not observed',
            )
            _advance_fake_clock(clock, c, client, task['id'], 119.0)
            self.assertEqual(
                [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                [],
                'wave 1 must not fire before grace expires',
            )
            clock[0] = 120.0
            self._until(
                lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 1,
                'wave 1 did not emit first needs_coordinator_action after grace',
            )
            _advance_fake_clock(clock, c, client, task['id'], 125.0)
            wave1_notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(wave1_notices), 1)
            self.assertEqual(wave1_notices[0]['interaction_seq'], 0)

            clock[0] = 130.0
            c.dialogue(client, task['id'], 'change left to GAMMA', expected_turn=1, command_id='rev-gamma')
            self._until(
                lambda: c.status(client, task['id'])['commands']['rev-gamma']['status'] == 'returned',
                'wave 2 dialogue did not return',
            )
            clock[0] = 130.1
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1130.1),
                'wave 2 did not settle back into native_handoff_only',
            )
            _advance_fake_clock(clock, c, client, task['id'], 249.0)
            self.assertEqual(
                len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]),
                1,
                'wave 2 fired before second-wave grace expired',
            )
            clock[0] = 250.2
            self._until(
                lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 2,
                'wave 2 did not rearm and emit second needs_coordinator_action after grace',
            )
            _advance_fake_clock(clock, c, client, task['id'], 255.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 2)
            self.assertEqual([n['interaction_seq'] for n in notices], [0, 1])
            self.assertTrue(all(n['needs_coordinator_action'] is True for n in notices))
            self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def _inject_working_polls(self, clock, root, c, client, task_id, times):
        for idx, t in enumerate(times, 1):
            _advance_fake_clock(clock, c, client, task_id, t - 1.0)
            self.assertEqual(
                [e for e in c.events(client, task_id) if e.get('needs_coordinator_action')],
                [],
                f'needs_coordinator_action fired prematurely before poll {idx} at t={t}',
            )
            clock[0] = t
            (root / f'trigger_poll_{idx}').touch()
            self._until(
                lambda idx=idx: (root / f'settled_poll_{idx}').exists(),
                f'poll {idx} did not settle at t={t}',
            )
            self.assertEqual(
                [e for e in c.events(client, task_id) if e.get('needs_coordinator_action')],
                [],
                f'needs_coordinator_action fired prematurely after poll {idx} at t={t}',
            )

    def test_periodic_same_payload_working_polls_hit_handoff_ceiling_once(self):
        cases = (
            ('default_ceiling', {}, (80.0, 160.0, 240.0, 320.0, 400.0, 480.0, 560.0), 599.0, 600.0, 640.0, 761.0),
            ('env_ceiling_200', {'CALL_CLI_HANDOFF_CEILING': '200'}, (80.0, 160.0), 199.0, 200.0, None, 330.0),
        )
        for label, env_patch, poll_times, before_ceiling, at_ceiling, extra_poll_at, end_at in cases:
            clock, timer = _make_fake_clock()
            with self.subTest(case=label), patch.dict(os.environ, env_patch), \
                    patch('agy_native.time', timer), \
                    self.continuity_workspace('periodic_working_polls', in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                    f'{label}: handoff_only at T=0 not observed',
                )
                self._inject_working_polls(clock, root, c, client, task['id'], poll_times)
                _advance_fake_clock(clock, c, client, task['id'], before_ceiling)
                self.assertEqual(
                    [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                    [],
                    f'{label}: needs_coordinator_action fired before ceiling at t={clock[0]}',
                )
                clock[0] = at_ceiling
                self._until(
                    lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 1,
                    f'{label}: ceiling notice did not fire at {at_ceiling}s',
                )
                notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
                self.assertEqual(len(notices), 1)
                self.assertIs(notices[0]['needs_coordinator_action'], True)
                self.assertEqual(notices[0]['pending_reason'], 'native_handoff_only')
                lower = notices[0]['text'].lower()
                self.assertIn('still running', lower)
                self.assertIn('no final public answer', lower)
                self.assertNotIn('waiting for your input', lower)
                if extra_poll_at is not None:
                    poll_idx = len(poll_times) + 1
                    _advance_fake_clock(clock, c, client, task['id'], extra_poll_at - 1.0)
                    clock[0] = extra_poll_at
                    (root / f'trigger_poll_{poll_idx}').touch()
                    self._until(
                        lambda idx=poll_idx: (root / f'settled_poll_{idx}').exists(),
                        f'{label}: extra poll {poll_idx} did not settle',
                    )
                    clock[0] = extra_poll_at + 0.5
                    self._until(
                        lambda exp=1000.0 + extra_poll_at + 0.5: (
                            c.status(client, task['id']).get('native_observation', {}).get('last_success_at') == exp
                        ),
                        f'{label}: pass after extra poll did not complete',
                    )
                _advance_fake_clock(clock, c, client, task['id'], end_at)
                notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
                self.assertEqual(len(notices), 1)
                self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def test_semantic_progress_refreshes_grace_and_avoids_false_positive(self):
        clock, timer = _make_fake_clock()
        with self.subTest(case='final_answer_after_working_polls'), \
                patch('agy_native.time', timer), \
                self.continuity_workspace('periodic_working_polls', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
            )
            self._inject_working_polls(clock, root, c, client, task['id'], (80.0, 160.0, 240.0))
            _advance_fake_clock(clock, c, client, task['id'], 299.0)
            self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
            clock[0] = 300.0
            (root / 'trigger_final_answer').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            status = c.status(client, task['id'])
            self.assertEqual(status['state'], 'completed', status.get('settlement_note'))
            self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
            self.assertEqual(c.close(client, task['id'])['state'], 'closed')

        for term_status in ('completed', 'failed'):
            clock, timer = _make_fake_clock()
            with self.subTest(case=f'worker_terminal_{term_status}_grace'), \
                    patch.dict(os.environ, {'SWARM_TEST_TERMINAL_STATUS': term_status}), \
                    patch('agy_native.time', timer), \
                    self.continuity_workspace('terminal_status_progress', in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                )
                _advance_fake_clock(clock, c, client, task['id'], 99.0)
                self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
                clock[0] = 100.0
                (root / 'trigger_terminal').touch()
                self._until(lambda: (root / 'settled_terminal').exists())
                for check_t in (150.0, 219.0):
                    _advance_fake_clock(clock, c, client, task['id'], check_t)
                    self.assertEqual(
                        [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                        [],
                        f'worker_terminal_{term_status}: fired prematurely at {check_t}s',
                    )
                clock[0] = 220.0
                self._until(
                    lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 1,
                    f'worker_terminal_{term_status}: grace notice did not fire at 220.0s',
                )
                _advance_fake_clock(clock, c, client, task['id'], 225.0)
                notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
                self.assertEqual(len(notices), 1)
                self.assertIs(notices[0]['needs_coordinator_action'], True)
                self.assertEqual(notices[0]['pending_reason'], 'native_handoff_only')
                self.assertIn('waiting for your input', notices[0]['text'].lower())
                self.assertEqual(c.status(client, task['id'])['state'], 'running')

            clock, timer = _make_fake_clock()
            with self.subTest(case=f'worker_terminal_{term_status}_final_at_180'), \
                    patch.dict(os.environ, {'SWARM_TEST_TERMINAL_STATUS': term_status}), \
                    patch('agy_native.time', timer), \
                    self.continuity_workspace('terminal_status_progress', in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
                )
                _advance_fake_clock(clock, c, client, task['id'], 99.0)
                clock[0] = 100.0
                (root / 'trigger_terminal').touch()
                self._until(lambda: (root / 'settled_terminal').exists())
                for check_t in (150.0, 179.0):
                    _advance_fake_clock(clock, c, client, task['id'], check_t)
                    self.assertEqual(
                        [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                        [],
                        f'worker_terminal_{term_status}_final_at_180: fired prematurely at {check_t}s',
                    )
                clock[0] = 180.0
                (root / 'trigger_final_answer').touch()
                thread.join(20)
                self.assertFalse(thread.is_alive())
                status = c.status(client, task['id'])
                self.assertEqual(status['state'], 'completed', status.get('settlement_note'))
                self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
                self.assertEqual(c.close(client, task['id'])['state'], 'closed')

        clock, timer = _make_fake_clock()
        with self.subTest(case='interim_public_text_refreshes_grace'), \
                patch('agy_native.time', timer), \
                self.continuity_workspace('interim_public_text', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
            )
            _advance_fake_clock(clock, c, client, task['id'], 99.0)
            self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
            clock[0] = 100.0
            (root / 'trigger_interim').touch()
            self._until(lambda: (root / 'settled_interim').exists())
            for check_t in (150.0, 219.0):
                _advance_fake_clock(clock, c, client, task['id'], check_t)
                self.assertEqual(
                    [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')],
                    [],
                    f'interim_public_text_refreshes_grace: fired prematurely at {check_t}s',
                )
            clock[0] = 220.0
            self._until(
                lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 1,
                'interim_public_text_refreshes_grace: grace notice did not fire at 220.0s',
            )
            _advance_fake_clock(clock, c, client, task['id'], 225.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertIs(notices[0]['needs_coordinator_action'], True)
            self.assertEqual(notices[0]['pending_reason'], 'native_handoff_only')
            self.assertIn('waiting for your input', notices[0]['text'].lower())
            self.assertEqual(c.status(client, task['id'])['state'], 'running')

    def test_completed_and_closed_clear_response_pending_reason(self):
        with self.continuity_workspace('multiline_wait', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: (c.status(client, task['id']).get('native_observation') or {}).get('response_pending_reason') == 'native_handoff_only',
            )
            (root / 'release_wakeup').touch()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            completed = c.status(client, task['id'])
            self.assertEqual(completed['state'], 'completed', completed.get('settlement_note'))
            self.assertIn('native_result', completed)
            obs = completed.get('native_observation') or {}
            self.assertIsNone(obs.get('response_pending_reason'))
            self.assertIs(obs.get('input_available'), False)
            rec_completed = c.recovery_status(client, task['id'])
            self.assertIsNone(rec_completed['diagnostic']['native_diagnostic']['response_pending_reason'])

            closed = c.close(client, task['id'])
            self.assertEqual(closed['state'], 'closed')
            self.assertIsNone((closed.get('native_observation') or {}).get('response_pending_reason'))
            rec_closed = c.recovery_status(client, task['id'])
            self.assertIsNone(rec_closed['diagnostic']['native_diagnostic']['response_pending_reason'])

    def test_dialogue_inflight_and_rpc_failure_clear_response_pending_reason(self):
        for outcome in ('rpc_error', 'non_end_turn'):
            with self.subTest(outcome=outcome), patch.dict(
                os.environ, {'SWARM_TEST_DIALOGUE_OUTCOME': outcome}
            ), self.continuity_workspace('dialogue_inflight_outcome', in_process_ro=True) as (root, c, client, task, thread):
                self._until(
                    lambda: (c.status(client, task['id']).get('native_observation') or {}).get('response_pending_reason') == 'native_handoff_only',
                )
                with self.assertRaises(ValueError):
                    c.dialogue(client, task['id'], 'wrong turn', expected_turn=99, command_id='bad-turn')
                pre = c.status(client, task['id'])
                self.assertEqual(pre.get('interaction_seq'), 0)
                self.assertEqual((pre.get('native_observation') or {}).get('response_pending_reason'), 'native_handoff_only')

                c.dialogue(client, task['id'], 'check outcome', expected_turn=1, command_id='dlg-1')
                self._until(
                    lambda: (root / 'dialogue_started').exists()
                    and c.status(client, task['id']).get('commands', {}).get('dlg-1', {}).get('status') == 'send_started',
                )
                inflight = c.status(client, task['id'])
                self.assertEqual(inflight['state'], 'running')
                self.assertEqual(inflight['interaction_seq'], 1)
                self.assertIsNone((inflight.get('native_observation') or {}).get('response_pending_reason'))
                rec_inflight = c.recovery_status(client, task['id'])
                self.assertIsNone(rec_inflight['diagnostic']['native_diagnostic']['response_pending_reason'])

                (root / 'release_dialogue').touch()
                thread.join(20)
                self.assertFalse(thread.is_alive())
                final = c.status(client, task['id'])
                self.assertEqual(final['state'], 'unknown', final.get('settlement_note'))
                obs = final.get('native_observation') or {}
                self.assertIsNone(obs.get('response_pending_reason'))
                self.assertIs(obs.get('input_available'), False)
                rec_final = c.recovery_status(client, task['id'])
                self.assertIsNone(rec_final['diagnostic']['native_diagnostic']['response_pending_reason'])

    def test_cancelled_and_closed_clear_response_pending_reason(self):
        with self.continuity_workspace('cancel_while_waiting', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: (c.status(client, task['id']).get('native_observation') or {}).get('response_pending_reason') == 'native_handoff_only',
            )
            c.cancel(client, task['id'])
            thread.join(20)
            self.assertFalse(thread.is_alive())
            cancelled = c.status(client, task['id'])
            self.assertEqual(cancelled['state'], 'cancelled')
            obs = cancelled.get('native_observation') or {}
            self.assertIsNone(obs.get('response_pending_reason'))
            self.assertIs(obs.get('input_available'), False)
            rec_cancelled = c.recovery_status(client, task['id'])
            self.assertIsNone(rec_cancelled['diagnostic']['native_diagnostic']['response_pending_reason'])

            closed = c.close(client, task['id'])
            self.assertEqual(closed['state'], 'closed')
            self.assertIsNone((closed.get('native_observation') or {}).get('response_pending_reason'))
            rec_closed = c.recovery_status(client, task['id'])
            self.assertIsNone(rec_closed['diagnostic']['native_diagnostic']['response_pending_reason'])

    def test_store_claim_cancel_end_and_close_atomically_clear_response_pending_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'tasks.db')
            origin = Origin('hermes', 's1', 'k1')

            def make_active_task(prompt):
                t = store.create(origin, 'local', 'agy', directory, prompt, False)
                t = store.claim_launch(t['id'], 1, 1)
                t = store.update(
                    t['id'],
                    state='running',
                    agy_swarm='native',
                    runner_pid=os.getpid(),
                    native_session_id='sess-' + t['id'],
                )
                store.native_input_open(t['id'], 1, t['launch_id'], 1)
                return t

            t_claim = make_active_task('claim test')
            store.update(
                t_claim['id'],
                native_observation={'turn': 1, 'input_available': True, 'response_pending_reason': 'native_handoff_only'},
            )
            store.dialogue(t_claim['id'], origin, 'follow up', expected_turn=1, command_id='dlg-claim')
            claimed = store.native_dialogue_claim(t_claim['id'], 1, t_claim['launch_id'], 1)
            self.assertIsNotNone(claimed)
            after_claim = store.get(t_claim['id'])
            self.assertNotIn('response_pending_reason', after_claim['native_observation'])
            self.assertEqual(after_claim['native_observation']['turn'], 1)
            self.assertIs(after_claim['native_observation']['input_available'], True)

            t_cancel = make_active_task('cancel test')
            cleanup_token = store.native_cleanup_owner(t_cancel['id'], 1, t_cancel['launch_id'], 1)
            store.request_cancel(t_cancel['id'], origin)
            store.update(
                t_cancel['id'],
                native_observation={'turn': 1, 'input_available': True, 'response_pending_reason': 'native_handoff_only'},
            )
            sealed = store.native_cancel_seal(t_cancel['id'], 1, t_cancel['launch_id'], 1)
            self.assertNotIn('response_pending_reason', sealed['native_observation'])
            self.assertEqual(sealed['native_observation']['turn'], 1)
            self.assertIs(sealed['native_observation']['input_available'], True)
            after_seal = store.get(t_cancel['id'])
            self.assertNotIn('response_pending_reason', after_seal['native_observation'])
            self.assertEqual(after_seal['native_observation']['turn'], 1)
            self.assertIs(after_seal['native_observation']['input_available'], True)

            store.update(
                t_cancel['id'],
                native_observation={'turn': 1, 'input_available': True, 'response_pending_reason': 'board_navigation_only'},
            )
            store.native_cleanup_commit(
                t_cancel['id'], 1, t_cancel['launch_id'], 1, cleanup_token,
                dict(
                    kind='verified-cancellation',
                    task=t_cancel['id'],
                    turn=1,
                    launch_id=t_cancel['launch_id'],
                    epoch=1,
                    session_id=t_cancel['native_session_id'],
                    cancel_id=sealed['native_cancel_id'],
                    session_unloaded=True,
                    workers='delegated_observed',
                    all_descendants_proven_stopped=False,
                ),
            )
            after_commit = store.get(t_cancel['id'])
            self.assertEqual(after_commit['state'], 'cancelled')
            self.assertNotIn('response_pending_reason', after_commit['native_observation'])
            self.assertEqual(after_commit['native_observation']['turn'], 1)
            self.assertIs(after_commit['native_observation']['input_available'], False)

            t_end = make_active_task('input end test')
            store.update(
                t_end['id'],
                native_observation={'turn': 1, 'input_available': True, 'response_pending_reason': 'board_navigation_only'},
            )
            store.native_input_end(t_end['id'], 1, t_end['launch_id'], 1)
            after_end = store.get(t_end['id'])
            self.assertNotIn('response_pending_reason', after_end['native_observation'])
            self.assertEqual(after_end['native_observation']['turn'], 1)
            self.assertIs(after_end['native_observation']['input_available'], False)

            for success, expected_state in ((True, 'closed'), (False, 'unknown')):
                t_close = store.create(origin, 'local', 'agy', directory, f'close {success}', False)
                store.update(
                    t_close['id'],
                    state='completed',
                    native_observation={'turn': 1, 'input_available': False, 'response_pending_reason': 'native_handoff_only'},
                )
                store.begin_close(t_close['id'], origin)
                self.assertTrue(store.finish_close(t_close['id'], 1, success))
                after_close = store.get(t_close['id'])
                self.assertEqual(after_close['state'], expected_state)
                self.assertNotIn('response_pending_reason', after_close['native_observation'])
                self.assertEqual(after_close['native_observation']['turn'], 1)
                self.assertIs(after_close['native_observation']['input_available'], False)

    def test_ceiling_notice_after_worker_completed_does_not_claim_still_running(self):
        clock, timer = _make_fake_clock()
        with patch.dict(os.environ, {'CALL_CLI_HANDOFF_CEILING': '200', 'SWARM_TEST_TERMINAL_STATUS': 'completed'}), \
                patch('agy_native.time', timer), \
                self.continuity_workspace('terminal_status_progress', in_process_ro=True) as (root, c, client, task, thread):
            self._until(
                lambda: _obs_matches(c, client, task['id'], reason='native_handoff_only', last_success_at=1000.0),
            )
            _advance_fake_clock(clock, c, client, task['id'], 99.0)
            self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])
            clock[0] = 100.0
            (root / 'trigger_terminal').touch()
            self._until(lambda: (root / 'settled_terminal').exists())
            _advance_fake_clock(clock, c, client, task['id'], 199.0)
            self.assertEqual([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')], [])

            clock[0] = 200.0
            self._until(
                lambda: len([e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]) == 1,
                'ceiling notice did not fire at 200.0s',
            )
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertIs(notices[0]['needs_coordinator_action'], True)
            self.assertEqual(notices[0]['pending_reason'], 'native_handoff_only')
            lower = notices[0]['text'].lower()
            self.assertIn('no final public answer', lower)
            self.assertNotIn('still running', lower)
            self.assertIn('200s since handoff', lower)

            _advance_fake_clock(clock, c, client, task['id'], 225.0)
            notices = [e for e in c.events(client, task['id']) if e.get('needs_coordinator_action')]
            self.assertEqual(len(notices), 1)
            self.assertEqual(c.status(client, task['id'])['state'], 'running')
