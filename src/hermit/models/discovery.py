"""Users whose announcements were received."""

from dataclasses import dataclass
from enum import StrEnum

#: Seconds since the last announcement up to which it counts as new, and as recent. This says
#: nothing about whether the user is online.
NEW_SECONDS = 5 * 60.0
RECENT_SECONDS = 30 * 60.0


class Freshness(StrEnum):
    NEW = "new"
    RECENT = "recent"
    OLD = "old"


class PeerFilter(StrEnum):
    ALL = "all"
    RECENT = "recent"
    CONTACTS = "contacts"
    UNKNOWN = "unknown"
    BLOCKED = "blocked"


class PeerOrder(StrEnum):
    LAST_ANNOUNCED = "last_announced"
    FIRST_SEEN = "first_seen"
    NAME = "name"
    HOPS = "hops"
    COUNT = "count"


class Retention(StrEnum):
    """How long discovered users are stored."""

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    FOREVER = "forever"

    @property
    def seconds(self) -> float | None:
        hours = {"hour": 1, "day": 24, "week": 7 * 24, "month": 30 * 24}.get(self.value)
        return hours * 3600.0 if hours is not None else None


@dataclass(frozen=True, slots=True)
class AnnouncedPeer:
    """One announcement as the network reports it. Everything in it is untrusted."""

    address: str
    #: Chosen by the other user and already cleaned.
    name: str | None = None
    hops: int | None = None
    #: The kind of the interface that has received it.
    interface: str | None = None
    #: The answer to a question about the route. It repeats an older announcement.
    is_path_response: bool = False


@dataclass(frozen=True, slots=True)
class DiscoveredPeer:
    address: str
    display_name: str | None
    #: Times on the clock of this computer.
    first_seen: float
    last_announced: float
    announce_count: int = 1
    hops: int | None = None
    interface: str | None = None

    def freshness(self, now: float) -> Freshness:
        age = now - self.last_announced
        if age < NEW_SECONDS:
            return Freshness.NEW
        return Freshness.RECENT if age < RECENT_SECONDS else Freshness.OLD
