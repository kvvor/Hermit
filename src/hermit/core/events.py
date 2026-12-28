"""Thread-safe application events.

Services publish events from whichever thread they run on. Subscribers must not block and
must do their own thread hand-off. The Qt user interface does this with a queued signal
(see ``hermit.ui.event_bridge``).
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from hermit.models.message import Message
from hermit.models.network import NetworkStatus
from hermit.models.update import UpdateStatus

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MessageAdded:
    message: Message


@dataclass(frozen=True, slots=True)
class MessageUpdated:
    message: Message


@dataclass(frozen=True, slots=True)
class MessageDeleted:
    """The user has deleted one message on this device."""

    message: Message


@dataclass(frozen=True, slots=True)
class ConversationsChanged:
    """Contacts, previews or unread counters changed."""


@dataclass(frozen=True, slots=True)
class GroupChanged:
    """The name, the members, an invitation or the own membership of a group changed."""

    group_id: str


@dataclass(frozen=True, slots=True)
class UpdateStatusChanged:
    """Something about new versions of Hermit changed.

    In the state ``WAITING`` everything is prepared, and Hermit has to close.
    """

    status: UpdateStatus


@dataclass(frozen=True, slots=True)
class QuarantineChanged:
    """The number of messages waiting for sender verification changed."""

    count: int


@dataclass(frozen=True, slots=True)
class InvalidMessageRejected:
    """A message with a wrong signature was discarded."""


@dataclass(frozen=True, slots=True)
class NetworkStatusChanged:
    status: NetworkStatus


@dataclass(frozen=True, slots=True)
class AddressAnnounced:
    """Hermit has sent an announcement of the local address."""

    at: float


@dataclass(frozen=True, slots=True)
class MembersChanged:
    """Invitations or members of the hosted network changed."""

    #: People who wait for a decision of the host.
    pending: int


@dataclass(frozen=True, slots=True)
class DiscoveryChanged:
    """Users were discovered, updated or removed. Published at most a few times per second."""


@dataclass(frozen=True, slots=True)
class NetworkJoined:
    """The host has accepted this user. The network is being connected."""


Event = (
    MessageAdded
    | MessageUpdated
    | MessageDeleted
    | ConversationsChanged
    | GroupChanged
    | QuarantineChanged
    | InvalidMessageRejected
    | NetworkStatusChanged
    | AddressAnnounced
    | MembersChanged
    | DiscoveryChanged
    | NetworkJoined
    | UpdateStatusChanged
)
Subscriber = Callable[[Event], None]


class EventBus:
    """Minimal publish/subscribe hub."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: tuple[Subscriber, ...] = ()

    def subscribe(self, subscriber: Subscriber) -> Callable[[], None]:
        """Register a subscriber and return a function that removes it."""
        with self._lock:
            self._subscribers = (*self._subscribers, subscriber)

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers = tuple(s for s in self._subscribers if s is not subscriber)

        return unsubscribe

    def publish(self, event: Event) -> None:
        for subscriber in self._subscribers:
            try:
                subscriber(event)
            except Exception:  # one bad subscriber must not break the publisher
                log.exception("Event subscriber failed for %s", type(event).__name__)
