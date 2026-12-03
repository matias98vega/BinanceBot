#!/usr/bin/env python3
"""Pause new entries while an automatic deploy waits for the bot to be flat.

ops/auto_deploy.sh creates the flag file while a new release is pending and
refreshes it on every run (every 10 minutes); it removes it once the release is
deployed, or when the deploy failed or is blocked, so trading is never held for
nothing. The cycle keeps managing open positions as usual; only new entries
are skipped, so existing positions close by TP/SL/stale exit and the deploy can
proceed. A flag that has not been refreshed for MAX_AGE_SECONDS is ignored, so
a stopped auto-deploy cannot block trading indefinitely.
"""
import os
import time

DEFAULT_FLAG_PATH = '/run/binancebot-deploy-drain'
MAX_AGE_SECONDS = 3600


def flag_path():
    return os.environ.get('BINANCEBOT_DEPLOY_DRAIN_FLAG') or DEFAULT_FLAG_PATH


def drain_status(now=None, path=None):
    """Return {'active': bool, 'reason': str, 'age_seconds': float|None}."""
    path = path or flag_path()
    now = time.time() if now is None else now
    try:
        mtime = os.stat(path).st_mtime
    except FileNotFoundError:
        return {'active': False, 'reason': 'no_pending_deploy', 'age_seconds': None}
    except OSError as exc:
        return {'active': False, 'reason': f'unreadable_flag:{type(exc).__name__}', 'age_seconds': None}
    age = max(0.0, now - mtime)
    if age > MAX_AGE_SECONDS:
        return {'active': False, 'reason': 'stale_flag_ignored', 'age_seconds': age}
    return {'active': True, 'reason': 'deploy_pending', 'age_seconds': age}
