"""The preferences that are needed before anything is open.

The start animation begins before Reticulum is loaded, so this module must not import it, not
even indirectly. The profile itself is opened afterwards by :class:`HermitApplication`.
"""

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from hermit.config.paths import AppPaths
from hermit.config.settings import Preferences, PreferencesService

log = logging.getLogger(__name__)


def read_preferences(paths: AppPaths) -> Preferences:
    """Read the preferences without changing or locking anything.

    Every problem leads to the defaults. If a database is damaged, opening it reports that a
    moment later with a proper message.
    """
    registry = paths.registry_file
    # Hermit 0.1 kept them in the database of its only profile.
    file = registry if registry.is_file() else AppPaths(paths.home).database_file
    return PreferencesService(_ReadOnlySettings(file)).current


class _ReadOnlySettings:
    """The part of ``SettingsRepository`` that is needed for reading."""

    def __init__(self, file: Path) -> None:
        self._values: dict[str, str] = {}
        if not file.is_file():
            return
        try:
            uri = f"{file.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as connection:
                self._values = dict(connection.execute("SELECT key, value FROM settings"))
        except (sqlite3.Error, OSError) as exc:
            log.info("The start preferences could not be read: %s", type(exc).__name__)

    def get(self, key: str) -> str | None:
        return self._values.get(key)
