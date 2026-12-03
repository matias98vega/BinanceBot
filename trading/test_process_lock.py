#!/usr/bin/env python3
"""Offline regressions for the bot/Guardian process lock (audit F-09).

The lock file must never be deleted: deleting it while another process held
``flock`` on it let a second process lock a fresh inode, so the bot and the
Guardian could run at the same time.
"""

import fcntl
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import healthcheck
import utils


@unittest.skipIf(os.name == 'nt', 'flock semantics are POSIX-only')
class ProcessLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'trading_bot.lock')
        patcher = patch.object(utils.config, 'LOCK_FILE', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _hold_raw(self):
        """Simulate another process that has created and locked the file."""
        handle = open(self.path, 'a+', encoding='utf-8')
        self.addCleanup(handle.close)
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle

    def test_second_acquire_is_refused_while_held(self):
        first = utils.acquire_lock()
        self.addCleanup(utils.release_lock, first)
        self.assertIsNotNone(first)
        self.assertIsNone(utils.acquire_lock())

    def test_empty_lock_held_by_another_process_is_not_stolen(self):
        # The holder created the file and took flock but has not written its
        # pid yet; the old code saw an empty file as stale and deleted it.
        holder = self._hold_raw()
        inode = os.stat(self.path).st_ino
        self.assertIsNone(utils.acquire_lock())
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(os.stat(self.path).st_ino, inode)
        holder.close()

    def test_dead_holder_info_is_overwritten_in_place(self):
        with open(self.path, 'w', encoding='utf-8') as handle:
            json.dump({'pid': 2 ** 22 + 12345, 'created_at': 'old'}, handle)
        inode = os.stat(self.path).st_ino
        lock = utils.acquire_lock()
        self.addCleanup(utils.release_lock, lock)
        self.assertIsNotNone(lock)
        self.assertEqual(os.stat(self.path).st_ino, inode)
        with open(self.path, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['pid'], os.getpid())

    def test_release_keeps_the_file_empty_and_reacquirable(self):
        lock = utils.acquire_lock()
        inode = os.stat(self.path).st_ino
        utils.release_lock(lock)
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(os.stat(self.path).st_ino, inode)
        self.assertEqual(os.path.getsize(self.path), 0)
        again = utils.acquire_lock()
        self.addCleanup(utils.release_lock, again)
        self.assertIsNotNone(again)

    def test_file_owned_by_another_user_is_still_lockable(self):
        # A maintenance run as another user left the permanent file behind;
        # opening it read-write is refused but flock still works read-only.
        with open(self.path, 'w', encoding='utf-8'):
            pass
        real_open = os.open

        def refuse_write(path, flags, *args):
            if path == self.path and flags & os.O_RDWR:
                raise PermissionError(13, 'Permission denied', path)
            return real_open(path, flags, *args)

        with patch.object(utils.os, 'open', side_effect=refuse_write):
            lock = utils.acquire_lock()
        self.assertIsNotNone(lock)
        self.assertIsNone(utils.acquire_lock())
        utils.release_lock(lock)
        again = utils.acquire_lock()
        self.addCleanup(utils.release_lock, again)
        self.assertIsNotNone(again)

    def test_release_none_is_a_noop(self):
        utils.release_lock(None)

    def test_healthcheck_reads_empty_lock_as_idle(self):
        lock = utils.acquire_lock()
        self.assertEqual(healthcheck._lock_info(self.path)['status'], 'PRESENT')
        utils.release_lock(lock)
        self.assertEqual(healthcheck._lock_info(self.path)['status'], 'ABSENT')


if __name__ == '__main__':
    unittest.main()
