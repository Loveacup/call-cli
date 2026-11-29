"""Offline contract-parity gate.

These assertions freeze the relationships between the four places that declare
what a client may ask for: the Hermes plugin JSON schema, the OMP bridge
allowlist, the OMP extension action/field sets, and the Markdown links shipped
with the repository.

The sets are not forced to be equal. Hosts genuinely differ: the standalone
bridge exposes `wait` with its `timeout`, and the OMP extension does not yet
implement `reconcile`. Recording those differences as exact constants is the
point of this test - adding an action, dropping one, or widening a payload
fails here until someone states the change deliberately.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent

# Exact, intentional capability gaps between surfaces.
BRIDGE_ONLY_ACTIONS = frozenset({"wait"})
PLUGIN_ONLY_ACTIONS = frozenset({"reconcile"})
EXTENSION_MISSING_ACTIONS = frozenset({"reconcile"})
BRIDGE_ONLY_FIELDS = frozenset({"timeout"})


def _read(relative):
    path = ROOT / relative
    if not path.is_file():
        raise AssertionError(f"contract source missing: {relative}")
    return path.read_text(encoding="utf-8")


def plugin_actions():
    text = _read("__init__.py")
    match = re.search(r"'action'\s*:\s*\{[^}]*?'enum'\s*:\s*\[([^\]]*)\]", text, re.S)
    if match is None:
        raise AssertionError("could not locate the plugin action enum in __init__.py")
    return frozenset(re.findall(r"'([A-Za-z_]+)'", match.group(1)))


def bridge_actions_and_fields():
    text = _read("omp_bridge.py")
    match = re.search(r"allowed\s*=\s*\{\s*'start'\s*:.*?\n\s{8}\}", text, re.S)
    if match is None:
        raise AssertionError("could not locate the OMP bridge allowlist in omp_bridge.py")
    block = match.group(0)
    actions = frozenset(re.findall(r"'([A-Za-z_]+)'\s*:\s*\{", block))
    fields = set()
    for group in re.findall(r"'[A-Za-z_]+'\s*:\s*\{([^}]*)\}", block):
        fields.update(re.findall(r"'([A-Za-z_]+)'", group))
    if not actions:
        raise AssertionError("bridge allowlist parsed empty")
    return actions, frozenset(fields)


def extension_actions_and_fields():
    text = _read("omp-extension.mjs")
    actions = re.search(r"const actions = new Set\(\[([^\]]*)\]", text)
    fields = re.search(r"const fields = new Set\(\[([^\]]*)\]", text)
    if actions is None or fields is None:
        raise AssertionError("could not locate the OMP extension action/field sets")
    return (
        frozenset(re.findall(r"'([A-Za-z_]+)'", actions.group(1))),
        frozenset(re.findall(r"'([A-Za-z_]+)'", fields.group(1))),
    )


def markdown_relative_links():
    missing = []
    total = 0
    for path in sorted(ROOT.rglob("*.md")):
        if any(part in {".git", "node_modules"} for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(r"\]\(([^)\s]+)\)", text):
            target = match.group(1)
            if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
                continue
            relative = target.split("#")[0]
            if not relative:
                continue
            total += 1
            if not (path.parent / relative).resolve().exists():
                missing.append(f"{path.relative_to(ROOT)} -> {target}")
    return total, missing


class ContractParityTests(unittest.TestCase):
    def test_plugin_and_bridge_actions_differ_only_where_documented(self):
        plugin = plugin_actions()
        bridge, _ = bridge_actions_and_fields()
        self.assertTrue(plugin, "plugin action enum parsed empty")
        self.assertEqual(bridge - plugin, set(BRIDGE_ONLY_ACTIONS))
        self.assertEqual(plugin - bridge, set(PLUGIN_ONLY_ACTIONS))

    def test_extension_never_claims_actions_the_plugin_lacks(self):
        plugin = plugin_actions()
        extension, _ = extension_actions_and_fields()
        self.assertTrue(extension, "extension action set parsed empty")
        self.assertEqual(extension - plugin, set())
        self.assertEqual(plugin - extension, set(EXTENSION_MISSING_ACTIONS))

    def test_bridge_only_sends_fields_the_extension_knows(self):
        _, bridge_fields = bridge_actions_and_fields()
        _, extension_fields = extension_actions_and_fields()
        self.assertTrue(extension_fields, "extension field set parsed empty")
        self.assertEqual(bridge_fields - extension_fields, set(BRIDGE_ONLY_FIELDS))

    def test_security_guidance_does_not_restate_stale_approval_defaults(self):
        text = _read("SECURITY.md")
        self.assertNotIn("approve-all`, with explicit", text)
        self.assertNotIn("default to persisted `agy_approval", text)
        self.assertIn("docs/configuration.md", text)

    def test_documented_relative_links_resolve(self):
        total, missing = markdown_relative_links()
        self.assertGreater(total, 0, "no relative Markdown links found")
        self.assertEqual(missing, [], "broken relative links: " + "; ".join(missing))


if __name__ == "__main__":
    unittest.main()


class ReadOnlyActionSourceTests(unittest.TestCase):
    """Read-only actions are declared once in bridge.py and imported by every host."""

    def test_the_set_is_declared_once_and_reused(self):
        from bridge import READ_ONLY_ACTIONS
        self.assertEqual(READ_ONLY_ACTIONS, frozenset({'list', 'status', 'events', 'recovery_status'}))
        literal = "{'list', 'status', 'events', 'recovery_status'}"
        for name in ('collab.py', 'omp_bridge.py', 'native_continuity.py', 'bridge.py'):
            expected = 1 if name == 'bridge.py' else 0
            self.assertEqual(_read(name).count(literal), expected, f'{name} redeclares the read-only action set')


class SharedStateSetTests(unittest.TestCase):
    """The active-task state set is declared once and reused by every entry point."""

    def test_active_states_are_declared_once(self):
        from task_states import ACTIVE_STATES
        self.assertEqual(ACTIVE_STATES, frozenset({'queued', 'running', 'cancelling'}))
        # The vocabulary module spells the set with its own constants, so no module
        # should carry the raw literal any more.
        literal = "{'queued', 'running', 'cancelling'}"
        for name in ('collab.py', 'omp_bridge.py', 'native_continuity.py', 'bridge.py', 'task_states.py'):
            self.assertEqual(_read(name).count(literal), 0, f'{name} redeclares the active state set')


class ProtocolValueSetTests(unittest.TestCase):
    """ACP protocol value sets are declared once in events.py and imported."""

    def test_protocol_value_sets_have_one_declaration(self):
        from events import SESSION_UPDATE_KINDS, TOOL_STATUSES
        self.assertEqual(SESSION_UPDATE_KINDS, frozenset({'user_message_chunk', 'agent_message_chunk', 'tool_call'}))
        self.assertEqual(TOOL_STATUSES, frozenset({'pending', 'in_progress', 'completed', 'failed'}))
        from events import SUBSTANTIVE_EVENT_KINDS, TOOL_KINDS
        self.assertEqual(SUBSTANTIVE_EVENT_KINDS, frozenset({'stage', 'question', 'skill', 'answer'}))
        self.assertEqual(len(TOOL_KINDS), 10)
        for name in ('recovery.py', 'agy_native.py', 'agy_dynamic.py', 'bridge.py', 'collab.py', 'omp_bridge.py'):
            text = _read(name)
            self.assertNotIn("'switch_mode', 'other'", text, f'{name} redeclares TOOL_KINDS')
            self.assertNotIn('_ALLOWED_TOOL_KINDS', text, f'{name} keeps a private tool-kind alias')
            self.assertNotIn("'stage', 'question', 'skill', 'answer'", text, f'{name} redeclares SUBSTANTIVE_EVENT_KINDS')
            self.assertNotIn("'in_progress', 'completed', 'failed'", text, f'{name} redeclares TOOL_STATUSES')
            self.assertNotIn('_KNOWN_TOOL_STATUSES', text, f'{name} keeps a private tool-status alias')
            self.assertNotIn('_ALLOWED_TOOL_STATUSES', text, f'{name} keeps a private tool-status alias')


class PermissionStateSetTests(unittest.TestCase):
    """Unreached permission command states are declared once in bridge.py."""

    def test_unreached_permission_states_have_one_declaration(self):
        from bridge import UNDELIVERED_PERMISSION_STATES
        self.assertEqual(UNDELIVERED_PERMISSION_STATES, frozenset({'pending', 'decided', 'send_started'}))
        literal = re.compile(r"\{'pending',\s*'decided',\s*'send_started'\}")
        for name in ('release.py', 'collab.py', 'omp_bridge.py', 'native_continuity.py', 'bridge.py'):
            expected = 1 if name == 'bridge.py' else 0
            self.assertEqual(len(literal.findall(_read(name))), expected,
                             f'{name} redeclares the unreached permission states')


class SettledStateSetTests(unittest.TestCase):
    """Settled (continuable, non-unknown) states are declared once in bridge.py."""

    def test_settled_states_have_one_declaration(self):
        from task_states import SETTLED_STATES
        self.assertEqual(SETTLED_STATES, frozenset({'completed', 'waiting_reply', 'cancelled'}))
        pattern = re.compile(r"\{'cancelled',\s*'completed',\s*'waiting_reply'\}"
                             r"|\{'completed',\s*'waiting_reply',\s*'cancelled'\}")
        for name in ('collab.py', 'omp_bridge.py', 'native_continuity.py', 'runner.py',
                     '__init__.py', 'bridge.py', 'task_states.py'):
            self.assertEqual(len(pattern.findall(_read(name))), 0,
                             f'{name} redeclares the settled state set')


class AgyModeSetTests(unittest.TestCase):
    """AGY execution modes are declared once in backends.py."""

    def test_agy_modes_have_one_declaration(self):
        from backends import AGY_MODES
        self.assertEqual(AGY_MODES, frozenset({'single', 'swarm', 'teamwork', 'dynamic'}))
        literal = "{'single', 'swarm', 'teamwork', 'dynamic'}"
        for name in ('recovery.py', 'collab.py', 'omp_bridge.py', 'agy.py', 'agy_dynamic.py', 'backends.py'):
            expected = 1 if name == 'backends.py' else 0
            self.assertEqual(_read(name).count(literal), expected, f'{name} redeclares AGY_MODES')
            self.assertNotIn('_ALLOWED_AGY_MODES', _read(name), f'{name} keeps a private AGY mode alias')


class FinalizingOperationSetTests(unittest.TestCase):
    """Recovery operations that finalize a task are declared once in recovery.py."""

    def test_finalizing_operations_have_one_declaration(self):
        from recovery import FINALIZING_OPERATIONS
        self.assertEqual(FINALIZING_OPERATIONS, frozenset({'close', 'reconcile', 'release_only'}))
        pattern = re.compile(r"\{'close',\s*'reconcile',\s*'release_only'\}")
        for name in ('__init__.py', 'release.py', 'collab.py', 'omp_bridge.py', 'recovery.py'):
            expected = 1 if name == 'recovery.py' else 0
            self.assertEqual(len(pattern.findall(_read(name))), expected,
                             f'{name} redeclares the finalizing operations')


class AnswerLinePredicateTests(unittest.TestCase):
    """The usable-answer-line predicate is defined once, in agy.py."""

    def test_predicate_is_defined_once(self):
        from agy import is_usable_answer_line
        self.assertTrue(is_usable_answer_line('plain answer'))
        self.assertFalse(is_usable_answer_line('   '))
        self.assertFalse(is_usable_answer_line('\u26a0 Agent execution terminated due to error.'))
        self.assertFalse(is_usable_answer_line('\u26a0 Model produced invalid output.'))
        for name in ('agy_lines.py', 'agy.py', 'agy_native.py', 'agy_dynamic.py', 'acpx_backend.py'):
            text = _read(name)
            expected = 1 if name == 'agy_lines.py' else 0
            self.assertEqual(text.count('def is_usable_answer_line('), expected, f'{name} re-declares it')
            self.assertEqual(text.count('def _is_usable_answer_line('), 0, f'{name} keeps a private clone')


class BackendRoutingOwnershipTests(unittest.TestCase):
    """Dispatch belongs to the routing table, not to an individual backend.

    A backend that reaches back into `backends` closes an import cycle and splits
    the "which backend serves this task" decision across two places. The runner
    therefore passes the task's backend override explicitly, and AGY rejects OAR
    work instead of forwarding it.
    """

    def test_agy_does_not_reach_into_the_routing_table(self):
        text = _read('agy.py')
        self.assertNotIn('backends import', text)

    def test_runner_forwards_the_task_backend_to_the_routing_table(self):
        text = _read('runner.py')
        call = "backend_for(task['agent'], task.get('backend'))"
        self.assertEqual(text.count(call), 2, 'runner must route both run and control with the task backend')

    def test_agy_rejects_oar_work_it_did_not_launch(self):
        from agy import AgyBackend

        backend = AgyBackend()
        task = {'agent': 'agy', 'backend': 'oar'}
        with self.assertRaises(ValueError):
            backend.control(task, 'status')
        with self.assertRaises(ValueError):
            backend.run(None, task, lambda *a, **k: None)


class AgyReplaySeamTests(unittest.TestCase):
    """Replay/observation helpers live in one leaf module.

    `agy_dynamic` needs the same update-stream helpers as `agy_native`, and
    `agy_native` needs to fall back into `run_dynamic`. That pair was a cycle until
    the helpers moved to `agy_replay`: the fallback stays a one-way call, and the
    dynamic mode must never import the native module again.
    """

    REPLAY_SYMBOLS = (
        'ProtocolError', 'snapshot', 'snapshot_tolerant', 'additions', 'first_replay',
        'pending_question', '_DEGRADABLE_HISTORY_REASONS', '_TOOL_STATUS_RANK', '_agent_chunks',
        '_check_degraded_drained_tools', '_collect_reconcile_tools',
        '_extract_post_dialogue_entries', '_has_attributed_load_fatal',
        '_has_completed_fatal_line', '_iter_retry_streams', '_iter_salvage_slices',
        '_prior_turn_tool_ids', '_reconcile_drained', '_retry_pipe_tool_ids',
        '_safe_tool_status', '_salvage_wire_signals', '_slice_after_prompt_boundary',
        '_updates_have_fatal',
    )

    def test_dynamic_mode_does_not_import_the_native_module(self):
        self.assertNotIn('agy_native', _read('agy_dynamic.py'))

    def test_replay_helpers_are_declared_only_in_the_replay_leaf(self):
        replay, native, dynamic = _read('agy_replay.py'), _read('agy_native.py'), _read('agy_dynamic.py')
        for name in self.REPLAY_SYMBOLS:
            pattern = re.compile(r'^(?:def|class) %s\(|^%s\s*=' % (name, name), re.MULTILINE)
            self.assertEqual(len(pattern.findall(replay)), 1, f'{name} must be declared once in agy_replay.py')
            self.assertEqual(len(pattern.findall(native)), 0, f'{name} still declared in agy_native.py')
            self.assertEqual(len(pattern.findall(dynamic)), 0, f'{name} declared in agy_dynamic.py')


class MetadataVersionSourceTests(unittest.TestCase):
    """One module decides which gateway metadata versions call-cli accepts.

    The version the gateway runs has moved past the value the assertions were
    written against, and both readers had their own copy of the check plus their
    own schema assumptions — which is how `release_only` and cross-session
    continuation silently stopped working while the suite stayed green.
    """

    def test_no_product_module_hardcodes_a_metadata_version(self):
        for name in ('native_continuity.py', 'release.py'):
            text = _read(name)
            self.assertNotIn('[(32,)]', text, f'{name} must not assert a literal metadata version')
            self.assertIn('open_readonly', text, f'{name} must read metadata through hermes_metadata')

    def test_the_leaf_covers_every_version_in_use(self):
        import hermes_metadata

        self.assertIn(32, hermes_metadata.KNOWN_METADATA_VERSIONS)
        self.assertIn(33, hermes_metadata.KNOWN_METADATA_VERSIONS)

    def test_only_the_leaf_opens_state_db(self):
        allowed = {'hermes_metadata.py'}
        for path in ROOT.glob('*.py'):
            if path.name.startswith('test_') or path.name in allowed:
                continue
            text = path.read_text()
            if 'state.db' in text:
                self.assertIn('open_readonly', text, f'{path.name} reads state.db outside the leaf')
