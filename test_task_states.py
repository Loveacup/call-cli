"""No task may be assigned a state outside the declared vocabulary.

The state machine is enforced by branches scattered across bridge, release and runner.
That is fine, but it means a misspelled literal would create a state nothing ever
transitions out of — silently, since the writer would look like it succeeded. This gate
turns that class of typo into a build failure.
"""
import ast
import pathlib
import unittest

import task_states

ROOT = pathlib.Path(__file__).resolve().parent
RECEIPT_NAMES = {'receipt', 'safe_receipt', 'previous'}


def _product_modules():
    return sorted(p for p in ROOT.glob('*.py') if not p.name.startswith('test_'))


def _assigned_task_states():
    """Every string literal assigned to a task-like mapping's 'state' key."""
    out = []
    for path in _product_modules():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (isinstance(target, ast.Subscript)
                            and isinstance(target.slice, ast.Constant)
                            and target.slice.value == 'state'
                            and isinstance(node.value, ast.Constant)
                            and isinstance(node.value.value, str)):
                        owner = getattr(target.value, 'id', '')
                        if owner not in RECEIPT_NAMES:
                            out.append((path.name, node.lineno, node.value.value))
            elif (isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Attribute)
                  and node.func.attr == 'update'):
                owner = getattr(node.func.value, 'id', '')
                if owner in RECEIPT_NAMES:
                    continue
                for kw in node.keywords:
                    if (kw.arg == 'state' and isinstance(kw.value, ast.Constant)
                            and isinstance(kw.value.value, str)):
                        out.append((path.name, node.lineno, kw.value.value))
    return out


class TaskStateVocabularyTests(unittest.TestCase):

    def test_every_assigned_state_is_declared(self):
        bad = [(f, line, state) for f, line, state in _assigned_task_states()
               if state not in task_states.ALL_TASK_STATES]
        self.assertEqual(bad, [], f'states not in the vocabulary: {bad}')

    def test_the_vocabulary_covers_every_state_the_code_writes(self):
        written = {state for _, _, state in _assigned_task_states()}
        self.assertTrue(written, 'no state assignments found — the scan is broken')
        self.assertEqual(written - task_states.ALL_TASK_STATES, set())

    def test_active_and_settled_do_not_overlap(self):
        self.assertEqual(task_states.ACTIVE_STATES & task_states.SETTLED_STATES, frozenset())

    def test_every_state_is_reachable_from_one_of_the_sets(self):
        # A state that is neither active nor settled must still be reachable as a
        # documented terminal (closed/unknown/closing) rather than an accident.
        documented = task_states.ACTIVE_STATES | task_states.SETTLED_STATES | frozenset({
            task_states.CLOSING, task_states.CLOSED, task_states.UNKNOWN})
        self.assertEqual(documented, task_states.ALL_TASK_STATES)


if __name__ == '__main__':
    unittest.main()
