"""Invitations and members of a private network that is hosted by this profile."""

import sqlite3

from hermit.models.access import HostedInvitation, MemberState, NetworkMember
from hermit.storage.database import Database

_INVITATIONS = """
    SELECT i.*, (SELECT COUNT(*) FROM invitation_uses WHERE invitation_id = i.id) AS uses
    FROM network_invitations i
"""


class InvitationRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def all(self) -> list[HostedInvitation]:
        """The newest invitation first."""
        rows = self._db.query(f"{_INVITATIONS} ORDER BY i.number DESC")
        return [_invitation(row) for row in rows]

    def get(self, invitation_id: str) -> HostedInvitation | None:
        row = self._db.query_one(f"{_INVITATIONS} WHERE i.id = ?", (invitation_id,))
        return _invitation(row) if row else None

    def secrets(self, invitation_id: str) -> tuple[bytes, bytes] | None:
        """Return the hash of the token and the encrypted link."""
        row = self._db.query_one(
            "SELECT token_hash, link FROM network_invitations WHERE id = ?", (invitation_id,)
        )
        return (row["token_hash"], row["link"]) if row else None

    def add(self, invitation: HostedInvitation, token_hash: bytes, link: bytes) -> None:
        self._db.execute(
            "INSERT INTO network_invitations (id, number, token_hash, link, max_uses, "
            "needs_approval, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                invitation.id,
                invitation.number,
                token_hash,
                link,
                invitation.max_uses,
                invitation.needs_approval,
                invitation.created_at,
                invitation.expires_at,
            ),
        )

    def next_number(self) -> int:
        row = self._db.query_one(
            "SELECT COALESCE(MAX(number), 0) + 1 AS n FROM network_invitations"
        )
        assert row is not None
        return row["n"]

    def revoke(self, invitation_id: str, now: float) -> bool:
        return (
            self._db.execute(
                "UPDATE network_invitations SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (now, invitation_id),
            )
            > 0
        )

    def is_used_by(self, invitation_id: str, address: str) -> bool:
        row = self._db.query_one(
            "SELECT 1 FROM invitation_uses WHERE invitation_id = ? AND address = ?",
            (invitation_id, address),
        )
        return row is not None

    def add_use(self, invitation_id: str, address: str, now: float) -> None:
        self._db.execute(
            "INSERT INTO invitation_uses (invitation_id, address, used_at) VALUES (?, ?, ?)",
            (invitation_id, address, now),
        )


class MemberRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def all(self) -> list[NetworkMember]:
        """Those who wait for a decision first."""
        rows = self._db.query(
            "SELECT * FROM network_members ORDER BY state <> 'pending', state <> 'active', "
            "display_name COLLATE NOCASE, address"
        )
        return [_member(row) for row in rows]

    def get(self, address: str) -> NetworkMember | None:
        row = self._db.query_one("SELECT * FROM network_members WHERE address = ?", (address,))
        return _member(row) if row else None

    def save(self, member: NetworkMember) -> None:
        self._db.execute(
            "INSERT INTO network_members (address, public_key, display_name, state, "
            "invitation_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (address) DO UPDATE SET display_name = excluded.display_name, "
            "state = excluded.state, invitation_id = excluded.invitation_id, "
            "updated_at = excluded.updated_at",
            (
                member.address,
                member.public_key,
                member.display_name,
                member.state,
                member.invitation_id,
                member.created_at,
                member.updated_at,
            ),
        )

    def set_state(self, address: str, old: MemberState, new: MemberState, now: float) -> bool:
        """Change the state if it still is ``old``. Return whether that was the case."""
        changed = self._db.execute(
            "UPDATE network_members SET state = ?, updated_at = ? WHERE address = ? AND state = ?",
            (new, now, address, old),
        )
        return changed > 0

    def deny_pending_of(self, invitation_id: str, now: float) -> None:
        self._db.execute(
            "UPDATE network_members SET state = 'denied', updated_at = ? "
            "WHERE invitation_id = ? AND state = 'pending'",
            (now, invitation_id),
        )

    def seen(self, address: str, now: float) -> None:
        self._db.execute(
            "UPDATE network_members SET last_seen_at = ? WHERE address = ?", (now, address)
        )

    def count_pending(self) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM network_members WHERE state = 'pending'"
        )
        return row["n"] if row else 0


def _invitation(row: sqlite3.Row) -> HostedInvitation:
    return HostedInvitation(
        id=row["id"],
        number=row["number"],
        max_uses=row["max_uses"],
        uses=row["uses"],
        needs_approval=bool(row["needs_approval"]),
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
    )


def _member(row: sqlite3.Row) -> NetworkMember:
    return NetworkMember(
        address=row["address"],
        public_key=row["public_key"],
        display_name=row["display_name"],
        state=MemberState(row["state"]),
        invitation_id=row["invitation_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_seen_at=row["last_seen_at"],
    )
