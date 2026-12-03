#!/usr/bin/env python3
"""CycleRunner.run must not shadow module-level names (incident 2026-12-03).

A local import or assignment of a module-level name anywhere in a function
makes that name local for the whole function, so an earlier use raises
UnboundLocalError. That crashed the deploy canary of 8086352 with ``logging``.
"""

import ast
import os
import unittest


def _bound_names(node):
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [(a.asname or a.name.split('.')[0]) for a in node.names]
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        return [node.id]
    return []


class CycleRunnerShadowingTests(unittest.TestCase):
    def test_functions_do_not_rebind_module_imports(self):
        path = os.path.join(os.path.dirname(__file__), 'orchestration', 'cycle_runner.py')
        with open(path, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        module_names = {name for node in tree.body for name in _bound_names(node)
                        if isinstance(node, (ast.Import, ast.ImportFrom))}
        offenders = []
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(fn):
                    for name in _bound_names(inner):
                        if name in module_names:
                            offenders.append((fn.name, name, inner.lineno))
        self.assertEqual([], offenders)


if __name__ == '__main__':
    unittest.main()
