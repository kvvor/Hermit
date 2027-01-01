"""Lifecycle and diagnostics of the Reticulum instance."""

import logging
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.Interface import Interface
from RNS.Interfaces.TCPInterface import TCPClientInterface

from hermit.core.errors import HermitError, NetworkError
from hermit.models.access import REFUSALS, Admission, JoinState, JoinStatus
from hermit.models.network import HostStatus, LanStatus, Membership, TcpState, TcpStatus
from hermit.models.network_profile import AccessMode, ConnectionType, NetworkMode
from hermit.models.tor import OnionState, OnionStatus, TorStatus
from hermit.network import gate, rns_compat
from hermit.network.connector import Connector
from hermit.network.gate import HostDecisions, HostGate
from hermit.network.heartbeat import Heartbeat
from hermit.network.lan_devices import find_lan_devices
from hermit.network.membership import MembershipCheck
from hermit.network.network_config import (
    LAN_INTERFACE,
    TCP_INTERFACE,
    NetworkConfig,
    render_reticulum_config,
    write_reticulum_config,
)
from hermit.network.outbound_interface import OutboundInterface
from hermit.network.private_interfaces import (
    NOT_PROTECTED,
    ProtectedServerInterface,
    add_private_interface,
    everything_is_protected,
    set_access_code,
)
from hermit.network.tor.manager import TorManager
from hermit.network.tor.onion_service import OnionService

log = logging.getLogger(__name__)

PORT_IN_USE = (
    "Another Reticulum program on this computer already uses the local discovery port. "
    "Close it and restart Hermit to use the local network."
)
NO_ADAPTER = "No connected network adapter with an IPv6 link-local address was found."
NO_MULTICAST = (
    "No multicast traffic is received. A firewall or the network may block local discovery."
)
LAN_FAILED = "The local network interface could not be started."
SHARED_INSTANCE = (
    "Reticulum has joined another program on this computer although Hermit does not allow that. "
    "The network was stopped."
)

NOT_THROUGH_TOR = (
    "The network was stopped, because an interface that does not use Tor was found. Hermit has not "
    "connected to any other network."
)

#: AutoInterface needs a few seconds before the absence of multicast echoes means anything.
_MULTICAST_GRACE_SECONDS = 15.0
#: The address of a VPN only exists while the VPN is connected.
_HOST_RETRY_SECONDS = 15.0
#: Pauses between two questions to a host that has not decided yet or cannot be reached.
_JOIN_PAUSES = (5.0, 10.0, 20.0, 30.0)
#: Pauses before Hermit tries to reach its own onion address, and before it gives up.
_SELF_TEST_PAUSES = (5.0, 15.0, 30.0, 60.0)


@dataclass(frozen=True, slots=True)
class LocalMember:
    """What a private network needs to know about this user, and where it stores changes.

    All functions can be called on any thread.
    """

    identity: RNS.Identity
    name: Callable[[], str]
    #: Decides about visitors, if this computer is the host.
    decisions: HostDecisions
    onion_key: Callable[[], str | None]
    #: Called with the key and the address, before anybody learns the address.
    save_onion_key: Callable[[str, str], None]
    #: The host has sent the password of the network, or another one than before.
    save_password: Callable[[str], None]


class ReticulumManager:
    """Starts Reticulum once per process and reports on its interfaces.

    RNS keeps its state in module globals and cannot be started a second time in the same
    process. Changed network settings therefore need an application restart.
    """

    def __init__(
        self,
        directory: Path,
        config: NetworkConfig,
        member: LocalMember | None = None,
        tor: TorManager | None = None,
        *,
        debug: bool = False,
    ) -> None:
        self._directory = directory
        self._config = config
        self._member = member
        self._tor = tor
        self._connector = Connector(config.policy, tor)
        self._debug = debug
        self._lan_problem: str | None = None
        self._host_problem: str | None = None
        self._private_interface: Interface | None = None
        #: The connection to a public node through Tor.
        self._tor_interface: OutboundInterface | None = None
        self._service: OnionService | None = None
        self._membership: MembershipCheck | None = None
        self._heartbeat: Heartbeat | None = None
        self._joining = JoinStatus()
        self._refusal: Admission | None = None
        self._next_host_attempt = 0.0
        self._started_at = 0.0
        self._running = False
        self._stopping = threading.Event()
        self._hurry = threading.Event()

    def start(self) -> None:
        """Start Reticulum. Blocks for several seconds and must not run on the GUI thread."""
        rns_compat.install(on_panic=self._interface_failed)
        private = self._config.private
        uses_lan = private.connection is ConnectionType.LAN if private else self._config.lan_enabled
        devices = self._select_lan_devices() if uses_lan else None
        try:
            write_reticulum_config(self._directory, render_reticulum_config(self._config, devices))
            RNS.Reticulum(
                configdir=str(self._directory),
                loglevel=RNS.LOG_DEBUG if self._debug else RNS.LOG_WARNING,
                logdest=rns_compat.forward_log,
            )
        except HermitError:
            raise
        except Exception as exc:
            log.exception("Reticulum could not be started")
            raise NetworkError(
                "The Reticulum network stack could not be started. Details are in the log file."
            ) from exc
        self._started_at = time.monotonic()
        self._running = True
        instance = RNS.Reticulum.get_instance()
        if instance.is_connected_to_shared_instance or instance.is_shared_instance:
            raise NetworkError(SHARED_INSTANCE)
        self.check_isolation()
        if self._config.mode is NetworkMode.PRIVATE:
            self._start_private_network(devices or [])
        elif self._config.policy.kill_switch:
            self._connect_through_tor()
        else:
            self._remove_failed_lan_interface()
        log.info(
            "Reticulum %s started (%s, transport: %s, local network: %s, TCP: %s)",
            RNS.__version__,
            self._config.mode,
            self._config.policy.transport,
            "on" if devices else "off",
            "on" if self._config.tcp_enabled or (private and private.endpoint) else "off",
        )

    def stop(self) -> None:
        """End everything that waits. Reticulum itself is stopped by ``rns_compat.shut_down``."""
        self._stopping.set()
        self._hurry.set()

    def poll(self) -> None:
        """Do what has to be done repeatedly while the network runs."""
        self.check_isolation()
        private = self._config.private
        if self._heartbeat is not None and self._heartbeat.is_lost():
            log.info("The host does not answer any more. The connection is opened again")
            self._drop_connections()
        if private is None or self._private_interface is not None:
            return
        if private.is_host:
            if private.hosting_enabled and time.monotonic() >= self._next_host_attempt:
                self._try_to_host()
        elif private.password and self._joining.state is not JoinState.NOT_USED:
            self._add_private([])  # The host has just accepted this user.
            self._joining = JoinStatus()

    def check_isolation(self) -> None:
        """Raise ``NetworkError`` if there is an interface that the profile must not have."""
        if self._config.mode is NetworkMode.PRIVATE and not everything_is_protected():
            log.critical("An unprotected interface was found in a private network")
            raise NetworkError(NOT_PROTECTED)
        if self._config.policy.kill_switch and not _everything_uses_tor():
            log.critical("An interface without Tor was found while the kill switch is active")
            raise NetworkError(NOT_THROUGH_TOR)

    def retry(self) -> None:
        """Do not wait any longer before the next attempt to connect."""
        self._hurry.set()
        self._next_host_attempt = 0.0
        if self._tor is not None:
            self._tor.retry()
        for interface in (self._tor_interface, self._private_interface):
            if isinstance(interface, OutboundInterface):
                interface.retry_now()

    def reconnect(self) -> None:
        """Replace connections that cannot have survived, for example a sleep of the computer."""
        self._drop_connections()
        self.retry()

    def _drop_connections(self) -> None:
        for interface in (self._tor_interface, self._private_interface):
            if isinstance(interface, OutboundInterface):
                interface.drop_connection()

    # --- Tor --------------------------------------------------------------------------------------

    def _connect_through_tor(self) -> None:
        """Connect to the chosen public node. Without one, nothing is connected at all."""
        config = self._config
        if not config.tcp_enabled:
            return
        self._tor_interface = OutboundInterface(
            RNS.Transport,
            TCP_INTERFACE,
            config.tcp_host,
            config.tcp_port,
            lambda is_cancelled: self._connector.open(
                config.tcp_host, config.tcp_port, is_cancelled
            ),
            uses_tor=True,
        )
        RNS.Reticulum.get_instance()._add_interface(self._tor_interface)
        self.check_isolation()

    def tor_status(self) -> TorStatus:
        return self._tor.status if self._tor is not None else TorStatus()

    # --- Private networks -----------------------------------------------------------------------

    def _start_private_network(self, devices: list[str]) -> None:
        """Add the protected interface, and nothing if that is not possible."""
        private = self._config.private
        if private is None:
            log.warning("The access data of the private network are missing")
        elif private.is_host:
            if private.hosting_enabled:
                self._try_to_host()
        elif not private.password:
            self._joining = JoinStatus(JoinState.CONNECTING)
            threading.Thread(target=self._join, name="hermit-join", daemon=True).start()
        elif private.connection is ConnectionType.TCP_CLIENT or devices:
            self._add_private(devices)

    def _add_private(self, devices: list[str]) -> None:
        private = self._config.private
        assert private is not None
        host_gate, opener = None, None
        is_added = threading.Event()  # Reticulum connects before it returns the interface.
        if private.access is AccessMode.MEMBERS:
            assert self._member is not None
            if private.is_host:
                host_gate = HostGate(self._member.identity, self._member.decisions, self._password)
            else:

                def opener(is_cancelled: Callable[[], bool]) -> socket.socket:
                    is_added.wait(30.0)
                    return self._open_as_member(is_cancelled)

        interface = add_private_interface(private, devices, self._connector, host_gate, opener)
        self._private_interface = interface
        self.check_isolation()
        self._membership = self._membership_check()
        if isinstance(interface, OutboundInterface):
            # Only Hermit can let in single members, so this host knows the question.
            is_hermit = private.access is AccessMode.MEMBERS
            self._heartbeat = Heartbeat(interface, must_answer=is_hermit)
        is_added.set()

    def _membership_check(self) -> MembershipCheck:
        private = self._config.private
        assert private is not None and self._private_interface is not None
        is_lan = private.connection is ConnectionType.LAN
        return MembershipCheck(
            self._private_interface, answers=is_lan or private.is_host, asks=not private.is_host
        )

    def _password(self) -> str:
        assert self._config.private is not None
        return self._config.private.password

    def _change_password(self, password: str) -> None:
        """Use another password for the running interface. It must be disconnected."""
        private = self._config.private
        assert private is not None
        if self._membership is not None:
            self._membership.close()
        self._config = replace(self._config, private=replace(private, password=password))
        if self._private_interface is not None:
            set_access_code(self._private_interface, private.network_id, password)
            self._membership = self._membership_check()

    # --- As a member ------------------------------------------------------------------------------

    def _open_as_member(self, is_cancelled: Callable[[], bool]) -> socket.socket:
        """Open a connection to the host and prove who this user is."""
        private, member = self._config.private, self._member
        assert private is not None and member is not None
        connection = self._connector.open(private.host, private.port, is_cancelled)
        try:
            answer = gate.ask(connection, member.identity, bytes.fromhex(private.host_key))
            if answer.password is None:
                self._refusal = answer.admission
                raise NetworkError(REFUSALS.get(answer.admission, gate.NO_ANSWER))
            self._refusal = None
            if answer.password != private.password:
                log.info("The host has changed the password of the network")
                member.save_password(answer.password)
                self._change_password(answer.password)
        except BaseException:
            connection.close()
            raise
        return connection

    def _join(self) -> None:
        """Hand in the invitation until the host has decided. Runs on its own thread."""
        private, member = self._config.private, self._member
        assert private is not None and member is not None
        attempt = 0
        while not self._stopping.is_set():
            self._hurry.clear()
            try:
                connection = self._connector.open(private.host, private.port, self._stopping.is_set)
                with connection:
                    answer = gate.ask(
                        connection,
                        member.identity,
                        bytes.fromhex(private.host_key),
                        private.invitation,
                        member.name(),
                    )
            except (NetworkError, OSError) as exc:
                is_known = isinstance(exc, HermitError)
                problem = exc.user_message if is_known else rns_compat.describe_socket_error(exc)
                state = self._joining.state  # A lost connection does not undo a request.
                self._joining = JoinStatus(state, problem=problem)
            else:
                log.info("The host has answered the invitation: %s", answer.admission)
                if answer.password is not None:
                    member.save_password(answer.password)
                    self._config = replace(
                        self._config,
                        private=replace(private, password=answer.password, invitation=None),
                    )
                    return  # poll() connects the network.
                if answer.admission.is_refusal:
                    self._joining = JoinStatus(JoinState.REFUSED, answer.admission)
                    return
                self._joining = JoinStatus(JoinState.WAITING_FOR_APPROVAL)
            self._hurry.wait(_JOIN_PAUSES[min(attempt, len(_JOIN_PAUSES) - 1)])
            attempt += 1

    def join_status(self) -> JoinStatus:
        return self._joining

    @property
    def is_removed(self) -> bool:
        """The host does not let this user in any more."""
        return self._refusal is not None

    # --- As the host ------------------------------------------------------------------------------

    def _try_to_host(self) -> None:
        self._next_host_attempt = time.monotonic() + _HOST_RETRY_SECONDS
        try:
            private = self._config.private
            assert private is not None
            is_onion = private.connection is ConnectionType.ONION_HOST
            key = self._member.onion_key() if is_onion and self._member is not None else None
            self._add_private([])
            if is_onion:
                self._publish(key)
            self._host_problem = None
        except HermitError as exc:
            self._host_problem = exc.user_message

    def _publish(self, key: str | None) -> None:
        """Offer the listener as an onion service. Without a key, it gets a new address."""
        private, interface = self._config.private, self._private_interface
        assert private is not None and self._tor is not None and self._member is not None
        assert isinstance(interface, ProtectedServerInterface)
        service = OnionService(interface.local_port, private.port, key, self._member.save_onion_key)
        self._service = service
        self._tor.set_service(service)
        threading.Thread(
            target=self._test_own_address, args=(service,), name="hermit-onion-test", daemon=True
        ).start()

    def _test_own_address(self, service: OnionService) -> None:
        """Connect to the own address through Tor. Only this shows that others can do it too."""
        attempt = 0
        while not self._stopping.is_set() and self._service is service:
            status = service.status
            if status.state is not OnionState.PUBLISHED or status.is_reachable:
                self._stopping.wait(2.0)
                attempt = attempt if status.is_reachable else 0
                continue
            self._stopping.wait(_SELF_TEST_PAUSES[min(attempt, len(_SELF_TEST_PAUSES) - 1)])
            attempt += 1
            try:
                assert status.address is not None
                self._connector.open(status.address, status.port, self._stopping.is_set).close()
            except (NetworkError, OSError) as exc:
                log.info("The own onion address was not reached: %s", exc)
            else:
                service.confirmed_reachable()
                log.info("The own onion address is reachable through Tor")

    def set_hosting(self, enabled: bool) -> None:
        """Start or stop to host while the network runs."""
        private = self._config.private
        if private is None or not private.is_host or private.hosting_enabled == enabled:
            return
        self._config = replace(self._config, private=replace(private, hosting_enabled=enabled))
        log.info("Hosting is switched %s", "on" if enabled else "off")
        if enabled:
            self._try_to_host()
            return
        self._host_problem = None
        if self._tor is not None:
            self._tor.set_service(None)
        self._service = None
        if self._membership is not None:
            self._membership.close()
            self._membership = None
        interface, self._private_interface = self._private_interface, None
        if isinstance(interface, ProtectedServerInterface):
            interface.disconnect_all()
            interface.detach()
            interface.server.server_close()
            RNS.Transport.remove_interface(interface)

    def replace_onion_address(self) -> None:
        """Let Tor create another key. Nobody can use the old address any more."""
        if self._service is not None:
            log.info("The onion address is replaced")
            self._publish(None)
            # Tor only refuses new connections. Those through the old address would stay open.
            if isinstance(self._private_interface, ProtectedServerInterface):
                self._private_interface.disconnect_all()

    def change_host_password(self, password: str) -> None:
        """Every member has to connect again, and gets the new password by doing so."""
        interface = self._private_interface
        self._change_password(password)
        if isinstance(interface, ProtectedServerInterface):
            interface.disconnect_all()

    def disconnect_member(self, address: str) -> None:
        interface = self._private_interface
        if isinstance(interface, ProtectedServerInterface):
            interface.disconnect(address)

    def onion_status(self) -> OnionStatus:
        private = self._config.private
        if private is None or private.connection is not ConnectionType.ONION_HOST:
            return OnionStatus()
        if not private.hosting_enabled:
            return OnionStatus(address=private.host or None, port=private.port)
        if self._service is None:
            state = OnionState.FAILED if self._host_problem else OnionState.STARTING_SERVER
            return OnionStatus(state, private.host or None, private.port, False, self._host_problem)
        status = self._service.status
        return replace(status, address=status.address or private.host or None)

    def membership(self) -> Membership:
        if self._config.mode is not NetworkMode.PRIVATE:
            return Membership.NOT_USED
        if self._membership is None or self._config.private is None:
            return Membership.UNKNOWN
        if self._config.private.is_host:
            return Membership.VERIFIED if self.host_status().members else Membership.UNKNOWN
        connected = self.lan_status().peers > 0 or self.tcp_status().state is TcpState.CONNECTED
        return self._membership.poll(connected=connected)

    def host_status(self) -> HostStatus:
        private = self._config.private
        if private is None or not private.is_host:
            return HostStatus()
        endpoint = private.endpoint
        if private.connection is ConnectionType.ONION_HOST:
            address = self.onion_status().address
            endpoint = f"{address}:{private.port}" if address else None
        interface = self._private_interface
        if interface is None or not interface.online:
            return HostStatus(
                enabled=private.hosting_enabled, endpoint=endpoint, problem=self._host_problem
            )
        clients = [client for client in list(interface.spawned_interfaces) if client.online]
        # RNS 1.6 nodes introduce themselves on every new connection. The flag is only set if
        # the access code of that packet was valid.
        members = sum(1 for client in clients if client.synthesis_received)
        rejected = interface.refused + sum(
            1 for client in clients if client.ifac_violations and not client.synthesis_received
        )
        return HostStatus(True, True, endpoint, len(clients), members, rejected)

    # --- State ------------------------------------------------------------------------------------

    def lan_status(self) -> LanStatus:
        private = self._config.private
        if private is not None and private.connection is ConnectionType.LAN:
            interface = self._private_interface
        elif self._config.lan_enabled:
            interface = self._find(LAN_INTERFACE, AutoInterface)
        else:
            return LanStatus()
        if interface is None or not interface.online:
            return LanStatus(enabled=True, problem=self._lan_problem)
        peers = interface.peer_count
        # AutoInterface hears its own multicast announcements. Without that echo an adapter
        # is disconnected or filtered, whatever the "online" flag says.
        timed_out = dict(interface.timed_out_interfaces)
        silent = bool(timed_out) and all(
            timed_out.get(name, False) for name in list(interface.adopted_interfaces)
        )
        problem = None
        if peers == 0 and silent:
            if time.monotonic() - self._started_at > _MULTICAST_GRACE_SECONDS:
                problem = NO_MULTICAST
            return LanStatus(enabled=True, problem=problem)
        return LanStatus(enabled=True, active=True, peers=peers)

    def tcp_status(self) -> TcpStatus:
        private = self._config.private
        if private is not None and private.connection is ConnectionType.TCP_CLIENT:
            interface, endpoint = self._private_interface, private.endpoint
        elif self._config.tcp_enabled:
            interface = self._tor_interface or self._find(TCP_INTERFACE, TCPClientInterface)
            endpoint = self._config.endpoint
        else:
            return TcpStatus()
        if interface is None:
            return TcpStatus(TcpState.DISCONNECTED, endpoint)
        error = getattr(interface, "hermit_last_error", None)
        if interface.online:
            return TcpStatus(TcpState.CONNECTED, endpoint)
        if interface.never_connected and error is None:
            return TcpStatus(TcpState.CONNECTING, endpoint)
        return TcpStatus(TcpState.DISCONNECTED, endpoint, error or "The connection was lost.")

    def _select_lan_devices(self) -> list[str] | None:
        try:
            devices = find_lan_devices(self._config.lan_devices)
        except Exception:  # depends on OS network calls; TCP must still start
            log.exception("Network adapters could not be examined")
            self._lan_problem = LAN_FAILED
            return None
        if not devices.usable:
            self._lan_problem = PORT_IN_USE if devices.port_in_use else NO_ADAPTER
            log.warning("Local network is unavailable: %s", self._lan_problem)
            return None
        return devices.usable

    def _interface_failed(self) -> None:
        """Replacement for ``RNS.panic``: remember the failure and carry on."""
        log.error("Reticulum reported a fatal interface error")

    def _remove_failed_lan_interface(self) -> None:
        interface = self._find(LAN_INTERFACE, AutoInterface)
        if interface is not None and not interface.final_init_done:
            self._lan_problem = LAN_FAILED
            interface.detach()
            RNS.Transport.remove_interface(interface)

    def _find[T: Interface](self, name: str, kind: type[T]) -> T | None:
        if not self._running:
            return None
        for interface in list(RNS.Transport.interfaces):
            if type(interface) is kind and interface.name == name:
                return interface
        return None


def _everything_uses_tor() -> bool:
    """True if Reticulum only has interfaces whose data go through Tor."""
    for interface in list(RNS.Transport.interfaces):
        listener = getattr(interface, "parent_interface", None) or interface
        is_onion = isinstance(listener, ProtectedServerInterface) and (
            listener.bind_ip == "127.0.0.1"
        )
        uses_tor = isinstance(interface, OutboundInterface) and interface.uses_tor
        if not (is_onion or uses_tor):
            return False
    return True
