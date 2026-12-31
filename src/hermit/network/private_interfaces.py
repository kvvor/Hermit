"""The one protected interface of a private network.

Protection comes from Reticulum itself, with Interface Access Codes (IFAC): every packet carries
a code that only somebody with the network identifier and the password can create, and packets
without a valid code are dropped before they are processed.

The interface is added with ``Reticulum._add_interface``, which RNS uses itself for interfaces
that it discovers while running. This way the password stays in memory. The alternative would be
the configuration file, where RNS expects it as readable text.
"""

import errno
import logging
import socket
import threading
from collections.abc import Callable
from typing import Any

import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.Interface import Interface
from RNS.Interfaces.TCPInterface import TCPServerInterface

from hermit.core.errors import NetworkError
from hermit.models.network_profile import AccessMode, ConnectionType
from hermit.network.connector import Connector
from hermit.network.gate import HostGate
from hermit.network.network_config import PRIVATE_INTERFACE, PrivateNetwork
from hermit.network.outbound_interface import OpenConnection, OutboundInterface

log = logging.getLogger(__name__)

_IN_USE = {errno.EADDRINUSE, 10048}
#: Windows also reports a port that belongs to another program or is reserved this way.
_DENIED = {errno.EACCES, 10013}
_NOT_AVAILABLE = {errno.EADDRNOTAVAIL, 10049}

NOT_PROTECTED = (
    "The private network was stopped, because its interface is not protected. Hermit has not "
    "connected to any other network."
)


class ProtectedServerInterface(TCPServerInterface):
    """The listener of a hosted network.

    It refuses connections until the access code is set. RNS already listens when the interface
    object is created, but sets the access code a moment later. A connection in between would
    stay unprotected for as long as it is open.

    With a gate it only passes on connections of members.
    """

    def __init__(self, owner: object, host: str, port: int, gate: HostGate | None) -> None:
        self._gate = gate
        self._lock = threading.Lock()
        self._members: dict[str, socket.socket] = {}
        #: Connections that the gate has not let in.
        self.refused = 0
        options = {"name": PRIVATE_INTERFACE, "listen_ip": host, "listen_port": port}
        super().__init__(owner, options)

    @property
    def local_port(self) -> int:
        """The port on which this computer really listens."""
        return self.server.server_address[1]

    def incoming_connection(self, handler: Any) -> None:
        """Called by RNS on a separate thread for every connection."""
        if self.ifac_identity is None:
            log.warning("Refused a connection that came before the listener was protected")
            return
        if self._gate is None:
            super().incoming_connection(handler)
            return
        visitor = self._gate.check(handler.request)
        if visitor is None:
            self.refused += 1
            return
        with self._lock:
            previous = self._members.get(visitor.address)
            self._members[visitor.address] = handler.request
        if previous is not None:
            _hang_up(previous)  # Left over from a connection that was lost.
        try:
            # The member may have been removed since the check.
            if self._gate.is_member(visitor):
                super().incoming_connection(handler)
        finally:
            with self._lock:
                if self._members.get(visitor.address) is handler.request:
                    del self._members[visitor.address]

    def disconnect(self, address: str) -> None:
        """Close the connection of one member."""
        with self._lock:
            connection = self._members.get(address)
        if connection is not None:
            _hang_up(connection)

    def disconnect_all(self) -> None:
        for client in list(self.spawned_interfaces):
            client.detach()


def _hang_up(connection: socket.socket) -> None:
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError as exc:
        log.debug("The connection was already closed: %s", exc.strerror)


def add_private_interface(
    network: PrivateNetwork,
    lan_devices: list[str],
    connector: Connector,
    gate: HostGate | None = None,
    opener: OpenConnection | None = None,
) -> Interface:
    """Create the interface of a private network and add it to the running Reticulum instance.

    Raises ``NetworkError`` if that fails. No other interface is ever used instead.
    """
    if not network.network_id or not network.password:
        raise NetworkError(NOT_PROTECTED)
    if network.is_host and network.access is AccessMode.MEMBERS and gate is None:
        raise NetworkError(NOT_PROTECTED)
    if network.connection is ConnectionType.TCP_HOST:
        check_listen_address(network.host, network.port)
    interface = None
    try:
        interface = _create(network, lan_devices, connector, gate, opener)
        RNS.Reticulum.get_instance()._add_interface(
            interface,
            ifac_netname=network.network_id,
            ifac_netkey=network.password,
            # Members ask the host for each other's addresses. RNS otherwise ignores requests
            # for addresses that were never announced.
            recursive_prs=network.is_host,
        )
        if not is_protected(interface):
            raise NetworkError(NOT_PROTECTED)
    except Exception as exc:
        if interface is not None:
            interface.detach()
            RNS.Transport.remove_interface(interface)
        if isinstance(exc, NetworkError):
            raise
        log.error("The interface of the private network failed: %s", type(exc).__name__)
        raise NetworkError("The interface of the private network could not be started.") from exc
    return interface


def _create(
    network: PrivateNetwork,
    lan_devices: list[str],
    connector: Connector,
    gate: HostGate | None,
    opener: OpenConnection | None,
) -> Interface:
    policy = connector.policy
    if network.connection is ConnectionType.LAN:
        policy.authorize_lan()
        # Nodes only look for others with the same group, so other networks stay apart. This is
        # no protection. Everybody on the local network can see that such a group exists.
        options = {
            "name": PRIVATE_INTERFACE,
            "group_id": network.network_id,
            "devices": lan_devices,
        }
        return AutoInterface(RNS.Transport, options)
    if network.connection is ConnectionType.ONION_HOST:
        # Only Tor connects to this port, so nobody outside of this computer can reach it. The
        # system chooses a free one, and several networks never get into each other's way.
        return ProtectedServerInterface(RNS.Transport, "127.0.0.1", 0, gate)
    if network.connection is ConnectionType.TCP_HOST:
        policy.authorize_listening(network.host)
        return ProtectedServerInterface(RNS.Transport, network.host, network.port, gate)
    if opener is None:

        def opener(is_cancelled: Callable[[], bool]) -> socket.socket:
            return connector.open(network.host, network.port, is_cancelled)

    return OutboundInterface(
        RNS.Transport,
        PRIVATE_INTERFACE,
        network.host,
        network.port,
        opener,
        uses_tor=connector.tor is not None,
    )


def set_access_code(interface: Interface, network_id: str, password: str) -> None:
    """Change the password of a running interface, with the same calculation as in RNS."""
    origin = RNS.Identity.full_hash(
        RNS.Identity.full_hash(network_id.encode("utf-8"))
        + RNS.Identity.full_hash(password.encode("utf-8"))
    )
    key = RNS.Cryptography.hkdf(
        length=64, derive_from=origin, salt=RNS.Reticulum.IFAC_SALT, context=None
    )
    identity = RNS.Identity.from_bytes(key)
    interface.ifac_netname, interface.ifac_netkey = network_id, password
    interface.ifac_key, interface.ifac_identity = key, identity
    interface.ifac_signature = identity.sign(RNS.Identity.full_hash(key))


def is_protected(interface: Interface) -> bool:
    return interface.ifac_identity is not None and bool(interface.ifac_key)


def everything_is_protected() -> bool:
    """True if Reticulum has no interface that would accept or send unprotected packets."""
    return all(is_protected(interface) for interface in list(RNS.Transport.interfaces))


def check_listen_address(host: str, port: int) -> None:
    """Explain why the listener cannot be started, before RNS tries it.

    RNS allows address reuse. Windows then lets two programs listen on the same port, and nobody
    can say which one gets a connection.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                # Other systems reserve a port for about a minute after its connections were closed,
                # and a host could not start again. With this option they only refuse it if another
                # program listens on it, exactly like the listener of RNS.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
    except OSError as exc:
        log.warning("Hosting is not possible: %s", exc.strerror)
        if exc.errno in _NOT_AVAILABLE:
            reason = (
                f"The address {host} does not belong to this computer right now. If it is the "
                "address of a VPN, connect the VPN first."
            )
        elif exc.errno in _IN_USE | _DENIED:
            reason = f"Port {port} is already used by another program. Choose another port."
        else:
            reason = f"This computer cannot listen on {host}, port {port}."
        raise NetworkError(reason) from exc
