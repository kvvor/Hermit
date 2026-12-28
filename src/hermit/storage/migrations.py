"""Schema versions, tracked with ``PRAGMA user_version``.

To change a schema, append a new tuple of statements. Never edit a released migration. There are
two schemas: the messages of one network profile, and the registry of all profiles.
"""

import logging
import sqlite3
from collections.abc import Callable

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

_V2 = (
    # "ignored" is no longer used. Blocking is stored in one place for contacts and strangers.
    """
    CREATE TABLE blocked_users (
        address    TEXT PRIMARY KEY,
        created_at REAL NOT NULL
    ) WITHOUT ROWID
    """,
    """
    INSERT INTO blocked_users (address, created_at)
        SELECT lxmf_address, updated_at FROM contacts WHERE contact_state = 'ignored'
    """,
    "UPDATE contacts SET contact_state = 'request' WHERE contact_state = 'ignored'",
    # The contact was not added by the user, but by a message while everybody may write.
    "ALTER TABLE contacts ADD COLUMN is_automatic INTEGER NOT NULL DEFAULT 0",
    # Author and id of a group message. peer_address is then "group:" and the id of the group.
    "ALTER TABLE messages ADD COLUMN sender_address TEXT",
    "ALTER TABLE messages ADD COLUMN logical_id TEXT",
    "ALTER TABLE messages ADD COLUMN membership_revision INTEGER",
    # Local times at which the confirmation of the delivery and the read receipt arrived.
    "ALTER TABLE messages ADD COLUMN delivered_at REAL",
    "ALTER TABLE messages ADD COLUMN read_at REAL",
    # What was decided when an incoming message was seen. A message that was seen while read
    # receipts were off never gets one later.
    """
    ALTER TABLE messages ADD COLUMN receipt_state TEXT
        CHECK (receipt_state IN ('withheld', 'queued'))
    """,
    "UPDATE messages SET receipt_state = 'withheld' WHERE direction = 'in' AND is_read = 1",
    """
    CREATE UNIQUE INDEX idx_messages_logical_id
        ON messages (peer_address, sender_address, logical_id) WHERE logical_id IS NOT NULL
    """,
    # One row for every member that a group message was sent to.
    """
    CREATE TABLE message_recipients (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id          INTEGER NOT NULL REFERENCES messages (id) ON DELETE CASCADE,
        address             TEXT NOT NULL,
        display_name        TEXT NOT NULL,
        protocol_message_id TEXT,
        delivery_status     TEXT NOT NULL CHECK (delivery_status IN
            ('PENDING', 'DISCOVERING', 'SENDING', 'DELIVERED', 'FAILED', 'UNKNOWN')),
        error_message       TEXT,
        delivered_at        REAL,
        read_at             REAL,
        UNIQUE (message_id, address)
    )
    """,
    """
    CREATE TABLE groups (
        id              TEXT PRIMARY KEY,
        name            TEXT NOT NULL,
        owner_address   TEXT NOT NULL,
        state           TEXT NOT NULL CHECK (state IN
            ('invited', 'joining', 'active', 'left', 'removed', 'closed')),
        -- The newest membership that the owner has confirmed, and the newest one heard of.
        revision        INTEGER NOT NULL,
        latest_revision INTEGER NOT NULL,
        invitation_id   TEXT,
        member_count    INTEGER NOT NULL,
        created_at      REAL NOT NULL,
        updated_at      REAL NOT NULL
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE group_members (
        group_id       TEXT NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
        address        TEXT NOT NULL,
        display_name   TEXT NOT NULL,
        role           TEXT NOT NULL CHECK (role IN ('owner', 'member')),
        state          TEXT NOT NULL CHECK (state IN
            ('invited', 'active', 'declined', 'expired', 'unsupported', 'left', 'removed')),
        -- Only the owner knows it. An answer to an older invitation is not accepted.
        invitation_id  TEXT,
        added_revision INTEGER,
        updated_at     REAL NOT NULL,
        PRIMARY KEY (group_id, address)
    ) WITHOUT ROWID
    """,
    # Verified group messages that mention a newer membership than the one known here.
    """
    CREATE TABLE held_group_messages (
        id                  INTEGER PRIMARY KEY,
        group_id            TEXT NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
        sender_address      TEXT NOT NULL,
        protocol_message_id TEXT NOT NULL,
        logical_id          TEXT NOT NULL,
        revision            INTEGER NOT NULL,
        content             TEXT NOT NULL,
        note                TEXT,
        sent_at             REAL NOT NULL,
        received_at         REAL NOT NULL,
        UNIQUE (group_id, sender_address, logical_id)
    )
    """,
    # What the program of another user understands. protocol_version 0 means: nothing.
    """
    CREATE TABLE peer_capabilities (
        address          TEXT PRIMARY KEY,
        protocol_version INTEGER NOT NULL,
        features         TEXT NOT NULL,
        updated_at       REAL NOT NULL
    ) WITHOUT ROWID
    """,
    # Control messages that still have to be delivered, such as read receipts.
    """
    CREATE TABLE outbox (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        recipient       TEXT NOT NULL,
        feature         TEXT NOT NULL,
        topic           TEXT,
        payload         BLOB NOT NULL,
        created_at      REAL NOT NULL,
        expires_at      REAL NOT NULL,
        next_attempt_at REAL NOT NULL,
        attempts        INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX idx_outbox_recipient ON outbox (recipient, topic)",
    "CREATE INDEX idx_outbox_next_attempt ON outbox (next_attempt_at)",
    # Hermit 0.1 always announced the address. Contacts of an existing profile rely on that, so
    # it stays on, and the user is told about it once. New profiles start with it off.
    """
    INSERT INTO settings (key, value)
        SELECT added.key, '1'
        FROM (SELECT 'auto_announce' AS key UNION SELECT 'announce_notice') AS added
        WHERE EXISTS (SELECT 1 FROM settings WHERE key = 'lxmf_address' AND value <> '')
    """,
    "DELETE FROM settings WHERE key IN ('reduce_motion', 'grain_enabled', 'startup_animation')",
)

_V3 = (
    # Users whose announcements were received, if the user wants them to be kept. Every network
    # profile has its own database, so there is no column for the profile. Contacts, their names
    # and blocked users are only stored in their own tables.
    """
    CREATE TABLE discovered_peers (
        address        TEXT PRIMARY KEY,
        display_name   TEXT,
        first_seen     REAL NOT NULL,
        last_announced REAL NOT NULL,
        announce_count INTEGER NOT NULL DEFAULT 1,
        hops           INTEGER,
        interface      TEXT
    ) WITHOUT ROWID
    """,
    "CREATE INDEX idx_discovered_last ON discovered_peers (last_announced)",
    # Only filled by the host of a private network. The token itself is never stored in a
    # readable form: "token_hash" recognises it, and "link" is encrypted by the system.
    """
    CREATE TABLE network_invitations (
        id             TEXT PRIMARY KEY,
        number         INTEGER NOT NULL UNIQUE,
        token_hash     BLOB NOT NULL,
        link           BLOB NOT NULL,
        max_uses       INTEGER CHECK (max_uses > 0),
        needs_approval INTEGER NOT NULL CHECK (needs_approval IN (0, 1)),
        created_at     REAL NOT NULL,
        expires_at     REAL,
        revoked_at     REAL
    ) WITHOUT ROWID
    """,
    # The people that the host lets in, bound to the key of their identity.
    """
    CREATE TABLE network_members (
        address       TEXT PRIMARY KEY,
        public_key    BLOB NOT NULL UNIQUE,
        display_name  TEXT NOT NULL,
        state         TEXT NOT NULL CHECK (state IN ('pending', 'active', 'denied', 'removed')),
        invitation_id TEXT REFERENCES network_invitations (id) ON DELETE SET NULL,
        created_at    REAL NOT NULL,
        updated_at    REAL NOT NULL,
        last_seen_at  REAL
    ) WITHOUT ROWID
    """,
    # Who has used an invitation. The number of rows is the number of uses.
    """
    CREATE TABLE invitation_uses (
        invitation_id TEXT NOT NULL REFERENCES network_invitations (id) ON DELETE CASCADE,
        address       TEXT NOT NULL,
        used_at       REAL NOT NULL,
        PRIMARY KEY (invitation_id, address)
    ) WITHOUT ROWID
    """,
    # Earlier versions always put the display name into announcements. Contacts of an existing
    # profile may rely on it, so it stays there until the user changes that.
    """
    INSERT INTO settings (key, value)
        SELECT 'announce_name', '1'
        WHERE EXISTS (SELECT 1 FROM settings WHERE key = 'lxmf_address' AND value <> '')
    """,
)

_V4 = (
    # What a message answers. The original is looked up in the same conversation whenever it is
    # shown, so its content is not stored twice.
    """
    CREATE TABLE message_replies (
        message_id      INTEGER PRIMARY KEY REFERENCES messages (id) ON DELETE CASCADE,
        -- LXMF id of a direct message, or the id of a group message.
        original_id     TEXT NOT NULL,
        -- Author of a group message. NULL for this profile, and always for direct messages.
        original_sender TEXT,
        -- What the author of a received reply claims. Only kept while the original is missing.
        quote           TEXT,
        -- How an outgoing direct reply was transmitted. All attempts have to be the same.
        form            TEXT CHECK (form IN ('fields', 'text'))
    )
    """,
    "CREATE INDEX idx_replies_original ON message_replies (original_id)",
    "ALTER TABLE held_group_messages ADD COLUMN reply_id TEXT",
    "ALTER TABLE held_group_messages ADD COLUMN reply_sender TEXT",
    "ALTER TABLE held_group_messages ADD COLUMN reply_quote TEXT",
)

#: Messages, contacts, groups and settings of one network profile.
MIGRATIONS: tuple[tuple[str, ...], ...] = (_V1, _V2, _V3, _V4)
LATEST_VERSION = len(MIGRATIONS)

_REGISTRY_V1 = (
    """
    CREATE TABLE network_profiles (
        id              TEXT PRIMARY KEY,
        display_name    TEXT NOT NULL,
        mode            TEXT NOT NULL CHECK (mode IN ('public', 'private', 'local_only')),
        state           TEXT NOT NULL CHECK (state IN ('ready', 'left', 'deleting')),
        connection_type TEXT CHECK (connection_type IN ('lan', 'tcp_host', 'tcp_client')),
        network_id      TEXT,
        host            TEXT,
        port            INTEGER CHECK (port BETWEEN 1 AND 65535),
        hosting_enabled INTEGER NOT NULL DEFAULT 0 CHECK (hosting_enabled IN (0, 1)),
        is_owner        INTEGER NOT NULL DEFAULT 0 CHECK (is_owner IN (0, 1)),
        created_at      REAL NOT NULL,
        updated_at      REAL NOT NULL,
        CHECK ((mode = 'private') = (connection_type IS NOT NULL)),
        CHECK ((mode = 'private') = (network_id IS NOT NULL))
    ) WITHOUT ROWID
    """,
    # Encrypted by the operating system. See hermit/core/credentials.py.
    """
    CREATE TABLE network_credentials (
        profile_id TEXT PRIMARY KEY REFERENCES network_profiles (id) ON DELETE CASCADE,
        protection TEXT NOT NULL,
        data       BLOB NOT NULL,
        updated_at REAL NOT NULL
    ) WITHOUT ROWID
    """,
    # Preferences of the whole application, such as its appearance.
    "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
)

_REGISTRY_V2 = (
    # SQLite cannot change a CHECK constraint, so the table is built again. The passwords refer
    # to it and would be deleted together with the old table. They are moved first.
    "ALTER TABLE network_profiles RENAME TO old_profiles",
    """
    CREATE TABLE network_profiles (
        id              TEXT PRIMARY KEY,
        display_name    TEXT NOT NULL,
        mode            TEXT NOT NULL CHECK (mode IN ('public', 'private', 'local_only')),
        state           TEXT NOT NULL CHECK (state IN ('ready', 'joining', 'left', 'deleting')),
        connection_type TEXT CHECK (connection_type IN
            ('lan', 'tcp_host', 'tcp_client', 'onion_host')),
        transport       TEXT NOT NULL DEFAULT 'direct' CHECK (transport IN ('direct', 'tor')),
        access          TEXT NOT NULL DEFAULT 'password' CHECK (access IN ('password', 'members')),
        network_id      TEXT,
        host            TEXT,
        port            INTEGER CHECK (port BETWEEN 1 AND 65535),
        host_key        TEXT,
        hosting_enabled INTEGER NOT NULL DEFAULT 0 CHECK (hosting_enabled IN (0, 1)),
        is_owner        INTEGER NOT NULL DEFAULT 0 CHECK (is_owner IN (0, 1)),
        created_at      REAL NOT NULL,
        updated_at      REAL NOT NULL,
        CHECK ((mode = 'private') = (connection_type IS NOT NULL)),
        CHECK ((mode = 'private') = (network_id IS NOT NULL)),
        -- An onion service without Tor is impossible, and local interfaces never use Tor.
        CHECK (connection_type IS NOT 'onion_host' OR transport = 'tor'),
        CHECK (transport = 'direct' OR
            (mode <> 'local_only' AND connection_type IS NOT 'lan'
                AND connection_type IS NOT 'tcp_host'))
    ) WITHOUT ROWID
    """,
    """
    INSERT INTO network_profiles (id, display_name, mode, state, connection_type, network_id,
            host, port, hosting_enabled, is_owner, created_at, updated_at)
        SELECT id, display_name, mode, state, connection_type, network_id,
            host, port, hosting_enabled, is_owner, created_at, updated_at
        FROM old_profiles
    """,
    # Passwords, onion keys and invitations that were not accepted yet. All of them are
    # encrypted by the operating system. See hermit/core/credentials.py.
    """
    CREATE TABLE network_secrets (
        profile_id TEXT NOT NULL REFERENCES network_profiles (id) ON DELETE CASCADE,
        kind       TEXT NOT NULL CHECK (kind IN ('password', 'onion_key', 'invitation')),
        protection TEXT NOT NULL,
        data       BLOB NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (profile_id, kind)
    ) WITHOUT ROWID
    """,
    """
    INSERT INTO network_secrets (profile_id, kind, protection, data, updated_at)
        SELECT profile_id, 'password', protection, data, updated_at FROM network_credentials
    """,
    "DROP TABLE network_credentials",
    "DROP TABLE old_profiles",
)

#: The network profiles of this installation.
REGISTRY_MIGRATIONS: tuple[tuple[str, ...], ...] = (_REGISTRY_V1, _REGISTRY_V2)


def migrate(
    connection: sqlite3.Connection,
    migrations: tuple[tuple[str, ...], ...] | None = None,
    before_change: Callable[[int], None] | None = None,
) -> int:
    """Bring the schema to the latest version and return the previous version.

    ``before_change`` is called once with the old version if a database that already contains
    data is about to be changed.
    """
    migrations = MIGRATIONS if migrations is None else migrations
    latest = len(migrations)
    found = connection.execute("PRAGMA user_version").fetchone()[0]
    if found > latest:
        raise StorageError(
            "The message database was created by a newer version of Hermit. "
            "Install that version to open it."
        )
    if 0 < found < latest and before_change is not None:
        before_change(found)
    for version in range(found + 1, latest + 1):
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in migrations[version - 1]:
                connection.execute(statement)
            # PRAGMA does not accept bound parameters. The value is a local integer.
            connection.execute(f"PRAGMA user_version = {version:d}")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")
        log.info("Database migrated to schema version %d", version)
    return found
