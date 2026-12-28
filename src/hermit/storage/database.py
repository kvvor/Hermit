"""SQLite connection management."""

import logging
import os
import shutil
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from hermit.core.errors import StorageError
from hermit.storage import migrations
from hermit.storage.migrations import migrate

log = logging.getLogger(__name__)

_BUSY_TIMEOUT_SECONDS = 5.0


class Database:
    """One connection, shared by all threads behind one re-entrant lock.

    The GUI thread, the outbound worker and LXMF callback threads all store data. Every
    statement runs while the lock is held and results are fetched completely before it is
    released, so no cursor or transaction is ever visible to a second thread. All operations
    are short, which makes this simpler and safer than one connection per callback thread.
    """

    def __init__(self, path: Path, schema: tuple[tuple[str, ...], ...] | None = None) -> None:
        """Open or create the file and bring it to the newest version of ``schema``.

        ``schema`` is a tuple from :mod:`hermit.storage.migrations`, by default the one of a
        network profile. A copy of the file is kept before existing data is converted.
        """
        self._lock = threading.RLock()
        self._depth = 0
        self._connection: sqlite3.Connection | None = None
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                path,
                timeout=_BUSY_TIMEOUT_SECONDS,
                isolation_level=None,  # Transactions are controlled explicitly below.
                check_same_thread=False,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            # A delivery proof has already been sent when a message is stored, so a commit
            # must survive a power failure.
            connection.execute("PRAGMA synchronous = FULL")
            # Deleted messages and passwords are overwritten instead of only being unlinked.
            connection.execute("PRAGMA secure_delete = ON")
            backup: list[Path] = []
            try:
                migrate(
                    connection,
                    schema or migrations.MIGRATIONS,
                    lambda version: backup.append(_back_up(connection, path, version)),
                )
            except sqlite3.Error as exc:
                if not backup:
                    raise
                log.error("The database could not be converted: %s", exc)
                raise StorageError(
                    "The message database could not be converted for this version of Hermit. "
                    "Nothing was changed, and the previous version of Hermit can still use "
                    f"it.\n\nDatabase: {path}\nCopy: {backup[0]}"
                ) from exc
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise StorageError(
                "The local message database could not be opened. It may be damaged or locked "
                f"by another program:\n{path}"
            ) from exc
        except StorageError:
            connection.close()
            raise
        self._connection = connection

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a group of statements atomically. Nested use joins the outer transaction."""
        with self._lock:
            connection = self._require()
            if self._depth == 0:
                self._run(connection, "BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if self._depth == 0 and connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._run(connection, "COMMIT")

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> int:
        """Run one write statement and return the number of affected rows."""
        with self._lock:
            return self._run(self._require(), sql, parameters).rowcount

    def insert(self, sql: str, parameters: Sequence[Any] = ()) -> int:
        """Run one INSERT statement and return the new row id."""
        with self._lock:
            row_id = self._run(self._require(), sql, parameters).lastrowid
            assert row_id is not None
            return row_id

    def query(self, sql: str, parameters: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._run(self._require(), sql, parameters).fetchall()

    def query_one(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Row | None:
        rows = self.query(sql, parameters)
        return rows[0] if rows else None

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _require(self) -> sqlite3.Connection:
        if self._connection is None:
            raise StorageError("The local message database is closed.")
        return self._connection

    @staticmethod
    def _run(
        connection: sqlite3.Connection, sql: str, parameters: Sequence[Any] = ()
    ) -> sqlite3.Cursor:
        try:
            return connection.execute(sql, parameters)
        except sqlite3.IntegrityError:
            raise  # Callers rely on this for uniqueness checks.
        except sqlite3.OperationalError as exc:
            log.error("Database operation failed: %s", exc)
            if "locked" in str(exc) or "busy" in str(exc):
                raise StorageError(
                    "The local message database is locked by another program. Try again."
                ) from exc
            raise StorageError("The local message database could not be used.") from exc


def restore_copy(path: Path, schema: tuple[tuple[str, ...], ...], since: float) -> Path | None:
    """Go back to the copy that a newer version of Hermit has made at ``since`` or later.

    That is only necessary if the newer version has converted the database, but did not work. The
    converted file is kept beside it. Returns its new name, or ``None`` if nothing was done.
    """
    copy = backup_file(path, len(schema))
    try:
        if not path.is_file() or not copy.is_file() or copy.stat().st_mtime < since - 2:
            return None
        with closing(sqlite3.connect(path)) as connection:
            if connection.execute("PRAGMA user_version").fetchone()[0] <= len(schema):
                return None
            # Everything has to be in one file before it gets another name.
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        kept = path.with_name(f"{path.name}.newer-{int(since)}.bak")
        if kept.exists():
            return None
        temporary = path.with_name(f"{path.name}.restored")
        shutil.copy2(copy, temporary)
        os.replace(path, kept)
        for ending in ("-wal", "-shm"):
            path.with_name(path.name + ending).unlink(missing_ok=True)
        os.replace(temporary, path)
    except (OSError, sqlite3.Error) as exc:
        log.error("The copy of a database could not be restored: %s", type(exc).__name__)
        return None
    log.warning("A database was restored to schema version %d", len(schema))
    return kept


def backup_file(path: Path, version: int) -> Path:
    """Where the copy of a database is kept that still has schema ``version``."""
    return path.with_name(f"{path.name}.v{version}.bak")


def _back_up(connection: sqlite3.Connection, path: Path, version: int) -> Path:
    """Copy the open database with SQLite itself, which includes its write-ahead log."""
    target = backup_file(path, version)
    temporary = target.with_name(f"{target.name}.tmp")
    try:
        temporary.unlink(missing_ok=True)
        with closing(sqlite3.connect(temporary)) as copy:
            connection.backup(copy)
        temporary.replace(target)
    except (OSError, sqlite3.Error) as exc:
        raise StorageError(
            "The message database has to be converted for this version of Hermit, but the copy "
            f"that is made first could not be saved:\n{target}\n\nNothing was changed. Check "
            "the free disk space."
        ) from exc
    log.info("A copy of the database with schema version %d was kept", version)
    return target
