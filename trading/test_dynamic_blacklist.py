#!/usr/bin/env python3
"""Offline regressions for the dynamic blacklist file (audit F-18)."""

import json
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import market


class DynamicBlacklistWriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, 'blacklist_dynamic.json')
        for patcher in (patch.object(market, '_DYNAMIC_BL_FILE', self.path),
                        patch.object(market.utils, 'send_alert'),
                        patch.object(market.config, 'BLACKLIST_SYMBOLS', set())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _read(self):
        with open(self.path, encoding='utf-8') as handle:
            return json.load(handle)

    def test_add_and_remove_round_trip(self):
        market._persist_blacklist('AAAUSDT', 'fixture')
        self.assertEqual(self._read()['symbols'], ['AAAUSDT'])
        market._remove_from_dynamic_blacklist('AAAUSDT', 'fixture')
        data = self._read()
        self.assertEqual(data['symbols'], [])
        self.assertEqual(data['rehabilitated'][0]['symbol'], 'AAAUSDT')

    def test_failed_write_keeps_the_previous_file(self):
        market._persist_blacklist('AAAUSDT', 'fixture')
        with patch('atomic_persistence.os.replace', side_effect=OSError('disk full')):
            market._persist_blacklist('BBBUSDT', 'fixture')
        self.assertEqual(self._read()['symbols'], ['AAAUSDT'])
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith('.tmp')], [])

    def test_existing_file_mode_is_kept(self):
        with open(self.path, 'w', encoding='utf-8') as handle:
            json.dump({'symbols': [], 'log': []}, handle)
        os.chmod(self.path, 0o640)  # differs from the 0o644 fallback and the 0o600 default
        market._persist_blacklist('AAAUSDT', 'fixture')
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)

    def test_dangling_release_symlink_still_persists(self):
        shared = os.path.join(os.path.dirname(self.path), 'shared.json')
        os.symlink(shared, self.path)  # target missing
        market._persist_blacklist('AAAUSDT', 'fixture')
        self.assertTrue(os.path.islink(self.path))
        with open(shared, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['symbols'], ['AAAUSDT'])


if __name__ == '__main__':
    unittest.main()
