"""Addresses on which this computer can host a private network."""

import ipaddress
import logging
import socket

from RNS.Interfaces.util import netinfo

from hermit.models.network import ListenAddress

log = logging.getLogger(__name__)


def listen_addresses() -> list[ListenAddress]:
    """Return the usable addresses of all adapters, the one of the main connection first.

    An adapter with an IPv4 address is listed with that one only. IPv6 addresses often change.
    """
    found: list[ListenAddress] = []
    try:
        for name in netinfo.interfaces():
            addresses = netinfo.ifaddresses(name)
            usable = _usable(addresses.get(netinfo.AF_INET, [])) or _usable(
                addresses.get(netinfo.AF_INET6, [])
            )
            adapter = netinfo.interface_name_to_nice_name(name) or name
            found += [ListenAddress(address, adapter) for address in usable]
    except Exception:  # Depends on system calls. The address can still be typed.
        log.exception("Network adapters could not be listed")
    main = _main_address()
    return sorted(
        found,
        key=lambda entry: (
            entry.address != main,
            not ipaddress.ip_address(entry.address).is_private,
        ),
    )


def _main_address() -> str | None:
    """Return the address that this computer uses for other networks."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # Only looks up the route. Connecting a UDP socket sends nothing. The address is
            # reserved for documentation and does not exist.
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return None


def _usable(entries: list[dict[str, str]]) -> list[str]:
    result = []
    for entry in entries:
        try:
            address = ipaddress.ip_address(entry.get("addr", "").split("%")[0])
        except ValueError:
            continue
        is_tunnel = address.version == 6 and address.teredo is not None
        if not (
            address.is_loopback or address.is_link_local or address.is_unspecified or is_tunnel
        ):
            result.append(str(address))
    return result
