"""What a profile may do, and that nothing gets around it."""

import json
import subprocess
import sys

import pytest

from hermit.config.settings import Settings
from hermit.core.errors import BlockedError, ValidationError
from hermit.core.network_policy import NetworkPolicy, check_endpoint, is_this_computer
from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    Transport,
)
from hermit.network.network_config import NetworkConfig, render_reticulum_config

ONION = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion"
SETTINGS = Settings(lan_enabled=True, tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)


def profile(mode, connection=None, transport=Transport.DIRECT, **values) -> NetworkProfile:
    network_id = "friends" if mode is NetworkMode.PRIVATE else None
    return NetworkProfile(
        "x", "x", mode, connection=connection, transport=transport, network_id=network_id, **values
    )


@pytest.mark.parametrize(
    ("chosen", "lan", "direct", "listening"),
    [
        (profile(NetworkMode.PUBLIC), True, True, False),
        (profile(NetworkMode.LOCAL_ONLY), True, False, False),
        (profile(NetworkMode.PRIVATE, ConnectionType.LAN), True, False, False),
        (profile(NetworkMode.PRIVATE, ConnectionType.TCP_CLIENT), False, True, False),
        (profile(NetworkMode.PRIVATE, ConnectionType.TCP_HOST), False, False, True),
        (profile(NetworkMode.PUBLIC, transport=Transport.TOR), False, False, False),
        (
            profile(NetworkMode.PRIVATE, ConnectionType.TCP_CLIENT, Transport.TOR),
            False, False, False,
        ),
        (
            profile(NetworkMode.PRIVATE, ConnectionType.ONION_HOST, Transport.TOR),
            False, False, False,
        ),
    ],
)  # fmt: skip
def test_every_profile_only_gets_what_it_needs(chosen, lan, direct, listening):
    policy = NetworkPolicy.for_profile(chosen)
    assert (policy.allows_lan, policy.allows_direct, policy.allows_listening) == (
        lan, direct, listening,
    )  # fmt: skip
    assert policy.kill_switch == (chosen.transport is Transport.TOR)


def test_tor_policy_blocks_everything_except_this_computer():
    policy = NetworkPolicy.for_profile(profile(NetworkMode.PUBLIC, transport=Transport.TOR))
    policy.authorize_connection("127.0.0.1")
    policy.authorize_listening("127.0.0.1")
    policy.authorize_lookup("localhost")
    for forbidden in (
        lambda: policy.authorize_connection("192.0.2.1"),
        lambda: policy.authorize_connection("fe80::1%12"),
        lambda: policy.authorize_lookup("node.example.org"),
        lambda: policy.authorize_listening("0.0.0.0"),
        lambda: policy.authorize_listening("192.168.1.5"),
        policy.authorize_lan,
    ):
        with pytest.raises(BlockedError):
            forbidden()


def test_public_profile_with_tor_has_neither_local_network_nor_an_interface_of_reticulum():
    config = NetworkConfig.for_profile(
        profile(NetworkMode.PUBLIC, transport=Transport.TOR), SETTINGS, None
    )
    assert not config.lan_enabled and config.endpoint == "node.example.org:4242"
    text = render_reticulum_config(config, ["{ADAPTER}"])
    # Reticulum would connect directly to everything that is written into its file.
    assert "[[" not in text and "node.example.org" not in text
    assert "share_instance = No" in text


@pytest.mark.parametrize("host", ["192.168.1.4", "10.1.2.3", "127.0.0.1", "nas.local", "fe80::1"])
def test_tor_is_refused_for_addresses_that_it_cannot_reach(host):
    with pytest.raises(ValidationError, match="Tor cannot reach"):
        check_endpoint(Transport.TOR, host)
    check_endpoint(Transport.DIRECT, host)


def test_onion_address_needs_tor():
    check_endpoint(Transport.TOR, ONION)
    check_endpoint(Transport.TOR, "node.example.org")
    with pytest.raises(ValidationError, match="only be reached through Tor"):
        check_endpoint(Transport.DIRECT, ONION)


@pytest.mark.parametrize(
    ("host", "expected"),
    [("127.0.0.1", True), ("127.9.9.9", True), ("::1", True), ("localhost", True),
     ("0.0.0.0", False), ("::", False), ("127.0.0.1.example.org", False), ("", False)],
)  # fmt: skip
def test_this_computer(host, expected):
    assert is_this_computer(host) == expected


GUARDED = """
import json, socket, sys
from hermit.core.network_policy import NetworkPolicy
from hermit.models.network_profile import Transport
from hermit.network import guard

guard.activate(NetworkPolicy(allows_direct=True))
before = guard.is_active()
guard.activate(NetworkPolicy(Transport.TOR))
results = {"before": before}

def attempt(name, action):
    try:
        action()
        results[name] = "allowed"
    except OSError as exc:
        results[name] = type(exc).__name__

tcp = lambda: socket.socket()
udp = lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
attempt("tcp", lambda: tcp().connect(("192.0.2.1", 80)))
attempt("tcp_ex", lambda: tcp().connect_ex(("192.0.2.1", 80)))
attempt("create", lambda: socket.create_connection(("192.0.2.1", 80), 1))
attempt("tcp6", lambda: socket.socket(socket.AF_INET6).connect(("2001:db8::1", 80, 0, 0)))
attempt("udp", lambda: udp().sendto(b"x", ("192.0.2.1", 53)))
attempt("broadcast", lambda: udp().sendto(b"x", ("255.255.255.255", 53)))
attempt("listen", lambda: tcp().bind(("0.0.0.0", 0)))
attempt("listen_any", lambda: tcp().bind(("", 0)))
attempt("name", lambda: socket.getaddrinfo("leak-test.example.org", 80))
attempt("name_old", lambda: socket.gethostbyname("leak-test.example.org"))
attempt("name_bytes", lambda: socket.getaddrinfo(b"leak-test.example.org", 80))
attempt("reverse", lambda: socket.gethostbyaddr("192.0.2.1"))
attempt("reverse_new", lambda: socket.getnameinfo(("192.0.2.1", 80), 0))
attempt("full_name", lambda: socket.gethostbyaddr("leak-test.example.org"))
server = socket.create_server(("127.0.0.1", 0))
attempt("local", lambda: socket.create_connection(server.getsockname(), 1))
attempt("local_name", lambda: socket.getaddrinfo("localhost", 80))

import RNS
from RNS.Interfaces.TCPInterface import TCPClientInterface
interface = object.__new__(TCPClientInterface)
interface.name, interface.target_ip, interface.target_port = "x", "192.0.2.1", 80
attempt("reticulum", lambda: interface.connect(initial=False))
results["blocked"] = guard.blocked_operations()
print(json.dumps(results))
"""


def test_kill_switch_stops_every_library_of_the_process():
    """In a separate process, because an audit hook cannot be removed again."""
    output = subprocess.run(
        [sys.executable, "-c", GUARDED], capture_output=True, text=True, check=True, timeout=60
    ).stdout
    results = json.loads(output.splitlines()[-1])
    assert results.pop("before") is False  # A direct profile is not affected.
    assert results.pop("local") == results.pop("local_name") == "allowed"
    assert results.pop("blocked") == len(results)
    assert set(results.values()) == {"BlockedError"}, results
