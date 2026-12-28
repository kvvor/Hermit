"""Path discovery and submission of everything that is sent.

One thread runs a small state machine for every delivery to one recipient:

    PENDING -> DISCOVERING -> SENDING -> DELIVERED | FAILED | UNKNOWN

Nothing here blocks while waiting for the network. The thread sleeps on its inbox and wakes
up for new messages, delivery results and announcements, or on a slow poll while a path is
being discovered.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from hermit.core.capabilities import Capabilities
from hermit.core.errors import HermitError
from hermit.core.transport import MessageTransport
from hermit.models.message import DeliveryOutcome, DeliveryStatus, Reference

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
UNSUPPORTED = "The program of the recipient does not support this."

#: Called with the new status, the reason of a failure, and the LXMF id as soon as it exists.
type Report = Callable[[DeliveryStatus, str | None, str | None], None]


@dataclass(frozen=True, slots=True)
class OutboundTimings:
    """Limits in seconds. Tests use shorter ones."""

    #: How long a message waits for any network interface. ``None`` means that it waits until
    #: the network is back or Hermit is closed.
    network_timeout: float | None = 45.0
    #: How long path and identity discovery may take.
    discovery_timeout: float = 120.0
    #: Minimum time between two path requests for the same address.
    path_request_interval: float = 20.0
    poll_interval: float = 0.5


@dataclass(frozen=True, slots=True)
class Alternative:
    """What a program gets that does not support ``feature``."""

    feature: str
    text: str
    extension: Mapping[str, object] | None = None


@dataclass(frozen=True, slots=True)
class Outgoing:
    """One LXMF message for one recipient."""

    #: Identifies the delivery in all attempts, for example ("message", 12).
    key: tuple[str, int]
    address: str
    text: str
    #: Part of the LXMF id. It has to be the same in all attempts.
    timestamp: float
    #: Called on the thread of the worker.
    report: Report
    #: Event of the Hermit protocol.
    extension: Mapping[str, object] | None = None
    #: Transmitted in the reply fields of LXMF.
    reply_to: Reference | None = None
    #: Part of the Hermit protocol that the program of the recipient must understand.
    requires: str | None = None
    #: Replaces the text, the extension and the reply if the program is too simple for them.
    alternative: Alternative | None = None
    #: Told whether the alternative is sent, before that happens.
    on_form: Callable[[bool], None] | None = None
    #: Returns the reason if the message must not be sent any more. Asked until it is sent.
    refusal: Callable[[], str | None] | None = None


@dataclass(slots=True)
class _Job:
    item: Outgoing
    attempt: int
    enqueued_at: float
    discovery_started_at: float | None = None
    #: The program of the recipient was asked, but could not be reached.
    asked_in_vain: bool = False


@dataclass(frozen=True, slots=True)
class _Outcome:
    item: Outgoing
    attempt: int
    outcome: DeliveryOutcome


@dataclass(frozen=True, slots=True)
class _Answer:
    """The program of a recipient was asked what it supports."""

    address: str
    reached: bool


class _Wake:
    """Inbox item that only triggers another look at the waiting messages."""


class _Stop:
    """Inbox item that ends the thread."""


class OutboundWorker:
    def __init__(
        self,
        capabilities: Capabilities,
        timings: OutboundTimings | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capabilities = capabilities
        self._timings = timings or OutboundTimings()
        self._clock = clock
        self._transport: MessageTransport | None = None
        self._inbox: queue.SimpleQueue[Outgoing | _Outcome | _Answer | _Wake | _Stop] = (
            queue.SimpleQueue()
        )
        # The attributes below belong to the worker thread.
        self._waiting: dict[tuple[str, int], _Job] = {}
        self._attempts: dict[tuple[str, int], int] = {}
        self._asked: set[str] = set()
        self._path_requested_at: dict[str, float] = {}
        self._thread = threading.Thread(target=self._run, name="hermit-outbound", daemon=True)

    # --- Called from any thread -------------------------------------------------------------

    def attach(self, transport: MessageTransport) -> None:
        self._transport = transport
        self.wake()

    def detach(self) -> None:
        """Hand over no more messages. Results of submitted ones are still accepted."""
        self._transport = None

    def enqueue(self, item: Outgoing) -> None:
        self._inbox.put(item)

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

    def process(self, item: Outgoing | _Outcome | _Answer | _Wake | None = None) -> None:
        """Handle one inbox item and advance everything that is waiting."""
        now = self._clock()
        if isinstance(item, Outgoing):
            attempt = self._attempts.get(item.key, 0) + 1
            self._attempts[item.key] = attempt
            self._waiting[item.key] = _Job(item, attempt, now)
        elif isinstance(item, _Outcome):
            self._finish(item)
        elif isinstance(item, _Answer):
            self._asked.discard(item.address)
            if not item.reached:
                self._not_reached(item.address)
        for job in list(self._waiting.values()):
            self._advance(job, now)

    def _not_reached(self, address: str) -> None:
        """Nobody answered. Only what depends on the answer cannot be sent."""
        for job in list(self._waiting.values()):
            if job.item.address != address:
                continue
            job.asked_in_vain = True
            required = job.item.requires
            if required is not None and self._capabilities.supports(address, required) is None:
                self._give_up(job, NOT_REACHED)

    def _advance(self, job: _Job, now: float) -> None:
        transport = self._transport
        limits = self._timings
        reason = job.item.refusal() if job.item.refusal is not None else None
        if reason is not None:
            self._give_up(job, reason)
            return
        if transport is None or not transport.network_available():
            limit = limits.network_timeout
            if limit is not None and now - job.enqueued_at >= limit:
                self._give_up(job, NO_NETWORK)
            elif job.discovery_started_at is not None:
                job.discovery_started_at = None  # The search starts again later.
                self._report(job.item, DeliveryStatus.PENDING)
            return

        address = job.item.address
        route = transport.route_info(address)
        if route.identity_known and route.hops is not None:
            if self._is_understood(job, transport) and self._has_form(job, transport):
                self._submit(job, transport)
            return

        if job.discovery_started_at is None:
            job.discovery_started_at = now
            self._report(job.item, DeliveryStatus.DISCOVERING)
        if now - job.discovery_started_at >= limits.discovery_timeout:
            self._give_up(job, NO_ROUTE if route.identity_known else NO_IDENTITY)
            return
        last_request = self._path_requested_at.get(address)
        if last_request is None or now - last_request >= limits.path_request_interval:
            self._path_requested_at[address] = now
            transport.request_path(address)

    def _is_understood(self, job: _Job, transport: MessageTransport) -> bool:
        """Check that the recipient can read the event. The answer may arrive later."""
        feature = job.item.requires
        if feature is None:
            return True
        supported = self._ask(job.item.address, feature, transport)
        if supported is False:
            self._give_up(job, UNSUPPORTED)
        return bool(supported)

    def _has_form(self, job: _Job, transport: MessageTransport) -> bool:
        """Choose what the recipient can read. ``False`` while the answer is still missing.

        If the program could not be asked, the message is sent anyway, so that it is not less
        reliable than one without a choice.
        """
        item = job.item
        alternative = item.alternative
        if alternative is None:
            return True
        if job.asked_in_vain:
            supported = self._capabilities.last_known(item.address, alternative.feature)
        else:
            answer = self._ask(item.address, alternative.feature, transport)
            if answer is None:
                return False
            supported = answer
        if item.on_form is not None:
            item.on_form(not supported)
        if supported:
            job.item = replace(item, alternative=None)
        else:
            job.item = replace(
                item,
                text=alternative.text,
                extension=alternative.extension,
                reply_to=None,
                alternative=None,
            )
        return True

    def _ask(self, address: str, feature: str, transport: MessageTransport) -> bool | None:
        """Return what is known about a program, and ask it if that is nothing."""
        supported = self._capabilities.supports(address, feature)
        if supported is None and address not in self._asked:

            def on_answer(reached: bool, answer: object) -> None:
                if reached:
                    self._capabilities.learn(address, answer)
                self._inbox.put(_Answer(address, reached))

            self._asked.add(address)
            transport.ask_capabilities(address, on_answer)
        return supported

    def _submit(self, job: _Job, transport: MessageTransport) -> None:
        item = job.item
        del self._waiting[item.key]
        # Stored before the hand-over: if Hermit stops now, the result is uncertain, and the
        # next start must not claim that the message was never sent.
        self._report(item, DeliveryStatus.SENDING)

        def on_outcome(outcome: DeliveryOutcome) -> None:
            self._inbox.put(_Outcome(item, job.attempt, outcome))

        try:
            protocol_id = transport.submit(
                item.address,
                item.text,
                item.timestamp,
                on_outcome,
                item.extension,
                item.reply_to,
            )
        except HermitError as exc:
            self._report(item, DeliveryStatus.FAILED, exc.user_message)
        except Exception:  # reported to the user as a failed message
            log.exception("The %s %d could not be handed to LXMF", *item.key)
            self._report(item, DeliveryStatus.FAILED, INTERNAL_ERROR)
        else:
            self._report(item, DeliveryStatus.SENDING, protocol_id=protocol_id)

    def _finish(self, result: _Outcome) -> None:
        item = result.item
        if result.outcome is DeliveryOutcome.DELIVERED:
            # A proof is valid for every attempt, because all attempts are the same message.
            self._waiting.pop(item.key, None)
            self._report(item, DeliveryStatus.DELIVERED)
            return
        if self._attempts.get(item.key) != result.attempt:
            log.info("Ignored a late result of an earlier attempt")
            return
        if result.outcome is DeliveryOutcome.UNCONFIRMED:
            self._report(item, DeliveryStatus.UNKNOWN, UNCONFIRMED)
        else:
            reason = REJECTED if result.outcome is DeliveryOutcome.REJECTED else NOT_REACHED
            self._report(item, DeliveryStatus.FAILED, reason)

    def _give_up(self, job: _Job, reason: str) -> None:
        self._waiting.pop(job.item.key, None)
        self._report(job.item, DeliveryStatus.FAILED, reason)

    @staticmethod
    def _report(
        item: Outgoing,
        status: DeliveryStatus,
        error: str | None = None,
        protocol_id: str | None = None,
    ) -> None:
        log.info("The %s %d is now %s", *item.key, status)
        item.report(status, error, protocol_id)
