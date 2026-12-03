#!/usr/bin/env python3
"""The volume filter uses closed 1h candles only (audit S-01)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import market

HOUR = 3_600_000


def _kline(open_ms, volume):
    return [open_ms, '1', '1', '1', '1', str(volume), open_ms + HOUR - 1]


class VolumeFilterTests(unittest.TestCase):
    def test_open_candle_is_ignored(self):
        now = 100 * HOUR + 60_000  # one minute into a new hour
        klines = [_kline(h * HOUR, 100.0) for h in range(76, 100)]
        klines.append(_kline(100 * HOUR, 2.0))  # partial volume of the open candle
        avg, ratio = market._volume_ratio(klines, now_ms=now)
        self.assertAlmostEqual(avg, 100.0)
        self.assertAlmostEqual(ratio, 1.0)  # the old code saw 0.02 and discarded it

    def test_low_closed_volume_is_still_rejected(self):
        now = 100 * HOUR + 60_000
        klines = [_kline(h * HOUR, 100.0) for h in range(76, 99)]
        klines.append(_kline(99 * HOUR, 10.0))  # last closed candle is dead
        klines.append(_kline(100 * HOUR, 500.0))
        _, ratio = market._volume_ratio(klines, now_ms=now)
        self.assertLess(ratio, 0.5)

    def test_klines_without_close_time_fall_back_to_all_candles(self):
        klines = [[0, '1', '1', '1', '1', '50']] * 5
        avg, ratio = market._volume_ratio(klines, now_ms=0)
        self.assertAlmostEqual(avg, 50.0)
        self.assertAlmostEqual(ratio, 1.0)


if __name__ == '__main__':
    unittest.main()
