"""Persisted application settings."""

from dataclasses import dataclass, fields, replace

from hermit.storage.repositories import SettingsRepository
from hermit.utils.validation import validate_host, validate_name, validate_port


@dataclass(frozen=True, slots=True)
class Settings:
    """All user settings with their defaults.

    External connections are off until the user enables them.
    """

    display_name: str = ""
    #: Address of the identity created for this profile. It is used to notice a lost
    #: identity file, so that a replacement is never generated silently.
    lxmf_address: str = ""
    lan_enabled: bool = True
    tcp_enabled: bool = False
    tcp_host: str = ""
    tcp_port: int = 0
    grain_enabled: bool = True
    reduce_motion: bool = False
    startup_animation: bool = True


class SettingsService:
    """Loads and saves :class:`Settings` as text values in SQLite."""

    def __init__(self, repository: SettingsRepository) -> None:
        self._repository = repository
        self._current = self._load()

    @property
    def current(self) -> Settings:
        return self._current

    def update(self, **changes: object) -> Settings:
        """Validate, persist and return the new settings."""
        updated = replace(self._current, **changes)
        if "display_name" in changes:
            updated = replace(updated, display_name=validate_name(updated.display_name))
        if updated.tcp_enabled:
            updated = replace(
                updated,
                tcp_host=validate_host(updated.tcp_host),
                tcp_port=validate_port(updated.tcp_port),
            )
        self._repository.set_many(
            {
                field.name: _to_text(getattr(updated, field.name))
                for field in fields(Settings)
                if getattr(updated, field.name) != getattr(self._current, field.name)
            }
        )
        self._current = updated
        return updated

    def _load(self) -> Settings:
        values: dict[str, object] = {}
        for field in fields(Settings):
            text = self._repository.get(field.name)
            if text is not None:
                values[field.name] = _from_text(text, type(field.default), field.default)
        return Settings(**values)


def _to_text(value: object) -> str:
    return str(int(value)) if isinstance(value, bool) else str(value)


def _from_text(text: str, kind: type, default: object) -> object:
    if kind is bool:
        return text == "1"
    if kind is int:
        return int(text) if text.isdecimal() else default
    return text
