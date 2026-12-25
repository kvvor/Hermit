"""Typed access to the database tables."""

import sqlite3

from hermit.models.contact import BlockedUser, Contact, ContactState
from hermit.models.message import Conversation, DeliveryStatus, Direction, Message
from hermit.storage.database import Database

_LOCAL_TIME = "COALESCE(received_at, created_at)"


class SettingsRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, key: str) -> str | None:
        row = self._db.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else None

    def set_many(self, values: dict[str, str]) -> None:
        with self._db.transaction():
            for key, value in values.items():
                self._db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )


class ContactRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def by_address(self, address: str) -> Contact | None:
        row = self._db.query_one("SELECT * FROM contacts WHERE lxmf_address = ?", (address,))
        return _contact(row) if row else None

    def with_state(self, state: ContactState) -> list[Contact]:
        rows = self._db.query(
            "SELECT * FROM contacts WHERE contact_state = ? ORDER BY display_name, id", (state,)
        )
        return [_contact(row) for row in rows]

    def count_strangers(self) -> int:
        """Entries that were created by incoming messages and not by the user."""
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM contacts WHERE contact_state = 'request' OR is_automatic"
        )
        return row["n"] if row else 0

    def save(
        self,
        address: str,
        name: str,
        state: ContactState,
        now: float,
        *,
        is_automatic: bool = False,
    ) -> Contact:
        """Insert the contact, or update its name and state if the address exists."""
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO contacts (lxmf_address, display_name, created_at, updated_at, "
                "contact_state, is_automatic) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (lxmf_address) DO UPDATE SET display_name = excluded.display_name, "
                "updated_at = excluded.updated_at, contact_state = excluded.contact_state, "
                "is_automatic = excluded.is_automatic",
                (address, name, now, now, state, is_automatic),
            )
            contact = self.by_address(address)
        assert contact is not None
        return contact

    def delete(self, address: str) -> bool:
        return self._db.execute("DELETE FROM contacts WHERE lxmf_address = ?", (address,)) > 0


class BlockedUserRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, address: str, now: float) -> None:
        self._db.execute(
            "INSERT INTO blocked_users (address, created_at) VALUES (?, ?) "
            "ON CONFLICT (address) DO NOTHING",
            (address, now),
        )

    def remove(self, address: str) -> None:
        self._db.execute("DELETE FROM blocked_users WHERE address = ?", (address,))

    def contains(self, address: str) -> bool:
        row = self._db.query_one("SELECT 1 FROM blocked_users WHERE address = ?", (address,))
        return row is not None

    def all(self) -> list[BlockedUser]:
        rows = self._db.query(
            "SELECT b.address, b.created_at, c.display_name FROM blocked_users b "
            "LEFT JOIN contacts c "
            "ON c.lxmf_address = b.address AND c.contact_state = 'accepted' "
            "ORDER BY c.display_name IS NULL, c.display_name COLLATE NOCASE, b.address"
        )
        return [BlockedUser(row["address"], row["display_name"], row["created_at"]) for row in rows]


class MessageRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, message_id: int) -> Message | None:
        row = self._db.query_one("SELECT * FROM messages WHERE id = ?", (message_id,))
        return _message(row) if row else None

    def add_outgoing(self, peer: str, content: str, now: float) -> Message:
        row_id = self._db.insert(
            "INSERT INTO messages "
            "(peer_address, direction, content, created_at, delivery_status, is_read) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            (peer, Direction.OUTGOING, content, now, DeliveryStatus.PENDING),
        )
        message = self.get(row_id)
        assert message is not None
        return message

    def add_incoming(
        self,
        peer: str,
        protocol_id: str,
        content: str,
        note: str | None,
        sent_at: float,
        received_at: float,
    ) -> Message | None:
        """Store an incoming message. Returns ``None`` if it is already stored."""
        try:
            row_id = self._db.insert(
                "INSERT INTO messages (protocol_message_id, peer_address, direction, content, "
                "created_at, received_at, error_message) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (protocol_id, peer, Direction.INCOMING, content, sent_at, received_at, note),
            )
        except sqlite3.IntegrityError:
            if self.has_incoming(protocol_id):
                return None
            raise
        return self.get(row_id)

    def has_incoming(self, protocol_id: str) -> bool:
        row = self._db.query_one(
            "SELECT 1 FROM messages WHERE direction = 'in' AND protocol_message_id = ?",
            (protocol_id,),
        )
        return row is not None

    def set_status(
        self,
        message_id: int,
        status: DeliveryStatus,
        error: str | None = None,
        protocol_id: str | None = None,
    ) -> Message | None:
        """Update an outgoing message. A confirmed delivery is final and never replaced.

        Returns the updated message, or ``None`` if nothing was changed.
        """
        changed = self._db.execute(
            "UPDATE messages SET delivery_status = ?, error_message = ?, "
            "protocol_message_id = COALESCE(?, protocol_message_id) "
            "WHERE id = ? AND direction = 'out' AND delivery_status <> 'DELIVERED'",
            (status, error, protocol_id, message_id),
        )
        return self.get(message_id) if changed else None

    def restart(self, message_id: int) -> Message | None:
        """Set a failed or uncertain message back to PENDING.

        Returns ``None`` if the message is not in a state that allows a retry, so a double
        click cannot start two attempts.
        """
        changed = self._db.execute(
            "UPDATE messages SET delivery_status = 'PENDING', error_message = NULL "
            "WHERE id = ? AND direction = 'out' AND delivery_status IN ('FAILED', 'UNKNOWN')",
            (message_id,),
        )
        return self.get(message_id) if changed else None

    def resolve_interrupted(self, not_sent_reason: str, unknown_reason: str) -> int:
        """Give messages from a previous session a truthful final state."""
        with self._db.transaction():
            unsent = self._db.execute(
                "UPDATE messages SET delivery_status = 'FAILED', error_message = ? "
                "WHERE delivery_status IN ('PENDING', 'DISCOVERING')",
                (not_sent_reason,),
            )
            uncertain = self._db.execute(
                "UPDATE messages SET delivery_status = 'UNKNOWN', error_message = ? "
                "WHERE delivery_status = 'SENDING'",
                (unknown_reason,),
            )
        return unsent + uncertain

    def page(self, peer: str, limit: int, before: Message | None = None) -> list[Message]:
        """Return up to ``limit`` messages, oldest first, ending just before ``before``."""
        condition, parameters = "", [peer]
        if before is not None:
            condition = f"AND ({_LOCAL_TIME}, id) < (?, ?)"
            parameters += [before.local_time, before.id]
        rows = self._db.query(
            f"SELECT * FROM messages WHERE peer_address = ? {condition} "  # noqa: S608
            f"ORDER BY {_LOCAL_TIME} DESC, id DESC LIMIT ?",
            (*parameters, limit),
        )
        return [_message(row) for row in reversed(rows)]

    def mark_read(self, peer: str) -> int:
        return self._db.execute(
            "UPDATE messages SET is_read = 1 WHERE peer_address = ? AND is_read = 0", (peer,)
        )

    def unread_count(self, peer: str) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM messages WHERE peer_address = ? AND is_read = 0", (peer,)
        )
        return row["n"] if row else 0

    def delete_conversation(self, peer: str) -> int:
        return self._db.execute("DELETE FROM messages WHERE peer_address = ?", (peer,))

    def conversations(self) -> list[Conversation]:
        """All contacts plus every address with history, most recent first.

        Blocked users are left out. History without a contact stays visible so that
        removing a contact never hides messages.
        """
        rows = self._db.query(
            f"""
            WITH peers AS (
                SELECT lxmf_address AS address FROM contacts
                UNION SELECT DISTINCT peer_address FROM messages
            )
            SELECT p.address, c.display_name, c.contact_state,
                   m.content, m.direction, m.error_message,
                   COALESCE(m.received_at, m.created_at) AS last_time,
                   (SELECT COUNT(*) FROM messages u
                     WHERE u.peer_address = p.address AND u.is_read = 0) AS unread
            FROM peers p
            LEFT JOIN contacts c ON c.lxmf_address = p.address
            LEFT JOIN messages m ON m.id = (
                SELECT id FROM messages WHERE peer_address = p.address
                ORDER BY {_LOCAL_TIME} DESC, id DESC LIMIT 1)
            WHERE p.address NOT IN (SELECT address FROM blocked_users)
            ORDER BY last_time IS NULL, last_time DESC, c.display_name COLLATE NOCASE
            """  # noqa: S608 - only a local constant is interpolated
        )
        return [
            Conversation(
                peer_address=row["address"],
                display_name=row["display_name"],
                contact_state=ContactState(row["contact_state"]) if row["contact_state"] else None,
                last_message=(row["content"] or row["error_message"]) if row["direction"] else None,
                last_direction=Direction(row["direction"]) if row["direction"] else None,
                last_time=row["last_time"],
                unread_count=row["unread"],
            )
            for row in rows
        ]


class QuarantineRepository:
    """Messages that wait until the identity of their sender is known."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, protocol_id: str, source: str, raw: bytes, now: float) -> bool:
        return (
            self._db.execute(
                "INSERT INTO quarantine (protocol_message_id, source_address, raw, received_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (protocol_message_id) DO NOTHING",
                (protocol_id, source, raw, now),
            )
            > 0
        )

    def from_source(self, source: str) -> list[tuple[int, bytes, float]]:
        rows = self._db.query(
            "SELECT id, raw, received_at FROM quarantine WHERE source_address = ? ORDER BY id",
            (source,),
        )
        return [(row["id"], row["raw"], row["received_at"]) for row in rows]

    def sources(self) -> list[str]:
        rows = self._db.query("SELECT DISTINCT source_address FROM quarantine")
        return [row["source_address"] for row in rows]

    def remove(self, entry_id: int) -> None:
        self._db.execute("DELETE FROM quarantine WHERE id = ?", (entry_id,))

    def remove_source(self, source: str) -> int:
        return self._db.execute("DELETE FROM quarantine WHERE source_address = ?", (source,))

    def count(self, source: str | None = None) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM quarantine WHERE ? IS NULL OR source_address = ?",
            (source, source),
        )
        return row["n"] if row else 0

    def remove_older_than(self, cutoff: float) -> int:
        return self._db.execute("DELETE FROM quarantine WHERE received_at < ?", (cutoff,))


def _contact(row: sqlite3.Row) -> Contact:
    return Contact(
        id=row["id"],
        lxmf_address=row["lxmf_address"],
        display_name=row["display_name"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        state=ContactState(row["contact_state"]),
    )


def _message(row: sqlite3.Row) -> Message:
    status = row["delivery_status"]
    return Message(
        id=row["id"],
        protocol_message_id=row["protocol_message_id"],
        peer_address=row["peer_address"],
        direction=Direction(row["direction"]),
        content=row["content"],
        created_at=row["created_at"],
        received_at=row["received_at"],
        delivery_status=DeliveryStatus(status) if status else None,
        error_message=row["error_message"],
        is_read=bool(row["is_read"]),
    )
