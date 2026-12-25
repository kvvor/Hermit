"""Selection of network adapters for Reticulum's AutoInterface.

AutoInterface opens one UDP listener per adapter. If a single one cannot be opened, the whole
interface fails. The usual reasons are another Reticulum program on the same computer and
disconnected adapters, which also cannot join multicast groups. Hermit therefore tries every
adapter first and passes on only those that work.
"""

import errno
import logging
import os
import socket
import struct
from dataclasses import dataclass

from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.util import netinfo

log = logging.getLogger(__name__)

#: Any link-local group works for the test. AutoInterface derives its own from the group name.
_TEST_GROUP = socket.inet_pton(socket.AF_INET6, "ff12::4845:524d")
_ADDRESS_IN_USE = {errno.EADDRINUSE, 10048}


@dataclass(frozen=True, slots=True)
class LanDevices:
    usable: list[str]
    #: Another program holds the Reticulum port on at least one adapter.
    port_in_use: bool


def find_lan_devices(allowed: tuple[str, ...] = ()) -> LanDevices:
    """Return the names of adapters on which local discovery can work.

    ``allowed`` optionally limits the search to adapters with these names, either as the
    system identifier or as the name shown by the operating system.
    """
    usable: list[str] = []
    port_in_use = False
    for name in netinfo.interfaces():
        if name in AutoInterface.ALL_IGNORE_IFS:
            continue
        if allowed and name not in allowed and _nice_name(name) not in allowed:
            continue
        address = _link_local_address(name)
        if address is None:
            continue
        try:
            _try_to_listen(name, address)
        except OSError as exc:
            in_use = exc.errno in _ADDRESS_IN_USE
            port_in_use |= in_use
            reason = "port in use" if in_use else exc.strerror
            log.info("Adapter %s is not used for local discovery: %s", _nice_name(name), reason)
        else:
            usable.append(name)
    return LanDevices(usable, port_in_use)


def _nice_name(name: str) -> str:
    return netinfo.interface_name_to_nice_name(name) or name


def _link_local_address(name: str) -> str | None:
    for entry in netinfo.ifaddresses(name).get(netinfo.AF_INET6, []):
        address = entry.get("addr", "")
        if address.startswith("fe80:"):
            return address.split("%")[0]
    return None


def _try_to_listen(name: str, address: str) -> None:
    """Do what AutoInterface needs to do on this adapter, then undo it again."""
    if os.name == "nt":
        index = netinfo.interface_names_to_indexes()[name]
    else:
        index = socket.if_nametoindex(name)
    target = socket.getaddrinfo(
        f"{address}%{index}", AutoInterface.DEFAULT_DATA_PORT, socket.AF_INET6, socket.SOCK_DGRAM
    )[0][4]
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
        probe.bind(target)
        probe.setsockopt(
            socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, _TEST_GROUP + struct.pack("I", index)
        )
