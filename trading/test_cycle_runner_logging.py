#!/usr/bin/env python3
"""CycleRunner.run must not shadow the logging module (incident 2026-12-03).

A local ``import logging`` anywhere in ``run`` makes ``logging`` a local name
for the whole function, so an ``except`` that logs before that import ran
raised UnboundLocalError and the deploy canary rolled back.
"""

import ast
import os
import unittest


class CycleRunnerLoggingTests(unittest.TestCase):
    def test_run_has_no_local_logging_import(self):
        path = os.path.join(os.path.dirname(__file__), 'orchestration', 'cycle_runner.py')
        with open(path, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Import) and any(a.name == 'logging' and not a.asname for a in inner.names):
                        offenders.append((node.name, inner.lineno))
        self.assertEqual([], offenders)


if __name__ == '__main__':
    unittest.main()
