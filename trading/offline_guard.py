"""Block outbound network access from test processes (audit F-11).

Some tests reached the real Binance API (signed account reads when the VPS
``.env`` was loaded) through code paths nobody mocked. Importing ``config_loader``
installs this guard whenever the process is a test run, so any such leak
fails fast and loudly instead of talking to the exchange.

Production processes are never affected: the guard only activates under the
test detection that already keeps tests from writing production analytics
and operational state (``BINANCEBOT_TEST_MODE`` or a
``unittest``/``discover``/``pytest`` argv). It deliberately ignores
``BINANCEBOT_DISABLE_EXTERNAL_NOTIFICATIONS``, which only mutes alerts.
Loopback and Unix sockets stay allowed for local fixtures; proxy variables
are cleared so a loopback proxy cannot tunnel out.
"""

import ipaddress
import os
import socket
import sys

_installed = False
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex
_original_create_connection = socket.create_connection


class OfflineTestNetworkError(ConnectionRefusedError):
    """Raised when a test process tries to reach a non-local host."""


def _is_local(address):
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX paths and other non-IP families
    host = str(address[0]).strip('[]').lower()
    if host in {'localhost', 'localhost.localdomain', ''}:
        return True
    try:
        return ipaddress.ip_address(host.split('%', 1)[0]).is_loopback
    except ValueError:
        return False


def _check(address):
    if not _is_local(address):
        raise OfflineTestNetworkError(
            f'OFFLINE_TEST_GUARD: outbound connection to {address!r} blocked in a test process; '
            'mock the client instead'
        )


def _guarded_connect(self, address):
    _check(address)
    return _original_connect(self, address)


def _guarded_connect_ex(self, address):
    _check(address)
    return _original_connect_ex(self, address)


def _guarded_create_connection(address, *args, **kwargs):
    _check(address)
    return _original_create_connection(address, *args, **kwargs)


def is_test_process(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    argv = sys.argv if argv is None else argv
    if str(environ.get('BINANCEBOT_TEST_MODE') or '').strip().lower() in {'1', 'true', 'yes'}:
        return True
    text = ' '.join(str(arg).lower() for arg in argv)
    return 'unittest' in text or 'discover' in text or 'pytest' in text


def install():
    global _installed
    if _installed:
        return
    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
    socket.create_connection = _guarded_create_connection
    # A loopback HTTP(S) proxy would tunnel to the exchange past the loopback
    # exemption: test processes never use proxies.
    for name in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy'):
        os.environ.pop(name, None)
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = '*'
    # Dummy keys: modules that load config import standalone (audit F-13), and
    # a .env with real keys never fills them in a test process (load_dotenv
    # only sets missing variables).
    for name in ('BINANCE_API_KEY', 'BINANCE_API_SECRET'):
        if not os.environ.get(name):
            os.environ[name] = 'offline-test'
    _installed = True


def production_write_blocked(path, production_path):
    """True when a test process is about to write a real runtime file.

    ``production_path`` is captured at import, before tests patch module
    paths to temporary files, so patched paths keep working (audit F-27).
    """
    try:
        same = os.path.abspath(os.fspath(path)) == os.path.abspath(os.fspath(production_path))
    except TypeError:
        return False
    return same and is_test_process()


def install_if_test_process():
    if is_test_process():
        install()
    return _installed
