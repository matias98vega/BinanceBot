#!/usr/bin/env python3
"""Repeated alerts of an active episode skip every channel (audit F-21 follow-up)."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import telegram_alerts
import utils


class AlertRepeatTests(unittest.TestCase):
    def _send(self, active, event_key='guardian_sl:x'):
        with patch('notification_guard.external_notifications_disabled', return_value=False), \
             patch.object(telegram_alerts, 'is_alert_event_active', return_value=active), \
             patch.object(telegram_alerts, 'send_telegram_alert') as telegram, \
             patch.object(utils.subprocess, 'run') as run:
            utils.send_alert('🚨 cierre fallido', event_key=event_key)
        return telegram, run

    def test_active_episode_skips_openclaw(self):
        telegram, run = self._send(active=True)
        telegram.assert_called_once()  # Telegram keeps its own dedup
        run.assert_not_called()

    def test_new_episode_reaches_openclaw(self):
        _, run = self._send(active=False)
        run.assert_called_once()

    def test_alerts_without_key_always_reach_openclaw(self):
        _, run = self._send(active=True, event_key=None)
        run.assert_called_once()


if __name__ == '__main__':
    unittest.main()
