#!/usr/bin/env python3
"""openclaw skips only messages it already delivered in the active episode (audit F-21 follow-up)."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(__file__))

import telegram_alerts
import utils


class AlertRepeatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, 'alert_state.json')
        patcher = patch.object(telegram_alerts, 'ALERT_STATE_FILE', self.state_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _activate(self, key='guardian_sl:x'):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({'event_conditions': {key: {'active': True}}}, f)

    def _send(self, msg='🚨 cierre fallido', event_key='guardian_sl:x', returncode=0):
        with patch('notification_guard.external_notifications_disabled', return_value=False), \
             patch.object(telegram_alerts, 'send_telegram_alert') as telegram, \
             patch.object(utils.subprocess, 'run', return_value=MagicMock(returncode=returncode)) as run:
            utils.send_alert(msg, event_key=event_key)
        return telegram, run

    def test_delivered_message_is_not_resent_to_openclaw(self):
        self._activate()
        _, first = self._send()
        telegram, second = self._send()
        first.assert_called_once()
        telegram.assert_called_once()  # Telegram keeps its own dedup
        second.assert_not_called()

    def test_failed_openclaw_send_is_retried(self):
        self._activate()
        self._send(returncode=1)
        _, run = self._send()
        run.assert_called_once()

    def test_different_message_on_same_key_reaches_openclaw(self):
        self._activate()
        self._send(msg='🚨 cierre no enviado')
        _, run = self._send(msg='🚨 cierre no ejecutado')
        run.assert_called_once()

    def test_inactive_episode_is_not_deduplicated(self):
        self._send()
        _, run = self._send()
        run.assert_called_once()

    def test_alerts_without_key_always_reach_openclaw(self):
        self._activate()
        self._send(event_key=None)
        _, run = self._send(event_key=None)
        run.assert_called_once()


if __name__ == '__main__':
    unittest.main()
