"""Typed access to the database tables."""

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from hermit.core.protocol import Support
from hermit.models.contact import BlockedUser, Contact, ContactState
from hermit.models.group import GroupState, conversation_of
from hermit.models.message import (
    Conversation,
    DeliveryStatus,
    Direction,
    GroupProgress,
    Message,
    ReceiptState,
)
from hermit.storage.database import Database

_LOCAL_TIME = "COALESCE(received_at, created_at)"
#: A message, and the numbers of its recipients if it was sent to a group.
_MESSAGES = """
    SELECT m.*, CASE WHEN m.direction = 'out' AND m.logical_id IS NOT NULL THEN (
        SELECT json_array(
            COUNT(*),
            COALESCE(SUM(delivery_status = 'DELIVERED'), 0),
            COALESCE(SUM(read_at IS NOT NULL), 0),
            COALESCE(SUM(delivery_status IN ('PENDING', 'DISCOVERING', 'SENDING')), 0))
        FROM message_recipients WHERE message_id = m.id
    ) END AS progress
    FROM messages m
"""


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
        row = self._db.query_one(f"{_MESSAGES} WHERE m.id = ?", (message_id,))
        return _message(row) if row else None

    def add_outgoing(
        self,
        peer: str,
        content: str,
        now: float,
        logical_id: str | None = None,
        revision: int | None = None,
    ) -> Message:
        """The last two values belong to group messages."""
        row_id = self._db.insert(
            "INSERT INTO messages (peer_address, direction, content, created_at, "
            "delivery_status, is_read, logical_id, membership_revision) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (peer, Direction.OUTGOING, content, now, DeliveryStatus.PENDING, logical_id, revision),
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
        sender: str | None = None,
        logical_id: str | None = None,
        revision: int | None = None,
    ) -> Message | None:
        """Store an incoming message. Returns ``None`` if it is already stored.

        The last three values belong to group messages.
        """
        try:
            row_id = self._db.insert(
                "INSERT INTO messages (protocol_message_id, peer_address, direction, content, "
                "created_at, received_at, error_message, sender_address, logical_id, "
                "membership_revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    protocol_id,
                    peer,
                    Direction.INCOMING,
                    content,
                    sent_at,
                    received_at,
                    note,
                    sender,
                    logical_id,
                    revision,
                ),
            )
        except sqlite3.IntegrityError:
            if self.has_incoming(protocol_id) or self._has_logical(peer, sender, logical_id):
                return None
            raise
        return self.get(row_id)

    def _has_logical(self, peer: str, sender: str | None, logical_id: str | None) -> bool:
        row = self._db.query_one(
            "SELECT 1 FROM messages WHERE peer_address = ? AND sender_address = ? "
            "AND logical_id = ?",
            (peer, sender, logical_id),
        )
        return row is not None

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
        now: float | None = None,
    ) -> Message | None:
        """Update an outgoing message. A confirmed delivery is final and never replaced.

        ``now`` is stored as the time of the confirmation. Returns the updated message, or
        ``None`` if nothing was changed.
        """
        changed = self._db.execute(
            "UPDATE messages SET delivery_status = ?, error_message = ?, delivered_at = ?, "
            "protocol_message_id = COALESCE(?, protocol_message_id) "
            "WHERE id = ? AND direction = 'out' AND delivery_status <> 'DELIVERED' "
            "AND logical_id IS NULL",
            (
                status,
                error,
                now if status is DeliveryStatus.DELIVERED else None,
                protocol_id,
                message_id,
            ),
        )
        return self.get(message_id) if changed else None

    def restart(self, message_id: int) -> Message | None:
        """Set a failed or uncertain message back to PENDING.

        Returns ``None`` if the message is not in a state that allows a retry, so a double
        click cannot start two attempts.
        """
        changed = self._db.execute(
            "UPDATE messages SET delivery_status = 'PENDING', error_message = NULL "
            "WHERE id = ? AND direction = 'out' AND delivery_status IN ('FAILED', 'UNKNOWN') "
            "AND logical_id IS NULL",
            (message_id,),
        )
        return self.get(message_id) if changed else None

    def resolve_interrupted(self, not_sent_reason: str, unknown_reason: str) -> int:
        """Give direct messages from a previous session a truthful final state."""
        with self._db.transaction():
            unsent = self._db.execute(
                "UPDATE messages SET delivery_status = 'FAILED', error_message = ? "
                "WHERE delivery_status IN ('PENDING', 'DISCOVERING') AND logical_id IS NULL",
                (not_sent_reason,),
            )
            uncertain = self._db.execute(
                "UPDATE messages SET delivery_status = 'UNKNOWN', error_message = ? "
                "WHERE delivery_status = 'SENDING' AND logical_id IS NULL",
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
            f"{_MESSAGES} WHERE m.peer_address = ? {condition} "
            f"ORDER BY {_LOCAL_TIME} DESC, id DESC LIMIT ?",
            (*parameters, limit),
        )
        return [_message(row) for row in reversed(rows)]

    def mark_read(self, peer: str) -> int:
        return self._db.execute(
            "UPDATE messages SET is_read = 1 WHERE peer_address = ? AND is_read = 0", (peer,)
        )

    # --- Read receipts ----------------------------------------------------------------------------

    def without_receipt(self, message_ids: Iterable[int]) -> list[Message]:
        """Those of the incoming messages about whose receipt nothing was decided yet."""
        rows = self._db.query(
            f"{_MESSAGES} WHERE m.id IN (SELECT value FROM json_each(?)) "  # noqa: S608
            "AND direction = 'in' AND receipt_state IS NULL ORDER BY id",
            (json.dumps(list(message_ids)),),
        )
        return [_message(row) for row in rows]

    def set_receipt_state(self, message_ids: Sequence[int], state: ReceiptState) -> None:
        self._db.execute(
            "UPDATE messages SET receipt_state = ? "
            "WHERE id IN (SELECT value FROM json_each(?)) AND receipt_state IS NULL",
            (state, json.dumps(list(message_ids))),
        )

    def mark_read_by_peer(
        self, peer: str, protocol_ids: Sequence[str], now: float
    ) -> list[Message]:
        """Store a read receipt of ``peer``. Return the messages that were changed.

        Whoever has read a message has also received it, even if the confirmation was lost.
        """
        with self._db.transaction():
            rows = self._db.query(
                "SELECT id FROM messages WHERE direction = 'out' AND read_at IS NULL "
                "AND peer_address = ? AND protocol_message_id IN (SELECT value FROM json_each(?))",
                (peer, json.dumps(list(protocol_ids))),
            )
            ids = [row["id"] for row in rows]
            self._db.execute(
                "UPDATE messages SET read_at = ?, delivered_at = COALESCE(delivered_at, ?), "
                "delivery_status = 'DELIVERED', error_message = NULL "
                "WHERE id IN (SELECT value FROM json_each(?))",
                (now, now, json.dumps(ids)),
            )
            messages = [self.get(message_id) for message_id in ids]
        return [message for message in messages if message is not None]

    def unread_count(self, peer: str) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM messages WHERE peer_address = ? AND is_read = 0", (peer,)
        )
        return row["n"] if row else 0

    def delete_conversation(self, peer: str) -> int:
        return self._db.execute("DELETE FROM messages WHERE peer_address = ?", (peer,))

    def conversations(self) -> list[Conversation]:
        """All contacts and groups plus every address with history, most recent first.

        Blocked users are left out. History without a contact stays visible so that
        removing a contact never hides messages.
        """
        rows = self._db.query(
            f"""
            WITH peers AS (
                SELECT lxmf_address AS address FROM contacts
                UNION SELECT ? || id FROM groups
                UNION SELECT DISTINCT peer_address FROM messages
            )
            SELECT p.address, COALESCE(g.name, c.display_name) AS name, c.contact_state,
                   g.state AS group_state, g.member_count,
                   COALESCE(sc.display_name, sm.display_name) AS last_sender,
                   m.content, m.direction, m.error_message,
                   COALESCE(m.received_at, m.created_at, g.created_at) AS last_time,
                   (SELECT COUNT(*) FROM messages u
                     WHERE u.peer_address = p.address AND u.is_read = 0) AS unread
            FROM peers p
            LEFT JOIN contacts c ON c.lxmf_address = p.address
            LEFT JOIN groups g ON ? || g.id = p.address
            LEFT JOIN messages m ON m.id = (
                SELECT id FROM messages WHERE peer_address = p.address
                ORDER BY {_LOCAL_TIME} DESC, id DESC LIMIT 1)
            LEFT JOIN contacts sc
                ON sc.lxmf_address = m.sender_address AND sc.contact_state = 'accepted'
            LEFT JOIN group_members sm ON sm.group_id = g.id AND sm.address = m.sender_address
            WHERE p.address NOT IN (SELECT address FROM blocked_users)
            ORDER BY last_time IS NULL, last_time DESC, name COLLATE NOCASE
            """,  # noqa: S608 - only a local constant is interpolated
            (conversation_of(""), conversation_of("")),
        )
        return [
            Conversation(
                peer_address=row["address"],
                display_name=row["name"],
                contact_state=ContactState(row["contact_state"]) if row["contact_state"] else None,
                last_message=(row["content"] or row["error_message"]) if row["direction"] else None,
                last_direction=Direction(row["direction"]) if row["direction"] else None,
                last_time=row["last_time"],
                unread_count=row["unread"],
                group_state=GroupState(row["group_state"]) if row["group_state"] else None,
                member_count=row["member_count"],
                last_sender=row["last_sender"],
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


class PeerCapabilityRepository:
    """What the programs of other users understand."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, address: str) -> tuple[Support, float] | None:
        """Return the capabilities, and when they were learned."""
        row = self._db.query_one("SELECT * FROM peer_capabilities WHERE address = ?", (address,))
        if row is None:
            return None
        features = frozenset(row["features"].split())
        return Support(row["protocol_version"], features), row["updated_at"]

    def save(self, address: str, support: Support, now: float) -> None:
        self._db.execute(
            "INSERT INTO peer_capabilities (address, protocol_version, features, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (address) DO UPDATE SET "
            "protocol_version = excluded.protocol_version, features = excluded.features, "
            "updated_at = excluded.updated_at",
            (address, support.version, " ".join(sorted(support.features)), now),
        )

    def forget(self, address: str) -> None:
        self._db.execute("DELETE FROM peer_capabilities WHERE address = ?", (address,))


@dataclass(frozen=True, slots=True)
class OutboxEntry:
    """An event that has to be delivered to one recipient."""

    id: int
    recipient: str
    feature: str
    payload: bytes
    created_at: float
    #: Number of attempts, including one that is under way.
    attempts: int


class OutboxRepository:
    """Events that still have to be delivered."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def add(
        self,
        recipient: str,
        feature: str,
        topic: str | None,
        payload: bytes,
        created_at: float,
        expires_at: float,
        next_attempt_at: float,
    ) -> int:
        return self._db.insert(
            "INSERT INTO outbox (recipient, feature, topic, payload, created_at, expires_at, "
            "next_attempt_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (recipient, feature, topic, payload, created_at, expires_at, next_attempt_at),
        )

    def has(self, recipient: str, topic: str) -> bool:
        return self._one("recipient = ? AND topic = ? LIMIT 1", (recipient, topic)) is not None

    def unsent(self, recipient: str, topic: str) -> OutboxEntry | None:
        return self._one(
            "recipient = ? AND topic = ? AND attempts = 0 ORDER BY id DESC LIMIT 1",
            (recipient, topic),
        )

    def change(self, entry_id: int, payload: bytes) -> None:
        self._db.execute(
            "UPDATE outbox SET payload = ? WHERE id = ? AND attempts = 0", (payload, entry_id)
        )

    def begin_attempt(self, entry_id: int, next_attempt_at: float) -> OutboxEntry | None:
        with self._db.transaction():
            self._db.execute(
                "UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ? WHERE id = ?",
                (next_attempt_at, entry_id),
            )
            return self._one("id = ?", (entry_id,))

    def postpone(self, entry_id: int, next_attempt_at: float) -> None:
        self._db.execute(
            "UPDATE outbox SET next_attempt_at = ? WHERE id = ?", (next_attempt_at, entry_id)
        )

    def hasten(self, recipient: str, next_attempt_at: float) -> None:
        self._db.execute(
            "UPDATE outbox SET next_attempt_at = ? "
            "WHERE recipient = ? AND attempts > 0 AND next_attempt_at > ?",
            (next_attempt_at, recipient, next_attempt_at),
        )

    def due(self, now: float) -> list[OutboxEntry]:
        return self._all("next_attempt_at <= ? AND expires_at > ? ORDER BY id", (now, now))

    def expired(self, now: float) -> list[OutboxEntry]:
        return self._all("expires_at <= ?", (now,))

    def next_attempt_after(self, now: float) -> float | None:
        row = self._db.query_one(
            "SELECT MIN(next_attempt_at) AS at FROM outbox WHERE next_attempt_at > ?", (now,)
        )
        return row["at"] if row else None

    def waiting_recipients(self) -> list[str]:
        """Recipients of events that were already tried without success."""
        rows = self._db.query("SELECT DISTINCT recipient FROM outbox WHERE attempts > 0")
        return [row["recipient"] for row in rows]

    def remove(self, entry_id: int) -> None:
        self._db.execute("DELETE FROM outbox WHERE id = ?", (entry_id,))

    def remove_topic(self, recipient: str, topic: str) -> None:
        self._db.execute("DELETE FROM outbox WHERE recipient = ? AND topic = ?", (recipient, topic))

    def discard(self, recipient: str | None, feature: str | None) -> None:
        self._db.execute(
            "DELETE FROM outbox WHERE (? IS NULL OR recipient = ?) AND (? IS NULL OR feature = ?)",
            (recipient, recipient, feature, feature),
        )

    def _one(self, condition: str, parameters: Sequence[object]) -> OutboxEntry | None:
        entries = self._all(condition, parameters)
        return entries[0] if entries else None

    def _all(self, condition: str, parameters: Sequence[object]) -> list[OutboxEntry]:
        """``condition`` is always a constant of this class."""
        rows = self._db.query(f"SELECT * FROM outbox WHERE {condition}", parameters)  # noqa: S608
        return [
            OutboxEntry(
                id=row["id"],
                recipient=row["recipient"],
                feature=row["feature"],
                payload=row["payload"],
                created_at=row["created_at"],
                attempts=row["attempts"],
            )
            for row in rows
        ]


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
        delivered_at=row["delivered_at"],
        read_at=row["read_at"],
        sender_address=row["sender_address"],
        logical_id=row["logical_id"],
        membership_revision=row["membership_revision"],
        progress=GroupProgress(*json.loads(row["progress"])) if row["progress"] else None,
    )
