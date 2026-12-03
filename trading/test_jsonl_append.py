#!/usr/bin/env python3
"""JSONL appends never leave a truncated line (audit F-32)."""

import errno
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import jsonl_append


class JsonlAppendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'history', 'events.jsonl')

    def _lines(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read().splitlines()

    def test_appends_one_json_line(self):
        jsonl_append.append_jsonl(self.path, {'a': 1})
        jsonl_append.append_jsonl(self.path, {'b': 'ñ'})
        self.assertEqual([json.loads(line) for line in self._lines()], [{'a': 1}, {'b': 'ñ'}])

    def test_disk_full_midway_leaves_no_partial_line(self):
        jsonl_append.append_jsonl(self.path, {'ok': True})
        size = os.path.getsize(self.path)
        real_write = os.write
        calls = []

        def half_then_enospc(fd, data):
            calls.append(len(data))
            if len(calls) == 1:
                return real_write(fd, data[:len(data) // 2])
            raise OSError(errno.ENOSPC, 'No space left on device')

        with patch.object(jsonl_append.os, 'write', side_effect=half_then_enospc):
            with self.assertRaises(OSError):
                jsonl_append.append_jsonl(self.path, {'big': 'x' * 200})
        self.assertEqual(os.path.getsize(self.path), size)
        self.assertEqual(self._lines(), ['{"ok":true}'])

    def test_cut_tail_from_an_older_writer_is_not_glued_to_the_new_record(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('{"ok":1}\n{"cut":')
        jsonl_append.append_jsonl(self.path, {'next': 2})
        lines = self._lines()
        self.assertEqual(lines[1], '{"cut":')  # existing bytes are never rewritten
        self.assertEqual(json.loads(lines[2]), {'next': 2})

    def test_write_only_file_still_appends(self):
        os.makedirs(os.path.dirname(self.path))
        real_open = os.open

        def no_read(path, flags, *args):
            if flags & os.O_RDWR:
                raise PermissionError(13, 'Permission denied')
            return real_open(path, flags, *args)

        with patch.object(jsonl_append.os, 'open', side_effect=no_read):
            jsonl_append.append_jsonl(self.path, {'a': 1})
        self.assertEqual(self._lines(), ['{"a":1}'])

    def test_pre_entry_evidence_rolls_back_a_failed_write(self):
        import pre_entry_gate_evidence
        path = os.path.join(self.tmp.name, 'evidence.jsonl')
        pre_entry_gate_evidence.append_record({'evaluation_id': 'e1', 'event_type': 't'}, path=path)
        size = os.path.getsize(path)
        real_write = os.write

        def half_then_enospc(fd, data):
            real_write(fd, data[:5])
            raise OSError(errno.ENOSPC, 'No space left on device')

        with patch.object(jsonl_append.os, 'write', side_effect=half_then_enospc):
            with self.assertRaises(OSError):
                pre_entry_gate_evidence.append_record({'evaluation_id': 'e2', 'event_type': 't'}, path=path)
        self.assertEqual(os.path.getsize(path), size)

    def test_new_file_mode(self):
        jsonl_append.append_jsonl(self.path, {'a': 1}, mode=0o640)
        self.assertEqual(os.stat(self.path).st_mode & 0o777 & ~0o640, 0)


if __name__ == '__main__':
    unittest.main()
