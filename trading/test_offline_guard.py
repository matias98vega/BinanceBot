#!/usr/bin/env python3
"""Offline network guard for test processes (audit F-11)."""

import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import config_loader  # noqa: F401  (installs the guard)
import offline_guard


class OfflineGuardDetectionTests(unittest.TestCase):
    def test_production_processes_are_not_test_processes(self):
        for argv in (['/opt/binancebot/current/trading/bot.py'], ['sl_guardian.py'], ['telegram_bot.py']):
            self.assertFalse(offline_guard.is_test_process(argv=argv, environ={}))

    def test_muted_alerts_alone_do_not_enable_the_guard(self):
        self.assertFalse(offline_guard.is_test_process(
            argv=['bot.py'], environ={'BINANCEBOT_DISABLE_EXTERNAL_NOTIFICATIONS': 'true'}))

    def test_test_runners_and_test_mode_enable_the_guard(self):
        self.assertTrue(offline_guard.is_test_process(argv=['python -m unittest', 'discover'], environ={}))
        self.assertTrue(offline_guard.is_test_process(argv=['pytest'], environ={}))
        self.assertTrue(offline_guard.is_test_process(argv=['x.py'], environ={'BINANCEBOT_TEST_MODE': 'true'}))

    def test_local_addresses(self):
        self.assertTrue(offline_guard._is_local(('127.0.0.1', 80)))
        self.assertTrue(offline_guard._is_local(('::1', 80, 0, 0)))
        self.assertTrue(offline_guard._is_local(('localhost', 80)))
        self.assertTrue(offline_guard._is_local('/run/some.sock'))
        self.assertFalse(offline_guard._is_local(('api.binance.com', 443)))
        self.assertFalse(offline_guard._is_local(('203.0.113.7', 443)))


class OfflineGuardInstalledTests(unittest.TestCase):
    def test_guard_is_active_in_this_test_process(self):
        self.assertTrue(offline_guard._installed)

    def test_outbound_connection_fails_fast(self):
        with self.assertRaises(offline_guard.OfflineTestNetworkError):
            socket.create_connection(('api.binance.com', 443), timeout=1)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        with self.assertRaises(offline_guard.OfflineTestNetworkError):
            sock.connect(('203.0.113.7', 443))

    def test_loopback_still_works(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        client = socket.create_connection(server.getsockname(), timeout=2)
        client.close()


    def test_binance_client_fails_fast_without_backoff(self):
        import time
        import utils
        started = time.monotonic()
        with self.assertRaises(Exception) as caught:
            utils._urlopen('https://api.binance.com/api/v3/time', timeout=1)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(utils._blocked_by_offline_guard(caught.exception))
    def test_proxies_are_disabled(self):
        import urllib.request
        self.assertEqual(urllib.request.getproxies().get('https'), None)
        self.assertTrue(urllib.request.proxy_bypass('api.binance.com'))

    def test_modules_import_standalone_without_real_keys(self):
        # F-13: the guard provides dummy keys, so config imports in isolation.
        import subprocess
        import sys
        env = {k: v for k, v in os.environ.items()
               if k not in ('BINANCE_API_KEY', 'BINANCE_API_SECRET')}
        # Compare inside the child: a regression must never print a real key.
        code = ('import offline_guard; offline_guard.install(); import config, os; '
                'print(os.environ["BINANCE_API_KEY"] == "offline-test")')
        out = subprocess.run([sys.executable, '-c', code], cwd=os.path.dirname(os.path.abspath(__file__)),
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, 'child import failed')
        self.assertEqual(out.stdout.strip().splitlines()[-1], 'True')


if __name__ == '__main__':
    unittest.main()
