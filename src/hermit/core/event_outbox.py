"""Events for other Hermit programs that still have to be delivered.

The user does not see these events, so nobody can repeat them by hand. They are stored and
repeated by themselves until they are confirmed or no longer useful. A repetition is the same
LXMF message with the same id, so the recipient recognises it.
"""

import logging
import threading
import time
from collections.abc import Callable
from enum import Enum, auto

from hermit.core import protocol
from hermit.core.capabilities import Capabilities
from hermit.core.errors import HermitError
from hermit.core.outbound_worker import Outgoing
from hermit.core.protocol import Event, ProtocolError
from hermit.models.message import DeliveryStatus
from hermit.storage.repositories import OutboxEntry, OutboxRepository

log = logging.getLogger(__name__)

#: Waiting time after each failed attempt. The last one is used for all further attempts.
BACKOFF_SECONDS = (60, 5 * 60, 15 * 60, 30 * 60, 60 * 60)


class Result(Enum):
    """What finally happened to an event."""

    DELIVERED = auto()
    #: The program of the recipient does not understand it.
    UNSUPPORTED = auto()
    EXPIRED = auto()


class EventOutbox:
    def __init__(
        self,
        repository: OutboxRepository,
        send: Callable[[Outgoing], None],
        capabilities: Capabilities,
        is_blocked: Callable[[str], bool],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._send = send
        self._capabilities = capabilities
        self._is_blocked = is_blocked
        self._clock = clock
        self._listeners: list[Callable[[str, Event, Result], None]] = []
        self._changed = threading.Condition()
        self._attached = False
        self._stopping = False
        #: Entries that the outbound worker has at the moment.
        self._in_flight: set[int] = set()
        #: Recipients that could not be reached, and when the last attempt ended.
        self._unreachable: dict[str, float] = {}
        self._thread = threading.Thread(target=self._run, name="hermit-events", daemon=True)

    def on_result(self, listener: Callable[[str, Event, Result], None]) -> None:
        """``listener`` is called with the recipient, the event and the final result."""
        self._listeners.append(listener)

    # --- Lifecycle --------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def attach(self) -> None:
        """The network is ready."""
        self._unreachable = dict.fromkeys(self._repository.waiting_recipients(), 0.0)
        self._attached = True
        self.wake()

    def detach(self) -> None:
        self._attached = False

    def stop(self, timeout: float = 5.0) -> None:
        with self._changed:
            self._stopping = True
            self._changed.notify()
        if self._thread.is_alive():
            self._thread.join(timeout)

    # --- Called from any thread -------------------------------------------------------------------

    def add(
        self,
        recipient: str,
        feature: str,
        event: Event,
        *,
        lifetime: float,
        delay: float = 0.0,
        topic: str | None = None,
        replace: bool = False,
    ) -> None:
        """Store an event for one recipient.

        ``replace`` removes all waiting events of the same topic. That is right for events that
        contain the complete current state.
        """
        now = self._clock()
        if replace and topic is not None:
            self._repository.remove_topic(recipient, topic)
        self._repository.add(
            recipient, feature, topic, protocol.dump(event), now, now + lifetime, now + delay
        )

    def unsent(self, recipient: str, topic: str) -> tuple[int, Event] | None:
        """The newest event of a topic that was never sent. It can still be changed.

        Use this and :meth:`change` in one transaction, or the event is sent in between.
        """
        entry = self._repository.unsent(recipient, topic)
        return (entry.id, protocol.load(entry.payload)) if entry else None

    def change(self, entry_id: int, event: Event) -> None:
        self._repository.change(entry_id, protocol.dump(event))

    def is_waiting(self, recipient: str, topic: str) -> bool:
        """True if an event of this topic was not delivered yet."""
        return self._repository.has(recipient, topic)

    def discard_topic(self, recipient: str, topic: str) -> None:
        self._repository.remove_topic(recipient, topic)

    def discard(self, *, recipient: str | None = None, feature: str | None = None) -> None:
        """Forget waiting events, for example because the user has changed a setting."""
        self._repository.discard(recipient, feature)

    def wake(self) -> None:
        with self._changed:
            self._changed.notify()

    def peer_seen(self, address: str) -> None:
        """There is a sign of life. Do not wait for the next regular attempt.

        Reticulum can repeat old announcements of a user who is offline. Therefore there is
        always some time between two attempts.
        """
        failed_at = self._unreachable.pop(address, None)
        if failed_at is None:
            return
        self._repository.hasten(address, max(self._clock(), failed_at + BACKOFF_SECONDS[0]))
        self.wake()

    # --- Own thread -------------------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            try:
                delay = self.process()
            except HermitError as exc:
                log.error("Events could not be processed: %s", exc)
                delay = BACKOFF_SECONDS[0]
            with self._changed:
                if not self._stopping:
                    self._changed.wait(delay)
                if self._stopping:
                    return

    def process(self) -> float | None:
        """Hand over everything that is due. Return the time until the next event is due."""
        if not self._attached:
            return None
        now = self._clock()
        for entry in self._repository.expired(now):
            if entry.id not in self._in_flight:
                self._finish(entry, Result.EXPIRED)
        for entry in self._repository.due(now):
            if entry.id not in self._in_flight:
                self._attempt(entry, now)
        upcoming = self._repository.next_attempt_after(now)
        return None if upcoming is None else max(0.05, upcoming - now)

    def _attempt(self, entry: OutboxEntry, now: float) -> None:
        if self._is_blocked(entry.recipient):
            self._repository.remove(entry.id)
            return
        # Stored first. If Hermit stops now, the event is repeated after the next start. From now
        # on the content is fixed, so it is read again.
        entry = self._repository.begin_attempt(entry.id, now + _pause(entry))
        if entry is None:
            return
        try:
            extension = protocol.encode(protocol.load(entry.payload))
        except ProtocolError:  # Written by another version of Hermit.
            self._repository.remove(entry.id)
            return
        self._in_flight.add(entry.id)
        self._send(
            Outgoing(
                key=("event", entry.id),
                address=entry.recipient,
                text="",
                timestamp=entry.created_at,
                report=lambda status, _error, _id: self._report(entry, status),
                extension=extension,
                requires=entry.feature,
            )
        )

    def _report(self, entry: OutboxEntry, status: DeliveryStatus) -> None:
        """Called on the thread of the outbound worker."""
        if status is DeliveryStatus.DELIVERED:
            self._in_flight.discard(entry.id)
            self._unreachable.pop(entry.recipient, None)
            self._finish(entry, Result.DELIVERED)
        elif status in (DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN):
            if self._capabilities.supports(entry.recipient, entry.feature) is False:
                self._finish(entry, Result.UNSUPPORTED)
            else:
                now = self._clock()
                self._repository.postpone(entry.id, now + _pause(entry))
                self._unreachable[entry.recipient] = now
            self._in_flight.discard(entry.id)
            self.wake()

    def _finish(self, entry: OutboxEntry, result: Result) -> None:
        self._repository.remove(entry.id)
        log.info("Event %d: %s", entry.id, result.name.lower())
        try:
            event = protocol.load(entry.payload)
        except ProtocolError:
            return
        for listener in self._listeners:
            listener(entry.recipient, event, result)


def _pause(entry: OutboxEntry) -> float:
    return BACKOFF_SECONDS[max(0, min(entry.attempts, len(BACKOFF_SECONDS)) - 1)]
