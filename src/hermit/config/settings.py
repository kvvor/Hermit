"""Persisted settings.

:class:`Settings` belong to one network profile, :class:`Preferences` to the whole application.
Every value is stored in exactly one place.
"""

import threading
from dataclasses import dataclass, fields, replace
from enum import StrEnum

from hermit.core.errors import ValidationError
from hermit.models.discovery import Retention
from hermit.models.network_profile import PUBLIC_PROFILE_ID
from hermit.models.update import Channel, CheckInterval
from hermit.storage.repositories import SettingsRepository

MIN_DISCOVERY_LIMIT, MAX_DISCOVERY_LIMIT = 100, 10_000


class MessagePolicy(StrEnum):
    """Whose messages are shown. Blocked users are never shown."""

    EVERYONE = "everyone"
    REQUESTS = "requests"
    CONTACTS = "contacts"


@dataclass(frozen=True, slots=True)
class Settings:
    """All settings of one network profile with the defaults of a new one.

    External connections, announcements and read receipts are off until the user enables them.
    """

    display_name: str = ""
    #: Address of the identity created for this profile. It is used to notice a lost
    #: identity file, so that a replacement is never generated silently.
    lxmf_address: str = ""
    lan_enabled: bool = True
    tcp_enabled: bool = False
    tcp_host: str = ""
    tcp_port: int = 0
    auto_announce: bool = False
    #: When Hermit announced the address the last time. 0 means never.
    last_announced_at: float = 0.0
    #: Tell the user of an existing profile once that announcements can be switched off.
    announce_notice: bool = False
    #: Put the display name into announcements, not only the address.
    announce_name: bool = False
    #: The user does not want to be reminded that the address was not announced yet.
    announce_hint_hidden: bool = False
    message_policy: MessagePolicy = MessagePolicy.REQUESTS
    send_read_receipts: bool = False
    #: Show the users whose announcements were received.
    discovery_enabled: bool = True
    #: Keep them after the end of the program.
    discovery_history: bool = False
    discovery_retention: Retention = Retention.DAY
    discovery_limit: int = 1000
    discovery_hide_blocked: bool = True
    #: Largest group that this profile creates, including the owner. Every message is sent to
    #: every member separately, so large groups are slow. There is no control for it.
    max_group_members: int = 32
    #: The user allows this private network to ask GitHub for new versions of Hermit.
    updates_allowed: bool = False


@dataclass(frozen=True, slots=True)
class Preferences:
    """Settings that are independent of the network."""

    active_profile: str = PUBLIC_PROFILE_ID
    grain_enabled: bool = True
    startup_animation: bool = True
    #: Look for new versions by itself.
    update_checks: bool = True
    update_interval: CheckInterval = CheckInterval.HOURS_12
    #: Fits to the version that is distributed at the moment. A test reminds of changing it.
    update_channel: Channel = Channel.ALPHA
    #: Download a new version without a question. It is never installed without one.
    update_download: bool = False
    #: Show a new version in the main window.
    update_notify: bool = True
    #: The user knows that Hermit contacts GitHub. There is no automatic check before that.
    update_notice_seen: bool = False
    update_skipped: str = ""
    update_postponed: str = ""
    update_postponed_until: float = 0.0
    update_last_success: float = 0.0
    update_last_attempt: float = 0.0
    update_next_check: float = 0.0
    #: Unsuccessful checks since the last successful one.
    update_failures: int = 0


class _Store[T]:
    """Loads and saves a frozen data class as text values in a ``settings`` table."""

    kind: type[T]

    def __init__(self, repository: SettingsRepository) -> None:
        self._repository = repository
        # The network thread stores the time of an announcement while the user changes something.
        self._lock = threading.Lock()
        self._current = self._load()

    @property
    def current(self) -> T:
        return self._current

    def update(self, **changes: object) -> T:
        """Validate, persist and return the new settings."""
        with self._lock:
            updated = self._validate(replace(self._current, **changes), changes)
            self._repository.set_many(
                {
                    field.name: _to_text(getattr(updated, field.name))
                    for field in fields(self.kind)
                    if getattr(updated, field.name) != getattr(self._current, field.name)
                }
            )
            self._current = updated
            return updated

    def _validate(self, updated: T, changes: dict[str, object]) -> T:
        return updated

    def _load(self) -> T:
        values: dict[str, object] = {}
        for field in fields(self.kind):
            text = self._repository.get(field.name)
            if text is not None:
                values[field.name] = _from_text(text, field.default)
        return self.kind(**values)


class SettingsService(_Store[Settings]):
    kind = Settings

    def _validate(self, updated: Settings, changes: dict[str, object]) -> Settings:
        # Loads Reticulum. The start animation needs this module before that.
        from hermit.utils.validation import validate_host, validate_name, validate_port

        if "display_name" in changes:
            updated = replace(updated, display_name=validate_name(updated.display_name))
        if updated.tcp_enabled:
            updated = replace(
                updated,
                tcp_host=validate_host(updated.tcp_host),
                tcp_port=validate_port(updated.tcp_port),
            )
        if not MIN_DISCOVERY_LIMIT <= updated.discovery_limit <= MAX_DISCOVERY_LIMIT:
            raise ValidationError("This number of discovered users is not possible.")
        return replace(
            updated,
            message_policy=MessagePolicy(updated.message_policy),
            discovery_retention=Retention(updated.discovery_retention),
        )


class PreferencesService(_Store[Preferences]):
    kind = Preferences

    def _validate(self, updated: Preferences, changes: dict[str, object]) -> Preferences:
        # Lists of Qt return the text of these values.
        return replace(
            updated,
            update_channel=Channel(updated.update_channel),
            update_interval=CheckInterval(updated.update_interval),
        )


def _to_text(value: object) -> str:
    return str(int(value)) if isinstance(value, bool) else str(value)


def _from_text(text: str, default: object) -> object:
    """Unreadable values are replaced by the default."""
    if isinstance(default, bool):
        return text == "1"
    try:
        return type(default)(text)
    except ValueError:
        return default
