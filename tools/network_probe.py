"""Command-line test tool for real LXMF messaging.

It uses the same services as the desktop application: real identities, a real Reticulum
instance and the real message database of the selected data directory. Examples:

    python tools/network_probe.py --data-dir .hermit-a address
    python tools/network_probe.py --data-dir .hermit-a listen
    python tools/network_probe.py --data-dir .hermit-b send <ADDRESS> "Hello"

Private networks work the same way after they have been created or joined. The password is read
from the environment variable HERMIT_NETWORK_PASSWORD, because arguments are visible to others:

    python tools/network_probe.py --data-dir .hermit-a create-network Friends friends-1 \\
        --host 127.0.0.1:4242
    python tools/network_probe.py --data-dir .hermit-b join-network Friends friends-1 \\
        --connect 127.0.0.1:4242
"""

import argparse
import contextlib
import json
import logging
import os
import queue
import sys
import time
from dataclasses import replace

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core.errors import DuplicateContactError, HermitError, ValidationError
from hermit.core.events import (
    AddressAnnounced,
    Event,
    InvalidMessageRejected,
    MessageAdded,
    MessageUpdated,
    NetworkStatusChanged,
    QuarantineChanged,
)
from hermit.models.message import DeliveryStatus
from hermit.models.network import Membership, NetworkPhase, NetworkStatus
from hermit.models.network_profile import ConnectionType, NetworkMode
from hermit.network.network_config import NetworkConfig
from hermit.utils.logging_config import install_exception_hooks
from hermit.utils.validation import normalize_address, validate_host, validate_port

EXIT_OK, EXIT_NOT_DELIVERED, EXIT_ERROR = 0, 1, 2

_FINAL = (DeliveryStatus.DELIVERED, DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN)


class Output:
    """Prints events for people, or as JSON lines for automated tests."""

    def __init__(self, as_json: bool) -> None:
        self._as_json = as_json

    def __call__(self, event: str, line: str, /, **data: object) -> None:
        if self._as_json:
            print(json.dumps({"event": event, "time": time.time(), **data}), flush=True)
        else:
            print(f"[{time.strftime('%H:%M:%S')}] {line}", flush=True)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send and receive real LXMF messages with Hermit's networking services."
    )
    parser.add_argument("--data-dir", required=True, help="profile directory; created if missing")
    parser.add_argument("--name", default="Hermit probe", help="display name of a new profile")
    parser.add_argument("--tcp", metavar="HOST:PORT", help="connect to this Reticulum endpoint")
    parser.add_argument("--no-lan", action="store_true", help="do not use the local network")
    parser.add_argument(
        "--lan-device",
        action="append",
        default=[],
        metavar="NAME",
        help="use only this network adapter for the local network; can be repeated",
    )
    parser.add_argument(
        "--auto-announce",
        action="store_true",
        help="switch automatic announcements on for this profile",
    )
    parser.add_argument("--json", action="store_true", help="print events as JSON lines")
    parser.add_argument("--debug", action="store_true", help="write a detailed log")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("address", help="print the local LXMF address and exit")
    for name, option, text in (
        ("create-network", "--host", "host the network on this address and port"),
        ("join-network", "--connect", "connect to the host with this address and port"),
    ):
        network = commands.add_parser(name, help=f"{name.split('-')[0]} a private network")
        network.add_argument("network_name", help="name of the network on this computer")
        network.add_argument("network_id", help="network identifier, the same for all members")
        network.add_argument(
            option, dest="endpoint", metavar="HOST:PORT", help=f"{text}; without it: local network"
        )
    select = commands.add_parser("select", help="use another network profile from now on")
    select.add_argument("profile", help="id of the profile, or 'public'")
    prepare = commands.add_parser(
        "prepare", help="create the profile and its one-time proof of work, then exit"
    )
    prepare.add_argument("--timeout", type=float, default=600.0, help="seconds to wait")
    announce = commands.add_parser("announce", help="announce the local address and exit")
    announce.add_argument("--wait", type=float, default=30.0, help="seconds to wait for a network")
    listen = commands.add_parser("listen", help="receive messages until interrupted")
    listen.add_argument("--duration", type=float, help="stop after this many seconds")
    listen.add_argument("--count", type=int, help="stop after this many messages")
    listen.add_argument("--echo", action="store_true", help="answer every received message")
    send = commands.add_parser("send", help="send one message and report the real outcome")
    send.add_argument("address", help="LXMF address of the recipient")
    send.add_argument("text", help="message text")
    send.add_argument("--timeout", type=float, default=180.0, help="seconds to wait for a result")
    send.add_argument(
        "--wait-reply",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="after delivery, wait this long for an answer",
    )
    return parser.parse_args(argv)


def split_endpoint(text: str) -> tuple[str, str]:
    host, separator, port = text.rpartition(":")
    if not separator:
        raise ValidationError("Use the form HOST:PORT.")
    return host, port


def network_config(arguments: argparse.Namespace) -> NetworkConfig:
    config = NetworkConfig(
        lan_enabled=not arguments.no_lan, lan_devices=tuple(arguments.lan_device)
    )
    if arguments.tcp:
        host, port = split_endpoint(arguments.tcp)
        config = replace(
            config, tcp_enabled=True, tcp_host=validate_host(host), tcp_port=validate_port(port)
        )
    return config


class Probe:
    def __init__(self, arguments: argparse.Namespace, output: Output) -> None:
        self._arguments = arguments
        self._output = output
        self._events: queue.SimpleQueue[Event] = queue.SimpleQueue()
        self._app = HermitApplication(
            AppPaths.resolve(arguments.data_dir), debug=arguments.debug, log_to_file=True
        )

    def run(self) -> int:
        app, arguments = self._app, self._arguments
        install_exception_hooks()
        app.open()
        try:
            if app.needs_profile:
                app.create_profile(arguments.name)
            address = app.profile.lxmf_address
            self._output("address", f"Local LXMF address: {address}", address=address)
            if arguments.command == "address":
                return EXIT_OK
            if arguments.command in ("create-network", "join-network", "select"):
                return self._change_profile()
            if arguments.auto_announce:
                app.update_settings(auto_announce=True)
            app.events.subscribe(self._events.put)
            is_public = app.network_profile.mode is NetworkMode.PUBLIC
            app.start(network_config(arguments) if is_public else None)
            self._report(NetworkStatusChanged(app.network_status))
            return getattr(self, f"_{arguments.command}")()
        finally:
            app.close()
            self._output("closed", "Closed")

    # --- Commands -----------------------------------------------------------------------------

    def _change_profile(self) -> int:
        arguments, profiles = self._arguments, self._app.profiles
        if arguments.command == "select":
            profile = profiles.select(arguments.profile)
        else:
            is_new = arguments.command == "create-network"
            host, port = split_endpoint(arguments.endpoint) if arguments.endpoint else ("", 0)
            tcp = ConnectionType.TCP_HOST if is_new else ConnectionType.TCP_CLIENT
            values = {
                "name": arguments.network_name,
                "network_id": arguments.network_id,
                "password": os.environ.get("HERMIT_NETWORK_PASSWORD", ""),
                "connection": tcp if arguments.endpoint else ConnectionType.LAN,
                "user_name": arguments.name,
                "host": host,
                "port": port,
            }
            if is_new:  # The option --host is the explicit decision to start a listener.
                profile = profiles.create_private(**values, hosting_enabled=bool(host))
            else:
                profile = profiles.join_private(**values)
            profiles.select(profile.id)
        self._output(
            "profile", f"Selected profile: {profile.display_name} ({profile.id})", id=profile.id
        )
        return EXIT_OK

    def _prepare(self) -> int:
        deadline = time.monotonic() + self._arguments.timeout
        while not self._app.network_status.address_ready:
            if time.monotonic() > deadline:
                self._output("error", "The address was not ready in time", message="timeout")
                return EXIT_ERROR
            self._next_event(0.5)
        self._output("ready", "The local address is ready")
        return EXIT_OK

    def _announce(self) -> int:
        deadline = time.monotonic() + self._arguments.wait
        while True:
            status = self._app.network_status
            if status.has_evidence_of_peers and status.address_ready:
                break
            if time.monotonic() > deadline:
                reason = "address not ready" if status.has_neighbours else "nobody connected"
                self._output("error", f"Not announced: {reason}", message=reason)
                return EXIT_ERROR
            self._next_event(0.5)
        self._app.announce()
        self._next_event(1.0)
        time.sleep(1.0)  # Let the packet leave before the interfaces are closed.
        return EXIT_OK

    def _listen(self) -> int:
        duration = self._arguments.duration
        deadline = time.monotonic() + duration if duration else None
        received = 0
        self._output("listening", "Waiting for messages. Press Ctrl+C to stop.")
        while deadline is None or time.monotonic() < deadline:
            event = self._next_event(0.5)
            if not self._is_incoming(event):
                continue
            received += 1
            is_last = received == self._arguments.count
            if self._arguments.echo:
                peer = event.message.peer_address
                self._accept(peer)
                reply = self._app.messaging.send(peer, f"echo: {event.message.content}")
                if is_last:
                    self._wait_for_result(reply.id, 30.0)
            if is_last:
                break
        return EXIT_OK

    def _send(self) -> int:
        address = normalize_address(self._arguments.address)
        self._accept(address)
        message = self._app.messaging.send(address, self._arguments.text)
        status = self._wait_for_result(message.id, self._arguments.timeout)
        if status is not DeliveryStatus.DELIVERED:
            return EXIT_NOT_DELIVERED
        deadline = time.monotonic() + self._arguments.wait_reply
        while time.monotonic() < deadline:
            event = self._next_event(0.5)
            if self._is_incoming(event) and event.message.peer_address == address:
                break
        return EXIT_OK

    # --- Helpers --------------------------------------------------------------------------------

    def _accept(self, address: str) -> None:
        with contextlib.suppress(DuplicateContactError):
            self._app.contacts.add(f"Peer {address[:6]}", address)

    def _wait_for_result(self, message_id: int, timeout: float) -> DeliveryStatus | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            event = self._next_event(0.5)
            if (
                isinstance(event, MessageUpdated)
                and event.message.id == message_id
                and event.message.delivery_status in _FINAL
            ):
                return event.message.delivery_status
        self._output("error", "No result within the time limit", message="timeout")
        return None

    @staticmethod
    def _is_incoming(event: Event | None) -> bool:
        return isinstance(event, MessageAdded) and not event.message.is_outgoing

    def _next_event(self, timeout: float) -> Event | None:
        try:
            event = self._events.get(timeout=timeout)
        except queue.Empty:
            return None
        self._report(event)
        return event

    def _report(self, event: Event) -> None:
        match event:
            case MessageAdded(message) if not message.is_outgoing:
                self._output(
                    "received",
                    f"Message from {message.peer_address}: {message.content}",
                    peer=message.peer_address,
                    text=message.content,
                    note=message.error_message,
                    protocol_id=message.protocol_message_id,
                )
            case MessageUpdated(message):
                reason = f" ({message.error_message})" if message.error_message else ""
                self._output(
                    "status",
                    f"Message {message.id}: {message.delivery_status}{reason}",
                    id=message.id,
                    status=message.delivery_status,
                    reason=message.error_message,
                    protocol_id=message.protocol_message_id,
                )
            case NetworkStatusChanged(status):
                self._output(
                    "network",
                    f"Network: {describe(status)}",
                    phase=status.phase,
                    lan_active=status.lan.active,
                    lan_peers=status.lan.peers,
                    lan_problem=status.lan.problem,
                    tcp=status.tcp.state,
                    tcp_error=status.tcp.last_error,
                    error=status.error,
                    address_ready=status.address_ready,
                    mode=status.mode,
                    membership=status.membership,
                    listening=status.host.listening,
                    clients=status.host.clients,
                    members=status.host.members,
                    rejected=status.host.rejected,
                    host_problem=status.host.problem,
                )
            case AddressAnnounced():
                self._output("announced", "Local address announced")
            case QuarantineChanged(count):
                self._output("quarantine", f"Unverified messages held back: {count}", count=count)
            case InvalidMessageRejected():
                self._output("invalid", "A message with an invalid signature was discarded")


def describe(status: NetworkStatus) -> str:
    if status.phase is not NetworkPhase.RUNNING:
        return f"{status.phase}{': ' + status.error if status.error else ''}"
    parts = []
    if status.lan.enabled:
        state = f"active, {status.lan.peers} peers" if status.lan.active else "not active"
        parts.append(f"local network {state}")
        if status.lan.problem:
            parts.append(status.lan.problem)
    if status.tcp.endpoint:
        parts.append(f"TCP {status.tcp.endpoint} {status.tcp.state}")
        if status.tcp.last_error:
            parts.append(status.tcp.last_error)
    if status.host.enabled:
        parts.append(
            f"hosting on {status.host.endpoint}, {status.host.clients} connections, "
            f"{status.host.members} members"
            if status.host.listening
            else f"not hosting: {status.host.problem}"
        )
    if status.membership is not Membership.NOT_USED:
        parts.append(f"membership {status.membership}")
    if not status.address_ready:
        parts.append("preparing the local address (once)")
    return "; ".join(parts) or "no interface enabled"


def main(argv: list[str] | None = None) -> int:
    # Message text may contain characters that the Windows console code page lacks.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    arguments = parse_arguments(argv)
    output = Output(arguments.json)
    try:
        return Probe(arguments, output).run()
    except HermitError as exc:
        output("error", f"Error: {exc.user_message}", message=exc.user_message)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_OK
    except Exception as exc:
        logging.getLogger("hermit.probe").exception("The probe failed")
        output("error", f"Unexpected error: {exc!r}. See the log file.", message=repr(exc))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
