"""The last line of the kill switch: a check of every socket operation of this process.

Python reports socket operations to audit hooks before it performs them, and does not perform them
if a hook raises an exception. That covers Hermit, Reticulum, LXMF and every other library written
in Python, without changing any of them. A hook cannot be removed again, which is what is wanted.

The hook does not apply to other processes. The Tor process needs its connections to the Tor
network, and other programs are none of Hermit's business.
"""

import logging
import sys
import threading

from hermit.core.errors import BlockedError
from hermit.core.network_policy import NetworkPolicy

log = logging.getLogger(__name__)

_policy: NetworkPolicy | None = None
_is_installed = False
_lock = threading.Lock()
#: Number of refused operations since the start of the program.
_blocked = 0


def activate(policy: NetworkPolicy) -> None:
    """Enforce the policy from now on. Does nothing for a profile without Tor."""
    global _policy, _is_installed
    if not policy.kill_switch:
        return
    with _lock:
        _policy = policy
        if not _is_installed:
            sys.addaudithook(_check)
            _is_installed = True
    log.info("The kill switch is active")


def is_active() -> bool:
    return _policy is not None


def blocked_operations() -> int:
    return _blocked


def _check(event: str, arguments: tuple) -> None:
    """Called by Python for every audited operation, so the common case must be fast."""
    if _policy is None or not event.startswith("socket."):
        return
    try:
        match event:
            case "socket.connect" | "socket.sendto" | "socket.sendmsg":
                host = _host_of(arguments[1])
                if host is not None:
                    _policy.authorize_connection(host)
            case "socket.bind":
                host = _host_of(arguments[1])
                if host is not None:
                    _policy.authorize_listening(host)
            case "socket.getaddrinfo" | "socket.gethostbyname":
                name = arguments[0]
                if name:
                    _policy.authorize_lookup(_text(name))
            # These ask a name server about a number, so even a number must not be looked up.
            case "socket.gethostbyaddr":
                _policy.authorize_connection(_text(arguments[0]))
            case "socket.getnameinfo":
                _policy.authorize_connection(_text(arguments[0][0]))
    except BlockedError as exc:
        global _blocked
        _blocked += 1
        log.error("%s", exc)  # Without the destination, which is nobody else's business.
        raise


def _host_of(address: object) -> str | None:
    """The host of an Internet address. ``None`` for connected and for local sockets."""
    if not isinstance(address, tuple) or not address:
        return None
    return _text(address[0])


def _text(value: object) -> str:
    return value.decode("ascii", "replace") if isinstance(value, bytes) else str(value)
