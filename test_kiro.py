import unittest

import backends
from acpx_backend import AcpxBackend


class KiroBackendTests(unittest.TestCase):
    def test_kiro_is_registered_as_an_acpx_agent(self):
        self.assertIsInstance(backends.backend_for('kiro'), AcpxBackend)

    def test_kiro_binds_its_own_acpx_subcommand(self):
        task = {'agent': 'kiro', 'execution_policy': 'native-skip'}
        self.assertEqual(backends.backend_for('kiro').agent_args(task), ['kiro'])

    def test_kiro_launches_the_installed_binary_not_the_stale_helper(self):
        task = {'agent': 'kiro', 'execution_policy': 'native-skip'}
        self.assertEqual(backends.backend_for('kiro').agent_argv(task), ['kiro-cli', 'acp'])

    def test_kiro_binds_model_but_rejects_effort(self):
        # acpx only reaches kiro's --effort through `set`, which spawns the stale
        # kiro-cli-chat helper; model rides on session creation instead.
        backend = backends.backend_for('kiro')
        fields = backend.prepare_start('claude-opus-5.5', None, None)
        self.assertEqual(fields['model'], 'claude-opus-5.5')
        self.assertEqual(fields['execution_policy'], 'native-skip')
        for agent in ('kiro', 'omp', 'codex', 'pi'):
            with self.assertRaises(ValueError):
                backends.prepare_start(agent, effort='high')


if __name__ == '__main__':
    unittest.main()
