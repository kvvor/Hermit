"""New versions of Hermit and the way to install them."""

from dataclasses import dataclass, field
from enum import StrEnum

from hermit.models.network_profile import Transport


class Channel(StrEnum):
    STABLE = "stable"
    #: Stable versions, release candidates and beta versions.
    BETA = "beta"
    #: Everything.
    ALPHA = "alpha"


class CheckInterval(StrEnum):
    """When Hermit looks for a new version by itself."""

    START = "start"
    HOURS_6 = "6h"
    HOURS_12 = "12h"
    DAY = "24h"
    WEEK = "7d"
    MANUAL = "manual"

    @property
    def seconds(self) -> float | None:
        """``None`` if time does not matter."""
        return {
            CheckInterval.HOURS_6: 6 * 3600.0,
            CheckInterval.HOURS_12: 12 * 3600.0,
            CheckInterval.DAY: 24 * 3600.0,
            CheckInterval.WEEK: 7 * 24 * 3600.0,
        }.get(self)


class UpdateState(StrEnum):
    """Where an update is. The states from PREPARING on are also stored in the journal."""

    IDLE = "idle"
    CHECKING = "checking"
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    READY = "ready"
    #: The helper checks the package again and unpacks it. Hermit still runs.
    PREPARING = "preparing"
    #: Everything is unpacked. The helper waits until Hermit has ended.
    WAITING = "waiting"
    INSTALLING = "installing"
    RESTARTING = "restarting"
    HEALTH_CHECK = "health_check"
    COMPLETED = "completed"
    ROLLING_BACK = "rolling_back"
    FAILED = "failed"


class UpdateCheck(StrEnum):
    """What was really checked after a download, in this order."""

    DOWNLOADED = "downloaded"
    SIZE = "size"
    SIGNATURE = "signature"
    INTEGRITY = "integrity"
    PLATFORM = "platform"


class Obstacle(StrEnum):
    """Why Hermit does not look for new versions here."""

    #: The build does not contain a trusted key, so nothing could be verified.
    NOT_SET_UP = "not_set_up"
    #: This network has no connection to the Internet.
    LOCAL_ONLY = "local_only"
    #: A private network, and the user has not allowed connections to GitHub.
    NEEDS_CONSENT = "needs_consent"


@dataclass(frozen=True, slots=True)
class SignedRelease:
    """A version whose description was signed by the developer of Hermit."""

    version: str
    channel: Channel
    artifact: str
    size: int
    sha256: str
    #: Bytes of all unpacked files.
    installed_size: int
    minimum_updater_version: str
    published_at: str
    #: Markdown. It is signed, but still only shown as text.
    notes: str = ""


@dataclass(frozen=True, slots=True)
class Progress:
    done: int
    total: int
    #: Bytes per second, as soon as it can be measured.
    speed: float | None = None

    @property
    def remaining(self) -> float | None:
        """Seconds until the end, if that can be said."""
        return (self.total - self.done) / self.speed if self.speed else None


@dataclass(frozen=True, slots=True)
class UpdateStatus:
    state: UpdateState = UpdateState.IDLE
    release: SignedRelease | None = None
    progress: Progress | None = None
    checks: tuple[UpdateCheck, ...] = ()
    #: Why the download or the installation did not work. Written for the user.
    error: str | None = None
    #: Why the last check did not work. A version that was found before stays available.
    check_error: str | None = None
    #: The update could not be verified, which is more than a missing connection.
    is_untrusted: bool = False
    obstacle: Obstacle | None = None
    transport: Transport = Transport.DIRECT
    waits_for_tor: bool = False
    #: The user does not want to be reminded of this version for now.
    is_postponed: bool = False
    last_success: float = 0.0
    last_attempt: float = 0.0
    #: Every signed version, the newest first. ``None`` until a list was received and verified. An
    #: empty list is an answer as well: the developer does not offer any version.
    history: tuple[SignedRelease, ...] | None = field(default=None, repr=False)

    @property
    def is_busy(self) -> bool:
        return self.state in _BUSY


_BUSY = {
    UpdateState.CHECKING,
    UpdateState.DOWNLOADING,
    UpdateState.VERIFYING,
    UpdateState.PREPARING,
    UpdateState.WAITING,
}
