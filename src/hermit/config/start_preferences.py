"""The few settings that are needed before the profile is open.

The start animation begins before Reticulum is loaded, so this module must not import it, not
even indirectly. The profile itself is opened afterwards by :class:`HermitApplication`.
"""

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StartPreferences:
    """A part of :class:`hermit.config.settings.Settings` with the same names and defaults."""

    startup_animation: bool = True
    reduce_motion: bool = False
    grain_enabled: bool = True


def read_start_preferences(database_file: Path) -> StartPreferences:
    """Read the preferences without changing or locking anything.

    Every problem leads to the defaults. If the database is damaged, opening the profile reports
    it a moment later with a proper message.
    """
    if not database_file.is_file():
        return StartPreferences()
    names = [field.name for field in fields(StartPreferences)]
    try:
        uri = f"{database_file.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as connection:
            rows = dict(connection.execute("SELECT key, value FROM settings"))
    except (sqlite3.Error, OSError) as exc:
        log.info("The start preferences could not be read: %s", type(exc).__name__)
        return StartPreferences()
    return StartPreferences(**{name: rows[name] == "1" for name in names if name in rows})
