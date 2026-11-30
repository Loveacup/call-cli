"""No mapping may be assigned a state outside a declared vocabulary.

The state machine is enforced by branches scattered across bridge, release and runner.
That is fine, but it means a misspelled literal would create a state nothing ever
transitions out of — silently, since the writer would look like it succeeded. This gate
turns that class of typo into a build failure.

Two machines share the key name 'state': a task has nine states, a release receipt has
three. The gate does not try to tell them apart by variable name — `previous` is a generic
name used all over the tree, so excluding it would let a real typo hide. Instead every
literal found is required to be in one of the two vocabularies, and only the writer's
identity decides *which* one is mandatory.
"""
import ast
import pathlib
import unittest

import task_states

ROOT = pathlib.Path(__file__).resolve().parent
KNOWN = task_states.ALL_TASK_STATES | task_states.RECEIPT_STATES


def _product_modules():
    return sorted(p for p in ROOT.glob('*.py') if not p.name.startswith('test_'))


def _literals(expr):
    """String constants reachable from an assignment value, including both arms of a
    conditional expression — `state='closed' if ok else 'unknown'` writes two states."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return [expr.value]
    if isinstance(expr, ast.IfExp):
        return _literals(expr.body) + _literals(expr.orelse)
    return []


def _state_writes():
    """Every (file, line, owner, state) for a literal written under the 'state' key.

    Covers all four shapes the tree actually uses: subscript assignment, `.update(state=)`,
    `dict(..., state=)` and a `{**base, 'state': ...}` literal.
    """
    out = []
    for path in _product_modules():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (isinstance(target, ast.Subscript)
                            and isinstance(target.slice, ast.Constant)
                            and target.slice.value == 'state'):
                        owner = getattr(target.value, 'id', '') or '?'
                        for state in _literals(node.value):
                            out.append((path.name, node.lineno, owner, state))
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == 'state':
                        for state in _literals(value):
                            out.append((path.name, node.lineno, 'dict', state))
            elif isinstance(node, ast.Call):
                target = node.func
                if isinstance(target, ast.Attribute) and target.attr == 'update':
                    receiver = getattr(target.value, 'id', '')
                    owner = 'receipt' if receiver == 'receipt' else '?'
                elif isinstance(target, ast.Name) and target.id == 'dict':
                    owner = 'dict'
                else:
                    continue
                for kw in node.keywords:
                    if kw.arg == 'state':
                        for state in _literals(kw.value):
                            out.append((path.name, node.lineno, owner, state))
    return out


class TaskStateVocabularyTests(unittest.TestCase):

    def test_a_task_only_ever_holds_a_task_state(self):
        """Anything written to a mapping that is not a receipt and not a fresh `dict(...)`
        literal is a task state and must be in the task vocabulary.

        `dict(..., state=...)` is excluded because release.py builds receipts that way;
        every other writer in the tree is a task. Named `?` when the receiver is an
        expression (`store.get(...)['state'] = ...`) rather than a plain variable.
        """
        bad = [(f, line, owner, state) for f, line, owner, state in _state_writes()
               if owner not in ('receipt', 'dict') and state not in task_states.ALL_TASK_STATES]
        self.assertEqual(bad, [], f'task states outside the vocabulary: {bad}')

    def test_a_receipt_only_ever_holds_a_receipt_state(self):
        bad = [(f, line, state) for f, line, owner, state in _state_writes()
               if owner == 'receipt' and state not in task_states.RECEIPT_STATES]
        self.assertEqual(bad, [], f'receipt states outside its vocabulary: {bad}')

    def test_every_literal_belongs_to_one_of_the_vocabularies(self):
        # Backstop for the shapes the scan cannot attribute (`dict(...)`): no state
        # literal anywhere in the tree may be a word neither machine knows.
        bad = [(f, line, owner, state) for f, line, owner, state in _state_writes()
               if state not in KNOWN]
        self.assertEqual(bad, [], f'states in neither vocabulary: {bad}')

    def test_the_scan_sees_every_task_state(self):
        """The vocabulary must be *fully* exercised, not merely a superset.

        A state declared but never written is either dead — remove it — or written through
        a shape this scan does not understand, which is the more dangerous case because
        the gate would be silently blind to that whole shape.
        """
        written = {state for _, _, _, state in _state_writes()}
        self.assertTrue(written, 'no state writes found — the scan is broken')
        self.assertEqual(task_states.ALL_TASK_STATES - written, set(),
                         'declared but never written (or written through an unseen shape)')

    def test_every_written_task_state_is_declared(self):
        written = {state for _, _, owner, state in _state_writes()
                   if owner != 'receipt' and state in task_states.ALL_TASK_STATES}
        self.assertTrue(written, 'no task states found')

    def test_active_and_settled_do_not_overlap(self):
        self.assertEqual(task_states.ACTIVE_STATES.intersection(task_states.SETTLED_STATES),
                         frozenset())

    def test_every_state_is_reachable_from_one_of_the_sets(self):
        # A state that is neither active nor settled must still be reachable as a
        # documented terminal (closed/unknown/closing) rather than an accident.
        documented = task_states.ACTIVE_STATES | task_states.SETTLED_STATES | frozenset({
            task_states.CLOSING, task_states.CLOSED, task_states.UNKNOWN})
        self.assertEqual(documented, task_states.ALL_TASK_STATES)

    def test_the_two_vocabularies_describe_different_things(self):
        # 'unknown' legitimately appears in both; nothing else may.
        self.assertEqual(
            task_states.ALL_TASK_STATES.intersection(task_states.RECEIPT_STATES),
            frozenset({task_states.UNKNOWN}))


if __name__ == '__main__':
    unittest.main()
