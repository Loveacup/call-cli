"""Hermes tool response contracts; no live host, runner, or production database."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from test_plugin import Ctx, load_plugin


class CompactProjectionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.mod = load_plugin()
        self.env = {'HERMES_SESSION_ID': 's1', 'HERMES_SESSION_KEY': 'key'}
        self.coord = self.mod.Coordinator(Ctx(), self.root, self.env.get)
        self.store = self.mod.Store(self.root / 'call-cli/tasks.sqlite3')

    def start(self, group='ops'):
        return self.coord.handle(dict(action='start', agent='agy', cwd=str(self.root),
                                      prompt='fixture', group=group))['task']['id']

    def status(self, tid, **kwargs):
        return self.coord.handle(dict(action='status', task_id=tid, **kwargs))

    def test_list_hides_only_closed_by_default_and_can_include_them(self):
        current, completed, closed, other = (self.start(), self.start(), self.start(), self.start('other'))
        self.store.update(completed, state='completed')
        self.store.update(closed, state='closed')
        self.store.update(other, state='closed')
        for options, expected in (({}, {current, completed}),
                                  ({'include_closed': False}, {current, completed}),
                                  ({'include_closed': True}, {current, completed, closed})):
            with self.subTest(options=options):
                result = self.coord.handle(dict(action='list', group='ops', **options))
                self.assertEqual({task['id'] for task in result['tasks']}, expected)
                self.assertEqual([task['id'] for task in result['tasks']],
                                 [card['task_id'] for card in result['recovery']])

    def test_compact_result_preview_length_ledger_and_events(self):
        tid = self.start()
        text = '甲' * 400 + '🧪 private suffix'
        self.store.update(tid, native_result=dict(result=text, turn=1, interaction_seq=2))
        self.store.event(tid, 'answer', 'answer', text)
        self.store.update(tid, state='cancelled')
        for action, args in (('status', {'task_id': tid}),
                             ('list', {}), ('close', {'task_id': tid, 'expected_turn': 1})):
            with self.subTest(action=action):
                response = self.coord.handle(dict(action=action, **args))
                task = response['tasks'][0] if action == 'list' else response['task']
                self.assertEqual(task['native_result']['result'], '甲' * 400)
                self.assertIs(task['native_result']['truncated'], True)
                self.assertEqual(task['native_result_len'], 416)
                self.assertEqual(task['native_result']['interaction_seq'], 2)
                if action == 'close':
                    self.assertEqual(task['state'], 'closed')
                    self.assertEqual(response['receipt']['state'], 'released')
                    self.assertEqual(task['coordination_ledger'], {})
        self.assertEqual(self.status(tid, detail='full')['task']['native_result']['result'], text)
        events = self.coord.handle(dict(action='events', task_id=tid))['events']
        self.assertTrue(any(event['kind'] == 'answer' and event['text'] == text for event in events))

    def test_short_results_and_nonempty_ledger_remain_actionable(self):
        tid = self.start()
        self.store.update(tid, state='running', runner_pid=os.getpid())
        raw = self.store.get(tid)
        self.store.native_input_open(tid, 1, raw['launch_id'], 1)
        self.coord.handle(dict(action='dialogue', task_id=tid, expected_turn=1, command_id='revision',
                               prompt='please revise'))
        self.store.update(tid, native_result={'result': 'short'})
        task = self.status(tid, detail='compact')['task']
        self.assertEqual(task['native_result']['result'], 'short')
        self.assertIs(task['native_result']['truncated'], False)
        self.assertEqual(task['native_result_len'], 5)
        self.assertIn('revision', task['coordination_ledger'])
        self.assertEqual(task['coordination_ledger'], self.store.get(tid)['coordination_ledger'])

    def test_full_status_and_historical_list_match_legacy_response_bytes(self):
        tid = self.start()
        self.store.update(tid, state='closed', native_result={'result': '界' * 600},
                          native_capabilities={'example': 'kept in full'})
        raw = self.store.get(tid)
        task = self.mod.project_public_task(raw, surface='hermes-native')
        recovery = self.mod.recovery_card(task, self.store.path, host='hermes-native')
        for actual, legacy in (
            (self.status(tid, detail='full'), dict(task=task, recovery=recovery)),
            (self.coord.handle(dict(action='list', detail='full', include_closed=True)),
             dict(tasks=[task], recovery=[recovery])),
        ):
            self.assertEqual(json.dumps(actual, ensure_ascii=False), json.dumps(legacy, ensure_ascii=False))
        self.assertEqual(self.coord.handle(dict(action='list', detail='full'))['tasks'], [])
        for bad in (dict(action='status', task_id=tid, detail=[]),
                    dict(action='list', include_closed='true'),
                    dict(action='status', task_id=tid, include_closed=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.coord.handle(bad)

    def test_compact_recovery_uses_unprojected_runner_identity(self):
        tid = self.start()
        pid = os.getpid()
        # This live process is not the recorded runner: only its stored identity proves reuse.
        self.store.update(tid, state='running', runner_pid=pid,
                          runner_identity=dict(pid=pid, started_at='previous-runner', command_sha256='0' * 64))
        for response in (self.status(tid), self.coord.handle(dict(action='list'))):
            task, card = ((response['task'], response['recovery']) if 'task' in response
                          else (response['tasks'][0], response['recovery'][0]))
            self.assertTrue(card['capabilities']['settle_lost_runner'])
            self.assertIn('settle_lost_runner(', card['next_action'])
            self.assertEqual(card['task_id'], tid)
            self.assertNotIn('runner_identity', task)

    def test_status_compact_includes_process_shape_while_full_list_close_unchanged(self):
        tid = self.start()
        started_at = time.strftime('%a %b %d %H:%M:%S %Y', time.gmtime(time.time() - 120))
        self.store.update(tid, state='running', runner_identity={'started_at': started_at})
        self.store.event(tid, '1:1', 'stage', 'analyzing', turn=1)
        self.store.event(tid, '1:2', 'tool', 'call_1 read_file read completed', turn=1)

        expected_keys = {
            'elapsed_s', 'idle_s', 'event_counts', 'top_tools', 'window_s',
            'window_tools', 'window_edits', 'window_stages', 'files_written',
            'last_stage', 'churn_warn',
        }
        for response in (self.status(tid), self.status(tid, detail='compact')):
            task = response['task']
            self.assertIn('process_shape', task)
            shape = task['process_shape']
            self.assertEqual(set(shape.keys()), expected_keys)
            self.assertNotIn('state', shape)
            self.assertGreaterEqual(shape['elapsed_s'], 115)
            self.assertNotIn('runner_identity', task)
            self.assertLessEqual(len(json.dumps(shape, ensure_ascii=False).encode('utf-8')), 450)

        full_status = self.status(tid, detail='full')
        self.assertNotIn('process_shape', full_status['task'])
        raw = self.store.get(tid)
        raw_public = self.mod.project_public_task(raw, surface='hermes-native')
        expected_full = dict(
            task=raw_public,
            recovery=self.mod.recovery_card(raw_public, self.store.path, host='hermes-native'),
        )
        self.assertEqual(
            json.dumps(full_status, ensure_ascii=False),
            json.dumps(expected_full, ensure_ascii=False),
        )

        compact_list = self.coord.handle(dict(action='list'))
        for task in compact_list['tasks']:
            self.assertNotIn('process_shape', task)

        full_list = self.coord.handle(dict(action='list', detail='full', include_closed=True))
        for task in full_list['tasks']:
            self.assertNotIn('process_shape', task)

        self.store.update(
            tid,
            state='completed',
            native_result={'result': 'done', 'turn': 1},
            native_cleanup={
                'session_unloaded': True,
                'turn': 1,
                'workers': ['w1'],
                'evidence': 'native-add-kill-completed-and-session-unload',
            },
        )
        closed = self.coord.handle(dict(action='close', task_id=tid, expected_turn=1))
        self.assertEqual(closed['task']['state'], 'closed')
        self.assertNotIn('process_shape', closed['task'])
