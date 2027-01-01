"""Runs the Tor process that belongs to this Hermit instance."""

import logging
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable

from python_socks import ProxyError, ProxyType
from python_socks.sync import Proxy

from hermit.core.errors import HermitError, NetworkError
from hermit.models.network_profile import is_onion_name
from hermit.models.tor import TorState, TorStatus
from hermit.network.tor.bundle import TorBundle
from hermit.network.tor.configuration import TorDirectories, plain_path, render_torrc
from hermit.network.tor.control import ControlConnection, ControlError, parse_pairs
from hermit.network.tor.onion_service import OnionService

log = logging.getLogger(__name__)

#: Seconds until the process must have opened its control port. A virus scanner can delay it.
_START_TIMEOUT = 120.0
#: Without progress for this time, the network probably blocks Tor.
_STALLED_SECONDS = 60.0
#: Pauses before the process is started again. The last one is repeated.
RESTART_PAUSES = (2.0, 5.0, 15.0, 30.0, 60.0)
#: A process that has run this long was healthy, so the pauses start from the beginning.
_HEALTHY_SECONDS = 300.0
_EVENTS = "STATUS_CLIENT HS_DESC"
#: Opening a circuit to an onion service usually takes less than ten seconds.
CONNECT_TIMEOUT = 45.0
#: Tor ignores more frequent requests to forget what it knows about onion services.
_FORGET_PAUSE = 10.0

NO_PROGRESS = (
    "Tor cannot reach its network. Check the Internet connection. If it works, this network may "
    "block Tor."
)
NOT_ANSWERING = "Tor has started, but it does not answer."
SILENT = "Tor does not answer at the moment. Hermit waits for it."
CONFIGURATION_REFUSED = "Tor has refused its configuration. Details are in the log file."
ENDED_EARLY = "Tor has ended while it was starting. Hermit starts it again."
#: The last message of Tor if its configuration is the reason for the end.
_REFUSAL = "Reading config failed"

#: Answers of the SOCKS port. The numbers above 0xF0 are extensions of Tor for onion services.
_SOCKS_ERRORS = {
    0x01: "Tor could not open this connection.",
    0x02: "The endpoint does not allow connections from Tor.",
    0x03: "The endpoint cannot be reached through Tor.",
    0x04: "The hostname could not be found, or the endpoint does not accept Tor.",
    0x05: "The endpoint refused the connection. It may not accept Tor.",
    0x06: "The endpoint did not answer in time.",
    0xF0: "The onion address is not published. Its host is probably offline.",
    0xF1: "The onion address is not valid any more.",
    0xF2: "The host of the onion address could not be reached.",
    0xF3: "The host of the onion address did not answer.",
    0xF4: "The onion address needs an authorization.",
    0xF5: "The onion address does not accept this authorization.",
    0xF6: "The onion address is not valid.",
    0xF7: "The host of the onion address did not answer in time.",
}


class TorManager:
    """Owns one Tor process, and never touches any other.

    A thread starts the process, watches it and starts it again after it has ended. Connections
    can only be opened through its SOCKS port, which resolves names inside the Tor network.
    """

    def __init__(self, bundle: TorBundle, directories: TorDirectories) -> None:
        self._bundle, self._directories = bundle, directories
        self._changed = threading.Condition()
        self._status = TorStatus()
        self._progress_at = 0.0
        self._has_circuit = False
        self._is_stopping = False
        self._retry_requested = False
        self._process: subprocess.Popen[bytes] | None = None
        self._output: threading.Thread | None = None
        self._is_refused = False
        self._control: ControlConnection | None = None
        self._socks_port: int | None = None
        self._service: OnionService | None = None
        self._forgotten_at = float("-inf")
        #: Tor uses separate circuits for connections with different credentials, so this
        #: profile never shares one with another program or an earlier session.
        self._isolation = secrets.token_hex(16)
        self._thread = threading.Thread(target=self._run, name="hermit-tor", daemon=True)

    # --- Used by other threads --------------------------------------------------------------------

    @property
    def status(self) -> TorStatus:
        return self._status

    @property
    def is_ready(self) -> bool:
        """True if a connection can be tried."""
        return self._socks_port is not None and self._status.progress == 100

    @property
    def process_id(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def start(self) -> None:
        self._set(TorState.STARTING)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        with self._changed:
            self._is_stopping = True
            self._changed.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.error("Tor did not stop in time")
        self._status = TorStatus()

    def retry(self) -> None:
        """Do not wait for the end of a pause."""
        with self._changed:
            self._retry_requested = True
            self._changed.notify_all()

    def wait_until_ready(self, is_cancelled: Callable[[], bool]) -> bool:
        """Block until connections are possible. Return ``False`` if that was cancelled."""
        with self._changed:
            while not self.is_ready:
                if self._is_stopping or is_cancelled():
                    return False
                self._changed.wait(0.5)
        return True

    def connect(
        self,
        host: str,
        port: int,
        timeout: float = CONNECT_TIMEOUT,
        purpose: str = "hermit",
    ) -> socket.socket:
        """Open a connection through Tor. The name is resolved by Tor and never by this computer.

        Connections with a different ``purpose`` never share a circuit.
        """
        socks_port = self._socks_port
        if socks_port is None:
            raise NetworkError("Tor is not connected.")
        proxy = Proxy(
            ProxyType.SOCKS5, "127.0.0.1", socks_port, purpose, self._isolation, rdns=True
        )
        try:
            return proxy.connect(host, port, timeout=timeout)
        except (ProxyError, TimeoutError) as exc:
            if is_onion_name(host):
                self._forget_onion_services()
            if isinstance(exc, TimeoutError):
                raise NetworkError("The endpoint did not answer in time through Tor.") from exc
            text = _SOCKS_ERRORS.get(_code_of(exc), "Tor could not open this connection.")
            raise NetworkError(text) from exc
        except OSError as exc:
            raise NetworkError("Tor does not accept connections right now.") from exc

    def _forget_onion_services(self) -> None:
        """Let Tor look up onion services again.

        A host gets new meeting points at every start. Tor would keep trying the old ones for
        minutes. Open connections are not affected.
        """
        control, now = self._control, time.monotonic()
        if control is None or now - self._forgotten_at < _FORGET_PAUSE:
            return
        self._forgotten_at = now
        try:
            control.request("SIGNAL NEWNYM")
        except ControlError as exc:
            log.info("Tor did not forget old onion services: %s", exc)

    def set_service(self, service: OnionService | None) -> None:
        """Offer this onion service, or none. It is created again whenever Tor starts again."""
        with self._changed:
            old, self._service = self._service, service
            control, is_ready = self._control, self.is_ready
        if old is not None:
            old.remove(control)
        if service is not None and control is not None and is_ready:
            self._create_service(service, control)

    # --- The thread -------------------------------------------------------------------------------

    def _run(self) -> None:
        failures = 0
        while not self._is_stopping:
            started = time.monotonic()
            problem, is_permanent = None, False
            try:
                self._session()
            except (NetworkError, ControlError) as exc:
                is_permanent = isinstance(exc, NetworkError)
                problem = exc.user_message if isinstance(exc, HermitError) else NOT_ANSWERING
                if isinstance(exc, _EndedEarly):
                    problem = ENDED_EARLY
                log.error("Tor: %s", exc)
            except Exception:  # last resort of a thread
                log.exception("Tor could not be controlled")
                problem = NOT_ANSWERING
            finally:
                self._clean_up()
            if self._is_stopping:
                break
            failures = 0 if time.monotonic() - started > _HEALTHY_SECONDS else failures
            pause = RESTART_PAUSES[min(failures, len(RESTART_PAUSES) - 1)]
            failures += 1
            self._set(
                TorState.ERROR if is_permanent else TorState.RECONNECTING,
                problem=problem or "Tor has stopped unexpectedly. Hermit starts it again.",
            )
            self._pause(None if is_permanent else pause)
        log.info("Tor stopped")

    def _pause(self, seconds: float | None) -> None:
        with self._changed:
            self._retry_requested = False
            self._changed.wait_for(lambda: self._is_stopping or self._retry_requested, seconds)

    def _session(self) -> None:
        """Run the process once. Returns after it has ended or Hermit wants to stop."""
        self._set(TorState.STARTING)
        self._bundle.verify()
        self._directories.create()
        for leftover in (self._directories.control_port, self._directories.cookie):
            leftover.unlink(missing_ok=True)  # Written by Tor. An old one would mislead Hermit.
        self._directories.defaults.write_text("", encoding="utf-8")
        text = render_torrc(self._bundle, self._directories)
        self._directories.configuration.write_text(text, encoding="utf-8", newline="\n")
        process = self._start_process()
        port = self._wait_for_control_port(process)
        control = ControlConnection(
            port,
            self._directories.cookie,
            self._on_event,
            self._wake_up,
            self._on_silence,
            lambda: self._is_stopping,
        )
        with self._changed:
            self._control = control
        # From now on Tor ends as soon as this connection does.
        control.request("TAKEOWNERSHIP")
        control.request(f"SETEVENTS {_EVENTS}")
        self._on_bootstrap(control.info("status/bootstrap-phase"))
        log.info("Tor %s is running", control.info("version").split()[0])
        is_announced = False
        while not (self._is_stopping or control.is_closed or process.poll() is not None):
            if self._status.progress == 100 and not is_announced:
                listener = control.info("net/listeners/socks").split()[0].strip('"')
                with self._changed:
                    self._socks_port = int(listener.rpartition(":")[2])
                    service = self._service
                    self._changed.notify_all()
                is_announced = True
                if service is not None:
                    self._create_service(service, control)
            # A question instead of events: it also notices a process that does not react any more.
            self._has_circuit = (
                control.info("status/circuit-established") == "1"
                and control.info("network-liveness") == "up"
            )
            self._update_state()
            with self._changed:
                self._changed.wait(1.0)
        if not self._is_stopping:
            log.warning("The Tor process or its control connection has ended")

    def _start_process(self) -> subprocess.Popen[bytes]:
        command = [
            plain_path(self._bundle.executable),
            "--defaults-torrc", plain_path(self._directories.defaults),
            "-f", plain_path(self._directories.configuration),
        ]  # fmt: skip
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            process = subprocess.Popen(
                command,
                cwd=self._directories.runtime,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=flags,
            )
        except OSError as exc:
            log.error("Tor could not be started: %s", exc.strerror)
            raise NetworkError(
                "Windows did not allow Hermit to start Tor. A virus scanner may block it."
            ) from exc
        self._process, self._is_refused = process, False
        self._output = threading.Thread(
            target=self._forward_output, args=(process,), name="hermit-tor-log", daemon=True
        )
        self._output.start()
        return process

    def _wait_for_control_port(self, process: subprocess.Popen[bytes]) -> int:
        """Tor writes ``PORT=127.0.0.1:1234`` as soon as it listens."""
        deadline = time.monotonic() + _START_TIMEOUT
        while not self._is_stopping:
            if process.poll() is not None:
                assert self._output is not None
                self._output.join(5)  # The reason is in the last lines.
                if self._is_refused:
                    raise NetworkError(CONFIGURATION_REFUSED)
                # Somebody has ended it, or it has crashed. Another attempt can succeed.
                raise _EndedEarly(f"The process has ended early with code {process.returncode}.")
            if time.monotonic() > deadline:
                raise ControlError(NOT_ANSWERING)
            try:
                text = self._directories.control_port.read_text("ascii")
                if text.endswith("\n") and self._directories.cookie.exists():
                    return int(text.strip().rpartition(":")[2])
            except OSError:
                pass
            with self._changed:
                self._changed.wait(0.05)
        raise ControlError("Hermit is closing.")

    def _create_service(self, service: OnionService, control: ControlConnection) -> None:
        try:
            service.create(control)
        except ControlError as exc:
            log.error("%s", exc)
        if self._service is not service:
            service.remove(control)  # It was replaced by another thread in the meantime.

    def _clean_up(self) -> None:
        """End the process of this session, and only this one."""
        with self._changed:
            control, self._control = self._control, None
            process, self._process = self._process, None
            service = self._service
            self._socks_port = None
            self._has_circuit = False
            self._status = TorStatus(
                TorState.STOPPING if self._is_stopping else TorState.RECONNECTING
            )
        if service is not None:
            service.interrupted()
        if control is not None and not control.is_closed:
            try:
                control.request("SIGNAL SHUTDOWN")
            except ControlError as exc:
                log.info("Tor was not asked to stop: %s", exc)
            control.close()
        if process is not None:
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                log.warning("Tor did not end by itself")
                process.kill()
                process.wait(5)

    def _forward_output(self, process: subprocess.Popen[bytes]) -> None:
        """Write the messages of Tor to the log. Tor removes addresses from them itself."""
        levels = {"[warn]": logging.WARNING, "[err]": logging.ERROR}
        assert process.stdout is not None
        with process.stdout as output:
            for raw in output:
                line = raw.decode("utf-8", "replace").strip()
                if _REFUSAL in line and process is self._process:
                    self._is_refused = True
                level = line.partition("] ")[0].rpartition(" ")[2]
                text = line.partition("] ")[2] or line
                log.log(levels.get(f"{level}]", logging.DEBUG), "%s", text)

    # --- Events (called on the thread of the control connection) ----------------------------------

    def _on_event(self, text: str) -> None:
        words = text.split()
        if words[0] == "STATUS_CLIENT" and len(words) > 2:
            if words[2] == "BOOTSTRAP":
                self._on_bootstrap(text)
        elif words[0] == "HS_DESC" and self._service is not None:
            self._service.handle_event(words)
        self._wake_up()

    def _on_bootstrap(self, text: str) -> None:
        values = parse_pairs(text)
        progress = int(values.get("PROGRESS", "0"))
        if progress != self._status.progress or self._status.state is TorState.STARTING:
            self._progress_at = time.monotonic()
        self._set(self._status.state, progress, values.get("SUMMARY", ""))
        if "WARNING" in values:
            log.warning("Tor has a problem at %d %%: %s", progress, values["WARNING"])

    def _on_silence(self) -> None:
        """Do not show a connection while nobody knows whether there is one."""
        log.warning("Tor does not answer at the moment")
        status = self._status
        if status.progress == 100:
            self._has_circuit = False
            self._set(TorState.DISCONNECTED, status.progress, status.step, SILENT)

    def _update_state(self) -> None:
        status = self._status
        problem = None
        if status.progress == 100:
            state = TorState.CONNECTED
            if not self._has_circuit:
                was_connected = status.state in (TorState.CONNECTED, TorState.DISCONNECTED)
                state = TorState.DISCONNECTED if was_connected else TorState.CONNECTING
                problem = "Tor has lost the connection to its network." if was_connected else None
        elif time.monotonic() - self._progress_at > _STALLED_SECONDS:
            state, problem = TorState.BLOCKED, NO_PROGRESS
        else:
            state = TorState.BOOTSTRAPPING
        self._set(state, status.progress, status.step, problem)

    def _set(
        self, state: TorState, progress: int = 0, step: str = "", problem: str | None = None
    ) -> None:
        with self._changed:
            if state is not self._status.state:
                log.info("Tor is %s", state)
            self._status = TorStatus(state, progress, step, problem)
            self._changed.notify_all()

    def _wake_up(self) -> None:
        with self._changed:
            self._changed.notify_all()


class _EndedEarly(ControlError):
    """The process has ended before Hermit could talk to it."""


def _code_of(error: ProxyError) -> int:
    """The code of a SOCKS answer. The library only mentions those of Tor in its message."""
    if error.error_code is not None:
        return error.error_code
    match = re.search(r"0X([0-9A-F]{1,2})$", str(error))
    return int(match.group(1), 16) if match else 0
