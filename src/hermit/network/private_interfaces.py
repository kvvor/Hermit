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

import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.Interface import Interface
from RNS.Interfaces.TCPInterface import TCPClientInterface, TCPServerInterface

from hermit.core.errors import NetworkError
from hermit.models.network_profile import ConnectionType
from hermit.network.network_config import PRIVATE_INTERFACE, PrivateNetwork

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
    """Refuses connections until the access code is set.

    RNS already listens when the interface object is created, but sets the access code a moment
    later. A connection in between would stay unprotected for as long as it is open.
    """

    def incoming_connection(self, handler: object) -> None:
        if self.ifac_identity is None:
            log.warning("Refused a connection that came before the listener was protected")
            return
        super().incoming_connection(handler)


def add_private_interface(network: PrivateNetwork, lan_devices: list[str]) -> Interface:
    """Create the interface of a private network and add it to the running Reticulum instance.

    Raises ``NetworkError`` if that fails. No other interface is ever used instead.
    """
    if not network.network_id or not network.password:
        raise NetworkError(NOT_PROTECTED)
    if network.is_host:
        check_listen_address(network.host, network.port)
    interface = None
    try:
        interface = _create(network, lan_devices)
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


def _create(network: PrivateNetwork, lan_devices: list[str]) -> Interface:
    options: dict[str, object] = {"name": PRIVATE_INTERFACE}
    if network.connection is ConnectionType.LAN:
        # Nodes only look for others with the same group, so other networks stay apart. This is
        # no protection. Everybody on the local network can see that such a group exists.
        options |= {"group_id": network.network_id, "devices": lan_devices}
        return AutoInterface(RNS.Transport, options)
    if network.is_host:
        options |= {"listen_ip": network.host, "listen_port": network.port}
        return ProtectedServerInterface(RNS.Transport, options)
    options |= {"target_host": network.host, "target_port": network.port}
    return TCPClientInterface(RNS.Transport, options)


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
