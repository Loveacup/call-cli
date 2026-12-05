"""No module may import another that imports it back.

This gate exists because the bridge/release cycle was not a tidy two-way import: it was
`_ExistingStore(Store)` reaching for the store's connection management while `bridge`
reached for the release transition inside its own transaction. Both sides were doing
something reasonable; together they made the dependency graph unanalysable. The cycle is
gone because the release transition lives in `release_fence`, which neither side owns.
"""
import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent


def _product_modules():
    return {p.stem: p for p in ROOT.glob('*.py') if not p.name.startswith('test_')}


def _dependencies(name, mods):
    tree = ast.parse(mods[name].read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split('.')[0]
            if root in mods:
                found.add(root)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split('.')[0]
                if root in mods:
                    found.add(root)
    return found


def _cycles(graph):
    index, low, stack, on_stack, found, counter = {}, {}, [], set(), [], [0]

    def visit(node):
        index[node] = low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for other in graph.get(node, ()):
            if other not in index:
                visit(other)
                low[node] = min(low[node], low[other])
            elif other in on_stack:
                low[node] = min(low[node], index[other])
        if low[node] == index[node]:
            component = []
            while True:
                popped = stack.pop()
                on_stack.discard(popped)
                component.append(popped)
                if popped == node:
                    break
            if len(component) > 1:
                found.append(sorted(component))

    for node in graph:
        if node not in index:
            visit(node)
    return found


class DependencyGraphTests(unittest.TestCase):

    def test_no_import_cycles(self):
        mods = _product_modules()
        graph = {name: _dependencies(name, mods) for name in mods}
        self.assertEqual(_cycles(graph), [], 'import cycles reintroduced')

    def test_bridge_does_not_reach_release(self):
        mods = _product_modules()
        text = mods['bridge'].read_text()
        self.assertNotIn('from .release import', text)
        self.assertNotIn('from release import', text)
        self.assertNotIn('release' , _dependencies('bridge', mods))

    def test_shared_concepts_are_defined_once(self):
        mods = _product_modules()
        for symbol, owner in (('TurnFence', 'turn_fence.py'),
                              ('Origin', 'origin.py'),
                              ('ReleaseFence', 'release_fence.py')):
            holders = []
            for name, path in mods.items():
                tree = ast.parse(path.read_text())
                if any(isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == symbol
                       for n in tree.body):
                    holders.append(path.name)
            self.assertEqual(holders, [owner], f'{symbol} must be declared only in {owner}')

    def test_pulse_depends_only_on_events_and_has_no_bridge_edge(self):
        mods = _product_modules()
        self.assertLessEqual(_dependencies('pulse', mods), {'events'})
        self.assertNotIn('pulse', _dependencies('bridge', mods))
        self.assertNotIn('bridge', _dependencies('pulse', mods))


if __name__ == '__main__':
    unittest.main()
