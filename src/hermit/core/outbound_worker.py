"""Path discovery and submission of outgoing messages.

One thread runs a small state machine for every message that is on its way:

    PENDING -> DISCOVERING -> SENDING -> DELIVERED | FAILED | UNKNOWN

Nothing here blocks while waiting for the network. The thread sleeps on its inbox and wakes
up for new messages, delivery results and announcements, or on a slow poll while a path is
being discovered.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from hermit.core.errors import HermitError
from hermit.core.events import Event, MessageUpdated
from hermit.core.transport import MessageTransport
from hermit.models.message import DeliveryOutcome, DeliveryStatus, Message
from hermit.storage.repositories import MessageRepository

log = logging.getLogger(__name__)

NO_NETWORK = "There is no network connection. Check the network settings and try again."
NO_IDENTITY = (
    "Could not resolve the recipient identity. The recipient may be offline, not connected to "
    "the same Reticulum network, or may not have announced the address yet."
)
NO_ROUTE = "No route to the recipient was found. They may be offline."
NOT_REACHED = "The recipient could not be reached. They may be offline."
REJECTED = "The recipient refused the message."
UNCONFIRMED = "The message was transmitted, but no delivery confirmation was received."
INTERNAL_ERROR = "The message could not be sent because of an unexpected error."


@dataclass(frozen=True, slots=True)
class OutboundTimings:
    """Limits in seconds. Tests use shorter ones."""

    #: How long a message waits for any network interface.
    network_timeout: float = 45.0
    #: How long path and identity discovery may take.
    discovery_timeout: float = 120.0
    #: Minimum time between two path requests for the same address.
    path_request_interval: float = 20.0
    poll_interval: float = 0.5


@dataclass(slots=True)
class _Job:
    message: Message
    attempt: int
    enqueued_at: float
    discovery_started_at: float | None = None


@dataclass(frozen=True, slots=True)
class _Outcome:
    message_id: int
    attempt: int
    outcome: DeliveryOutcome


class _Wake:
    """Inbox item that only triggers another look at the waiting messages."""


class _Stop:
    """Inbox item that ends the thread."""


class OutboundWorker:
    def __init__(
        self,
        messages: MessageRepository,
        publish: Callable[[Event], None],
        timings: OutboundTimings | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._messages = messages
        self._publish = publish
        self._timings = timings or OutboundTimings()
        self._clock = clock
        self._transport: MessageTransport | None = None
        self._inbox: queue.SimpleQueue[Message | _Outcome | _Wake | _Stop] = queue.SimpleQueue()
        # The attributes below belong to the worker thread.
        self._waiting: dict[int, _Job] = {}
        self._attempts: dict[int, int] = {}
        self._path_requested_at: dict[str, float] = {}
        self._thread = threading.Thread(target=self._run, name="hermit-outbound", daemon=True)

    # --- Called from any thread -------------------------------------------------------------

    def attach(self, transport: MessageTransport) -> None:
        self._transport = transport
        self.wake()

    def detach(self) -> None:
        """Hand over no more messages. Results of submitted ones are still accepted."""
        self._transport = None

    def enqueue(self, message: Message) -> None:
        self._inbox.put(message)

    def wake(self) -> None:
        self._inbox.put(_Wake())

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Process everything already received, then end the thread."""
        self._inbox.put(_Stop())
        if self._thread.is_alive():
            self._thread.join(timeout)

    # --- Worker thread ------------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            timeout = self._timings.poll_interval if self._waiting else None
            try:
                item = self._inbox.get(timeout=timeout)
            except queue.Empty:
                item = _Wake()
            if isinstance(item, _Stop):
                return
            try:
                self.process(item)
            except Exception:  # one bad message must not stop all others
                log.exception("Outbound processing failed")

    def process(self, item: Message | _Outcome | _Wake | None = None) -> None:
        """Handle one inbox item and advance all waiting messages."""
        now = self._clock()
        if isinstance(item, Message):
            attempt = self._attempts.get(item.id, 0) + 1
            self._attempts[item.id] = attempt
            self._waiting[item.id] = _Job(item, attempt, now)
        elif isinstance(item, _Outcome):
            self._finish(item)
        for job in list(self._waiting.values()):
            self._advance(job, now)

    def _advance(self, job: _Job, now: float) -> None:
        transport = self._transport
        limits = self._timings
        if transport is None or not transport.network_available():
            if now - job.enqueued_at >= limits.network_timeout:
                self._give_up(job, NO_NETWORK)
            return

        address = job.message.peer_address
        route = transport.route_info(address)
        if route.identity_known and route.hops is not None:
            self._submit(job, transport)
            return

        if job.discovery_started_at is None:
            job.discovery_started_at = now
            self._set_status(job.message.id, DeliveryStatus.DISCOVERING)
        if now - job.discovery_started_at >= limits.discovery_timeout:
            self._give_up(job, NO_ROUTE if route.identity_known else NO_IDENTITY)
            return
        last_request = self._path_requested_at.get(address)
        if last_request is None or now - last_request >= limits.path_request_interval:
            self._path_requested_at[address] = now
            transport.request_path(address)

    def _submit(self, job: _Job, transport: MessageTransport) -> None:
        message = job.message
        del self._waiting[message.id]
        # Stored before the hand-over: if Hermit stops now, the result is uncertain, and the
        # next start must not claim that the message was never sent.
        self._set_status(message.id, DeliveryStatus.SENDING)

        def report(outcome: DeliveryOutcome) -> None:
            self._inbox.put(_Outcome(message.id, job.attempt, outcome))

        try:
            protocol_id = transport.submit(
                message.peer_address, message.content, message.created_at, report
            )
        except HermitError as exc:
            self._set_status(message.id, DeliveryStatus.FAILED, exc.user_message)
        except Exception:  # reported to the user as a failed message
            log.exception("Message %d could not be handed to LXMF", message.id)
            self._set_status(message.id, DeliveryStatus.FAILED, INTERNAL_ERROR)
        else:
            self._set_status(message.id, DeliveryStatus.SENDING, protocol_id=protocol_id)

    def _finish(self, result: _Outcome) -> None:
        if result.outcome is DeliveryOutcome.DELIVERED:
            # A proof is valid for every attempt, because all attempts are the same message.
            self._waiting.pop(result.message_id, None)
            self._set_status(result.message_id, DeliveryStatus.DELIVERED)
            return
        if self._attempts.get(result.message_id) != result.attempt:
            log.info("Ignored a late result of an earlier attempt")
            return
        if result.outcome is DeliveryOutcome.UNCONFIRMED:
            self._set_status(result.message_id, DeliveryStatus.UNKNOWN, UNCONFIRMED)
        else:
            reason = REJECTED if result.outcome is DeliveryOutcome.REJECTED else NOT_REACHED
            self._set_status(result.message_id, DeliveryStatus.FAILED, reason)

    def _give_up(self, job: _Job, reason: str) -> None:
        del self._waiting[job.message.id]
        self._set_status(job.message.id, DeliveryStatus.FAILED, reason)

    def _set_status(
        self,
        message_id: int,
        status: DeliveryStatus,
        error: str | None = None,
        protocol_id: str | None = None,
    ) -> None:
        updated = self._messages.set_status(message_id, status, error, protocol_id)
        if updated is not None:
            log.info("Message %d is now %s", message_id, status)
            self._publish(MessageUpdated(updated))
