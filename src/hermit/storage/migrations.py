"""Schema versions, tracked with ``PRAGMA user_version``.

To change the schema, append a new tuple of statements. Never edit a released migration.
"""

import logging
import sqlite3

from hermit.core.errors import StorageError

log = logging.getLogger(__name__)

_V1 = (
    """
    CREATE TABLE contacts (
        id            INTEGER PRIMARY KEY,
        lxmf_address  TEXT NOT NULL UNIQUE,
        display_name  TEXT NOT NULL,
        created_at    REAL NOT NULL,
        updated_at    REAL NOT NULL,
        contact_state TEXT NOT NULL CHECK (contact_state IN ('accepted', 'request', 'ignored'))
    )
    """,
    # peer_address deliberately has no foreign key: history outlives a removed contact.
    """
    CREATE TABLE messages (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        protocol_message_id TEXT,
        peer_address        TEXT NOT NULL,
        direction           TEXT NOT NULL CHECK (direction IN ('in', 'out')),
        content             TEXT NOT NULL,
        created_at          REAL NOT NULL,
        received_at         REAL,
        delivery_status     TEXT CHECK (delivery_status IN
            ('PENDING', 'DISCOVERING', 'SENDING', 'DELIVERED', 'FAILED', 'UNKNOWN')),
        error_message       TEXT,
        is_read             INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
        CHECK ((direction = 'out') = (delivery_status IS NOT NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX idx_messages_protocol_id
        ON messages (direction, protocol_message_id) WHERE protocol_message_id IS NOT NULL
    """,
    """
    CREATE INDEX idx_messages_conversation
        ON messages (peer_address, COALESCE(received_at, created_at), id)
    """,
    "CREATE INDEX idx_messages_unread ON messages (peer_address) WHERE is_read = 0",
    # Messages whose sender identity is still unknown. They are kept apart from normal
    # conversations until their signature can be checked.
    """
    CREATE TABLE quarantine (
        id                  INTEGER PRIMARY KEY,
        protocol_message_id TEXT NOT NULL UNIQUE,
        source_address      TEXT NOT NULL,
        raw                 BLOB NOT NULL,
        received_at         REAL NOT NULL
    )
    """,
    "CREATE INDEX idx_quarantine_source ON quarantine (source_address)",
    "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
)

MIGRATIONS: tuple[tuple[str, ...], ...] = (_V1,)
LATEST_VERSION = len(MIGRATIONS)


def migrate(connection: sqlite3.Connection) -> int:
    """Bring the schema to :data:`LATEST_VERSION` and return the previous version."""
    found = connection.execute("PRAGMA user_version").fetchone()[0]
    if found > LATEST_VERSION:
        raise StorageError(
            "The message database was created by a newer version of Hermit. "
            "Install that version to open it."
        )
    for version in range(found + 1, LATEST_VERSION + 1):
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in MIGRATIONS[version - 1]:
                connection.execute(statement)
            # PRAGMA does not accept bound parameters. The value is a local integer.
            connection.execute(f"PRAGMA user_version = {version:d}")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")
        log.info("Database migrated to schema version %d", version)
    return found
