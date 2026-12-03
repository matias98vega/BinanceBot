#!/usr/bin/env python3
"""Crash-safe JSONL appends (audit F-32).

A plain ``open(path, 'a').write(line)`` that fails midway (for example with
ENOSPC when the disk is full) leaves a truncated line behind. The data quality
audit then reports the file as CRITICAL and blocks every deploy.

``append_line`` writes one complete line or nothing:

- it holds an exclusive ``flock`` on the file while appending, so the
  rollback below never cuts a line another process is writing;
- if the write fails or is short, it truncates the file back to its size
  before the append and re-raises;
- if the file does not end with a newline (a tail cut by an older writer or a
  crash), it starts the new record on its own line instead of gluing it to the
  broken one. Existing bytes are never rewritten or removed.

The rollback assumes every writer of the file takes the same ``flock`` (all
JSONL writers in this repository use this module or ``write_locked``).
"""

import fcntl
import json
import os


def write_locked(fd, payload, readable=True):
    """Append ``payload`` to ``fd`` (O_APPEND, flock already held) or nothing.

    On a failed or short write the file is truncated back to its size before
    the append. With ``readable`` a cut tail gets a newline first.
    """
    start = os.fstat(fd).st_size
    if readable and start > 0 and os.pread(fd, 1, start - 1) != b'\n':
        payload = b'\n' + payload
    written = 0
    try:
        while written < len(payload):
            count = os.write(fd, payload[written:])
            if count <= 0:
                raise OSError('short write appending (fd %s)' % fd)
            written += count
    except BaseException:
        try:
            os.ftruncate(fd, start)
        except OSError:
            pass
        raise
    return written


def append_line(path, line, mode=0o666):
    """Append ``line`` (a newline is added if missing) atomically or not at all."""
    data = line if line.endswith('\n') else line + '\n'
    payload = data.encode('utf-8')
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    readable = True
    try:
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, mode)
    except PermissionError:
        # Writable but not readable: append without the cut-tail check.
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, mode)
        readable = False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            write_locked(fd, payload, readable=readable)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def append_jsonl(path, record, mode=0o666, **dumps_kwargs):
    """Serialize ``record`` as one JSON line and append it with ``append_line``."""
    options = {'ensure_ascii': False, 'separators': (',', ':')}
    options.update(dumps_kwargs)
    append_line(path, json.dumps(record, **options), mode=mode)
