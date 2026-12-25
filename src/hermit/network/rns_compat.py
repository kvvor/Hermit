"""Adaptations needed to run RNS and LXMF inside a desktop application.

Verified against RNS 1.6.2 and LXMF 1.3.2. The version ranges in ``pyproject.toml`` are kept
narrow because of this module. Each adaptation has one reason:

* Signal handlers. ``RNS.Reticulum`` and ``LXMF.LXMRouter`` install SIGINT and SIGTERM
  handlers in their constructors. Python only allows that on the main thread, but the
  network must start on a worker thread to keep the interface responsive. The handlers
  would also end the process with ``os._exit`` and skip Hermit's own shutdown.
* ``RNS.panic``. If an interface cannot be created, for example because another program
  uses its port, RNS terminates the process with ``os._exit(255)``. A failed interface must
  not close the application, so the failure is recorded instead.
* TCP connection errors. RNS only writes them to its log. Hermit keeps the last one so that
  the settings window can show it.
* Lost delivery proofs. RNS transmits a packet on a link before it creates the receipt that
  recognises the proof of delivery. On a fast network the proof can arrive in between and is
  then dropped. LXMF closes the link and repeats the message, and the user sees "Sending"
  for up to half a minute although the message has arrived.
* Closing AutoInterface. RNS closes sockets that its own threads still use. The resulting
  ``OSError`` is expected and must not look like a crash.
* Repeated log lines. RNS reports a disconnected adapter every four seconds.
* Standard streams. ``Reticulum.exit_handler`` replaces ``sys.stdout`` and ``sys.stderr``.
"""

import logging
import re
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable

import LXMF
import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.TCPInterface import TCPClientInterface

log = logging.getLogger("hermit.rns")

_LEVELS = {
    RNS.LOG_CRITICAL: logging.CRITICAL,
    RNS.LOG_ERROR: logging.ERROR,
    RNS.LOG_WARNING: logging.WARNING,
    RNS.LOG_NOTICE: logging.INFO,
}
_LEVEL_NAMES = {
    RNS.loglevelname(level).strip(): _LEVELS.get(level, logging.DEBUG)
    for level in range(RNS.LOG_CRITICAL, RNS.LOG_EXTREME + 1)
}
_LOG_LINE = re.compile(r"(?:\[\d{4}-[^\]]*\] )?(\[\w+\])\s*(.*)", re.DOTALL)

_original_connect = TCPClientInterface.connect
_original_discovery_handler = AutoInterface.discovery_handler
_original_detach = AutoInterface.detach

_original_outbound = RNS.Transport.outbound

#: RNS waits for a proof only six round trips, which is a few milliseconds on a local network.
#: A recipient that is busy for a moment must not cause a healthy link to be closed.
_MIN_PROOF_TIMEOUT = 5.0
_REPEAT_SECONDS = 600.0
_recent_lines: dict[str, float] = {}


class _NoSignals:
    """Stands in for the ``signal`` module inside RNS and LXMF."""

    SIGINT = signal.SIGINT
    SIGTERM = signal.SIGTERM

    @staticmethod
    def signal(signum: int, handler: object) -> None:
        """Ignore the request to install a handler."""


def install(on_panic: Callable[[], None]) -> None:
    """Apply all adaptations. Must run before ``RNS.Reticulum`` is created."""
    # The attribute RNS.Reticulum is the class; the module is only found in sys.modules.
    sys.modules["RNS.Reticulum"].signal = _NoSignals
    sys.modules["LXMF.LXMRouter"].signal = _NoSignals
    RNS.panic = on_panic
    TCPClientInterface.connect = _connect_and_remember_error
    # Connect in the background: an unreachable endpoint must not delay local messaging.
    TCPClientInterface.SYNCHRONOUS_START = False
    AutoInterface.discovery_handler = _discovery_until_detached
    AutoInterface.detach = _stop_listeners_and_detach
    RNS.Transport.outbound = staticmethod(_outbound_with_early_receipt)


def _connect_and_remember_error(interface: TCPClientInterface, initial: bool = False) -> bool:
    try:
        # The non-initial variant raises instead of only logging the error.
        result = _original_connect(interface, initial=False)
    except Exception as exc:  # RNS handles every connection error the same way
        interface.hermit_last_error = describe_socket_error(exc)
        log.info("TCP connection failed: %s", interface.hermit_last_error)
        if initial:
            return False
        raise
    interface.hermit_last_error = None
    log.info("TCP connection established")
    return result


def _outbound_with_early_receipt(packet: RNS.Packet) -> bool:
    """Register the receipt of a link packet before the packet is transmitted.

    The original function still creates its own receipt after the transmission. It is replaced
    by the early one, which may already have been proven at that point. What counts as a valid
    proof does not change.
    """
    if not (
        packet.create_receipt
        and packet.packet_type == RNS.Packet.DATA
        and packet.context == RNS.Packet.NONE
        and packet.destination.type == RNS.Destination.LINK
    ):
        return _original_outbound(packet)
    transport = RNS.Transport
    early = RNS.PacketReceipt(packet)
    early.set_timeout(max(early.timeout, _MIN_PROOF_TIMEOUT))
    with transport.receipts_lock:
        transport.receipts.append(early)
    sent = False
    try:
        sent = _original_outbound(packet)
    finally:
        with transport.receipts_lock:
            unwanted = packet.receipt if sent else early
            if unwanted in transport.receipts:
                transport.receipts.remove(unwanted)
    if sent:
        packet.receipt = early
    return sent


def _discovery_until_detached(interface: AutoInterface, *args: object, **kwargs: object) -> None:
    try:
        _original_discovery_handler(interface, *args, **kwargs)
    except OSError:
        if not interface.detached:
            raise


def _stop_listeners_and_detach(interface: AutoInterface) -> None:
    """End the listener loops first. RNS closes their sockets while they are still running."""
    stoppers = [
        threading.Thread(target=server.shutdown, daemon=True)
        for server in list(interface.interface_servers.values())
    ]
    for stopper in stoppers:
        stopper.start()
    for stopper in stoppers:
        stopper.join(timeout=1.0)
    _original_detach(interface)


def describe_socket_error(exc: Exception) -> str:
    if isinstance(exc, socket.gaierror):
        return "The hostname could not be found."
    if isinstance(exc, TimeoutError):
        return "The endpoint did not answer in time."
    if isinstance(exc, ConnectionRefusedError):
        return "The endpoint refused the connection."
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return "The connection could not be established."


def forward_log(line: str) -> None:
    """Pass one formatted RNS log line on to Python logging."""
    match = _LOG_LINE.match(line)
    level = _LEVEL_NAMES.get(match.group(1), logging.INFO) if match else logging.INFO
    text = match.group(2) if match else line
    if level > logging.INFO and _was_logged_recently(text):
        return
    log.log(level, "%s", text)


def _was_logged_recently(text: str) -> bool:
    # RNS serialises its log calls with a lock, so no further synchronisation is needed.
    now = time.monotonic()
    last = _recent_lines.get(text)
    if last is not None and now - last < _REPEAT_SECONDS:
        return True
    if len(_recent_lines) > 200:
        _recent_lines.clear()
    _recent_lines[text] = now
    return False


def shut_down(router: LXMF.LXMRouter | None) -> None:
    """Run the LXMF and RNS exit handlers and keep the standard streams usable."""
    streams = sys.stdout, sys.stderr
    try:
        RNS.Stamps.cancel_all_work()
        if router is not None:
            router.exit_handler()
        RNS.Reticulum.exit_handler()
    finally:
        for replaced, original in zip((sys.stdout, sys.stderr), streams, strict=True):
            if replaced is not None and replaced is not original:
                replaced.close()
        sys.stdout, sys.stderr = streams
