"""Typed access to the tables of groups."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from hermit.models.group import Group, GroupMember, GroupState, MemberRole, MemberState
from hermit.models.message import DeliveryStatus, MessageRecipient, Reference
from hermit.storage.database import Database


class GroupRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, group_id: str) -> Group | None:
        row = self._db.query_one("SELECT * FROM groups WHERE id = ?", (group_id,))
        return _group(row) if row else None

    def with_state(self, *states: GroupState) -> list[Group]:
        rows = self._db.query(
            "SELECT * FROM groups WHERE state IN (SELECT value FROM json_each(?)) "
            "ORDER BY name COLLATE NOCASE, id",
            (json.dumps(states),),
        )
        return [_group(row) for row in rows]

    def save(self, group: Group) -> None:
        self._db.execute(
            "INSERT INTO groups (id, name, owner_address, state, revision, latest_revision, "
            "invitation_id, member_count, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
            "name = excluded.name, state = excluded.state, revision = excluded.revision, "
            "latest_revision = excluded.latest_revision, invitation_id = excluded.invitation_id, "
            "member_count = excluded.member_count, updated_at = excluded.updated_at",
            (
                group.id,
                group.name,
                group.owner_address,
                group.state,
                group.revision,
                group.latest_revision,
                group.invitation_id,
                group.member_count,
                group.created_at,
                group.updated_at,
            ),
        )

    def delete(self, group_id: str) -> None:
        """Members and held messages are deleted with it."""
        self._db.execute("DELETE FROM groups WHERE id = ?", (group_id,))

    # --- Members ----------------------------------------------------------------------------------

    def members(self, group_id: str, *states: MemberState) -> list[GroupMember]:
        """The owner first, then by name. Without ``states``, former members are included."""
        rows = self._db.query(
            "SELECT * FROM group_members WHERE group_id = ? "
            "AND (? = '[]' OR state IN (SELECT value FROM json_each(?))) "
            "ORDER BY role <> 'owner', display_name COLLATE NOCASE, address",
            (group_id, json.dumps(states), json.dumps(states)),
        )
        return [_member(row) for row in rows]

    def member(self, group_id: str, address: str) -> GroupMember | None:
        row = self._db.query_one(
            "SELECT * FROM group_members WHERE group_id = ? AND address = ?", (group_id, address)
        )
        return _member(row) if row else None

    def save_member(self, member: GroupMember, now: float) -> None:
        self._db.execute(
            "INSERT INTO group_members (group_id, address, display_name, role, state, "
            "invitation_id, added_revision, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (group_id, address) DO UPDATE SET display_name = excluded.display_name, "
            "role = excluded.role, state = excluded.state, "
            "invitation_id = excluded.invitation_id, added_revision = excluded.added_revision, "
            "updated_at = excluded.updated_at",
            (
                member.group_id,
                member.address,
                member.display_name,
                member.role,
                member.state,
                member.invitation_id,
                member.added_revision,
                now,
            ),
        )

    def shares_group_with(self, address: str) -> bool:
        """True for members and invited users of the groups in which this profile takes part."""
        row = self._db.query_one(
            "SELECT 1 FROM group_members m JOIN groups g ON g.id = m.group_id "
            "WHERE m.address = ? AND m.state IN ('invited', 'active') "
            "AND g.state IN ('joining', 'active')",
            (address,),
        )
        return row is not None


@dataclass(frozen=True, slots=True)
class HeldMessage:
    """A verified group message whose author may be a member that is not known here yet."""

    id: int
    group_id: str
    sender_address: str
    protocol_message_id: str
    logical_id: str
    revision: int
    content: str
    note: str | None
    sent_at: float
    received_at: float
    reply_id: str | None = None
    reply_sender: str | None = None
    reply_quote: str | None = None

    @property
    def reply_to(self) -> Reference | None:
        if self.reply_id is None:
            return None
        return Reference(self.reply_id, self.reply_sender, self.reply_quote)


class HeldMessageRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, message: HeldMessage) -> bool:
        """``message.id`` is ignored. Returns ``False`` if the message is already there."""
        changed = self._db.execute(
            "INSERT INTO held_group_messages (group_id, sender_address, protocol_message_id, "
            "logical_id, revision, content, note, sent_at, received_at, reply_id, reply_sender, "
            "reply_quote) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (
                message.group_id,
                message.sender_address,
                message.protocol_message_id,
                message.logical_id,
                message.revision,
                message.content,
                message.note,
                message.sent_at,
                message.received_at,
                message.reply_id,
                message.reply_sender,
                message.reply_quote,
            ),
        )
        return changed > 0

    def of_group(self, group_id: str) -> list[HeldMessage]:
        rows = self._db.query(
            "SELECT * FROM held_group_messages WHERE group_id = ? ORDER BY id", (group_id,)
        )
        return [HeldMessage(**dict(row)) for row in rows]

    def count(self, group_id: str, sender: str | None = None) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM held_group_messages "
            "WHERE group_id = ? AND (? IS NULL OR sender_address = ?)",
            (group_id, sender, sender),
        )
        return row["n"] if row else 0

    def remove(self, entry_id: int) -> None:
        self._db.execute("DELETE FROM held_group_messages WHERE id = ?", (entry_id,))

    def remove_group(self, group_id: str) -> None:
        self._db.execute("DELETE FROM held_group_messages WHERE group_id = ?", (group_id,))

    def remove_older_than(self, cutoff: float) -> int:
        return self._db.execute("DELETE FROM held_group_messages WHERE received_at < ?", (cutoff,))


class RecipientRepository:
    """The deliveries of one group message to each member.

    The status of the message itself is a summary. It is updated together with every delivery.
    """

    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, message_id: int, address: str, display_name: str) -> int:
        return self._db.insert(
            "INSERT INTO message_recipients (message_id, address, display_name, delivery_status) "
            "VALUES (?, ?, ?, ?)",
            (message_id, address, display_name, DeliveryStatus.PENDING),
        )

    def of_message(self, message_id: int) -> list[MessageRecipient]:
        rows = self._db.query(
            "SELECT * FROM message_recipients WHERE message_id = ? "
            "ORDER BY display_name COLLATE NOCASE, address",
            (message_id,),
        )
        return [_recipient(row) for row in rows]

    def set_status(
        self,
        recipient_id: int,
        status: DeliveryStatus,
        error: str | None,
        protocol_id: str | None,
        now: float,
    ) -> bool:
        """A confirmed delivery is final and never replaced."""
        with self._db.transaction():
            changed = self._db.execute(
                "UPDATE message_recipients SET delivery_status = ?, error_message = ?, "
                "delivered_at = ?, protocol_message_id = COALESCE(?, protocol_message_id) "
                "WHERE id = ? AND delivery_status <> 'DELIVERED'",
                (
                    status,
                    error,
                    now if status is DeliveryStatus.DELIVERED else None,
                    protocol_id,
                    recipient_id,
                ),
            )
            if changed:
                self._summarise(
                    "SELECT message_id FROM message_recipients WHERE id = ?", recipient_id
                )
        return changed > 0

    def restart(self, recipient_id: int) -> bool:
        """Set a failed or uncertain delivery back to PENDING."""
        with self._db.transaction():
            changed = self._db.execute(
                "UPDATE message_recipients SET delivery_status = 'PENDING', error_message = NULL "
                "WHERE id = ? AND delivery_status IN ('FAILED', 'UNKNOWN')",
                (recipient_id,),
            )
            if changed:
                self._summarise(
                    "SELECT message_id FROM message_recipients WHERE id = ?", recipient_id
                )
        return changed > 0

    def mark_read(
        self, conversation: str, address: str, logical_ids: Sequence[str], now: float
    ) -> list[int]:
        """Store a read receipt of one recipient. Return the ids of the changed messages."""
        with self._db.transaction():
            rows = self._db.query(
                "SELECT r.id, r.message_id FROM message_recipients r "
                "JOIN messages m ON m.id = r.message_id "
                "WHERE m.peer_address = ? AND m.direction = 'out' AND r.address = ? "
                "AND r.read_at IS NULL AND m.logical_id IN (SELECT value FROM json_each(?))",
                (conversation, address, json.dumps(list(logical_ids))),
            )
            for row in rows:
                self._db.execute(
                    "UPDATE message_recipients SET read_at = ?, "
                    "delivered_at = COALESCE(delivered_at, ?), delivery_status = 'DELIVERED', "
                    "error_message = NULL WHERE id = ?",
                    (now, now, row["id"]),
                )
                self._summarise("SELECT ?", row["message_id"])
        return [row["message_id"] for row in rows]

    def resolve_interrupted(self, not_sent_reason: str, unknown_reason: str) -> int:
        """Give deliveries from a previous session a truthful final state."""
        with self._db.transaction():
            unfinished = self._db.query(
                "SELECT DISTINCT message_id FROM message_recipients "
                "WHERE delivery_status IN ('PENDING', 'DISCOVERING', 'SENDING')"
            )
            self._db.execute(
                "UPDATE message_recipients SET "
                "error_message = CASE delivery_status WHEN 'SENDING' THEN ? ELSE ? END, "
                "delivery_status = "
                "CASE delivery_status WHEN 'SENDING' THEN 'UNKNOWN' ELSE 'FAILED' END "
                "WHERE delivery_status IN ('PENDING', 'DISCOVERING', 'SENDING')",
                (unknown_reason, not_sent_reason),
            )
            for row in unfinished:
                self._summarise("SELECT ?", row["message_id"])
        return len(unfinished)

    def _summarise(self, which_message: str, parameter: int) -> None:
        """Derive the status of a message from its deliveries.

        It is only delivered or read if that is true for every recipient. As long as one
        delivery is under way, the message is as well. ``which_message`` is a constant.
        """
        self._db.execute(
            f"""
            WITH r AS (SELECT * FROM message_recipients WHERE message_id = ({which_message}))
            UPDATE messages SET
                delivery_status = CASE
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivery_status = 'SENDING')
                        THEN 'SENDING'
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivery_status = 'DISCOVERING')
                        THEN 'DISCOVERING'
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivery_status = 'PENDING')
                        THEN 'PENDING'
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivery_status = 'FAILED')
                        THEN 'FAILED'
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivery_status = 'UNKNOWN')
                        THEN 'UNKNOWN'
                    ELSE 'DELIVERED' END,
                delivered_at = CASE
                    WHEN EXISTS (SELECT 1 FROM r WHERE delivered_at IS NULL) THEN NULL
                    ELSE (SELECT MAX(delivered_at) FROM r) END,
                read_at = CASE
                    WHEN EXISTS (SELECT 1 FROM r WHERE read_at IS NULL) THEN NULL
                    ELSE (SELECT MAX(read_at) FROM r) END
            WHERE id = ({which_message})
            """,  # noqa: S608 - only constants of this class are interpolated
            (parameter, parameter),
        )


def _group(row: sqlite3.Row) -> Group:
    return Group(
        id=row["id"],
        name=row["name"],
        owner_address=row["owner_address"],
        state=GroupState(row["state"]),
        revision=row["revision"],
        latest_revision=row["latest_revision"],
        invitation_id=row["invitation_id"],
        member_count=row["member_count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _member(row: sqlite3.Row) -> GroupMember:
    return GroupMember(
        group_id=row["group_id"],
        address=row["address"],
        display_name=row["display_name"],
        role=MemberRole(row["role"]),
        state=MemberState(row["state"]),
        invitation_id=row["invitation_id"],
        added_revision=row["added_revision"],
    )


def _recipient(row: sqlite3.Row) -> MessageRecipient:
    return MessageRecipient(
        id=row["id"],
        message_id=row["message_id"],
        address=row["address"],
        display_name=row["display_name"],
        delivery_status=DeliveryStatus(row["delivery_status"]),
        error_message=row["error_message"],
        delivered_at=row["delivered_at"],
        read_at=row["read_at"],
    )
