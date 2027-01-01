"""Finds out whether the other side of a private network really has the same access data.

An open TCP connection proves nothing: a host with another password also accepts it and then
silently drops every packet. Hermit therefore asks for a proof, using only what Reticulum offers:

* The access code of an interface contains a Reticulum identity that is derived from the network
  identifier and the password. All members have it, and nobody else.
* The host, or every member on a local network, offers the destination ``hermit.network`` of
  this identity. It is never announced.
* The other side opens a link to it. Reticulum only accepts a link if the answer is signed with
  that identity, so the answer proves the possession of the access data. The password itself is
  never sent.

The proof only says "a member of this network". Whoever has the password can give it.
"""

import logging
import threading
import time

import RNS
from RNS.Interfaces.Interface import Interface

from hermit.models.network import Membership

log = logging.getLogger(__name__)

ASPECTS = ("hermit", "network")
REQUEST_PATH = "/hermit/network"
PROTOCOL_VERSION = 1

#: Seconds until an unanswered check counts as failed. A healthy one takes milliseconds.
CHECK_TIMEOUT = 10.0
#: Pauses after failed checks. The last one is repeated.
RETRY_PAUSES = (2.0, 10.0, 20.0, 40.0, 60.0)
#: A successful check is repeated, because members on a local network come and go.
REFRESH_INTERVAL = 600.0


class MembershipCheck:
    """Used by one thread, except for the callbacks of Reticulum."""

    def __init__(self, interface: Interface, *, answers: bool, asks: bool) -> None:
        self._interface = interface
        self._asks = asks
        self._lock = threading.Lock()
        self._link: RNS.Link | None = None
        self._started_at = 0.0
        self._was_connected = False
        self._verified = False
        self._failures = 0
        self._next_check = 0.0
        self._destination: RNS.Destination | None = None
        if answers:
            destination = self._destination = RNS.Destination(
                interface.ifac_identity, RNS.Destination.IN, RNS.Destination.SINGLE, *ASPECTS
            )
            # Whoever reaches this point has already sent packets with a valid access code.
            destination.register_request_handler(
                REQUEST_PATH, _answer, allow=RNS.Destination.ALLOW_ALL
            )

    def poll(self, *, connected: bool, now: float | None = None) -> Membership:
        """Continue the check and return what is known. ``connected`` means a neighbour exists."""
        now = time.monotonic() if now is None else now
        if not connected:
            self._was_connected = False
            self._reset()
            return Membership.UNKNOWN
        if not self._was_connected:
            self._was_connected = True
            self._reset()
        # RNS 1.6 nodes introduce themselves on a new TCP connection. That packet is only looked
        # at if its access code is valid, and it is forgotten when the connection is lost. It
        # also is a proof, and the only one if the host does not use Hermit.
        if getattr(self._interface, "synthesis_received", False):
            return Membership.VERIFIED
        if self._asks:
            self._continue(now)
        with self._lock:
            if self._verified:
                return Membership.VERIFIED
            return Membership.NOT_VERIFIED if self._failures else Membership.UNKNOWN

    def close(self) -> None:
        """Stop answering, because the access data of the network change."""
        self._reset()
        if self._destination is not None:
            RNS.Transport.deregister_destination(self._destination)

    def _continue(self, now: float) -> None:
        with self._lock:
            link = self._link
            timed_out = link is not None and now - self._started_at >= CHECK_TIMEOUT
            if timed_out:
                self._link = None
                self._verified = False
                pause = RETRY_PAUSES[min(self._failures, len(RETRY_PAUSES) - 1)]
                self._failures += 1
                self._next_check = now + pause
            due = link is None and now >= self._next_check
        if timed_out:
            log.info("The private network could not be verified")
            close_link(link)
        elif due:
            self._start(now)

    def _start(self, now: float) -> None:
        destination = RNS.Destination(
            self._interface.ifac_identity, RNS.Destination.OUT, RNS.Destination.SINGLE, *ASPECTS
        )
        # Without a known path Reticulum sends the request to the direct neighbours only.
        link = RNS.Link(destination)
        with self._lock:
            self._link, self._started_at = link, now
        link.set_link_established_callback(self._ask)

    def _ask(self, link: RNS.Link) -> None:
        link.request(
            REQUEST_PATH,
            None,
            response_callback=lambda receipt: self._on_response(link, receipt.response),
            timeout=CHECK_TIMEOUT,
        )

    def _on_response(self, link: RNS.Link, response: object) -> None:
        if isinstance(response, dict) and response.get("v") == PROTOCOL_VERSION:
            with self._lock:
                if link is self._link:  # Otherwise it belongs to an earlier connection.
                    if not self._verified:
                        log.info("The private network is verified")
                    self._link, self._verified, self._failures = None, True, 0
                    self._next_check = time.monotonic() + REFRESH_INTERVAL
        close_link(link)

    def _reset(self) -> None:
        with self._lock:
            link, self._link = self._link, None
            self._verified = False
            self._failures = 0
            self._next_check = 0.0
        if link is not None:
            close_link(link)


def _answer(path, data, request_id, link_id, remote_identity, requested_at) -> dict[str, int]:
    return {"v": PROTOCOL_VERSION}


def close_link(link: RNS.Link) -> None:
    try:
        link.teardown()
    except Exception as exc:  # noqa: BLE001 - the link may already be closed by its other side
        log.debug("A link could not be closed: %s", type(exc).__name__)
