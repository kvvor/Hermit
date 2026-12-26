"""Access to the list of network profiles and their encrypted secrets."""

import sqlite3
from dataclasses import replace

from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
    Transport,
)
from hermit.storage.database import Database


class ProfileRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def all(self) -> list[NetworkProfile]:
        """The original profile first, then the others in the order of their creation."""
        rows = self._db.query(
            "SELECT * FROM network_profiles ORDER BY id <> 'public', created_at, id"
        )
        return [_profile(row) for row in rows]

    def get(self, profile_id: str) -> NetworkProfile | None:
        row = self._db.query_one("SELECT * FROM network_profiles WHERE id = ?", (profile_id,))
        return _profile(row) if row else None

    def add(self, profile: NetworkProfile, now: float) -> NetworkProfile:
        profile = replace(profile, created_at=now, updated_at=now)
        values = {
            "id": profile.id,
            "mode": profile.mode,
            "network_id": profile.network_id,
            "is_owner": profile.is_owner,
            "created_at": profile.created_at,
            **_changeable(profile),
        }
        self._db.execute(
            f"INSERT INTO network_profiles ({', '.join(values)}) "  # noqa: S608 - fixed names
            f"VALUES ({', '.join('?' * len(values))})",
            tuple(values.values()),
        )
        return profile

    def save(self, profile: NetworkProfile, now: float) -> NetworkProfile:
        """Store what can change. The mode, the network and the owner of a profile cannot."""
        profile = replace(profile, updated_at=now)
        values = _changeable(profile)
        self._db.execute(
            f"UPDATE network_profiles SET {', '.join(f'{name} = ?' for name in values)} "  # noqa: S608
            "WHERE id = ?",
            (*values.values(), profile.id),
        )
        return profile

    def remove(self, profile_id: str) -> None:
        """Remove the entry and its secrets."""
        self._db.execute("DELETE FROM network_profiles WHERE id = ?", (profile_id,))


class CredentialRepository:
    """Stores secrets that are already encrypted. It never sees a readable one."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, profile_id: str, kind: str) -> tuple[str, bytes] | None:
        row = self._db.query_one(
            "SELECT protection, data FROM network_secrets WHERE profile_id = ? AND kind = ?",
            (profile_id, kind),
        )
        return (row["protection"], row["data"]) if row else None

    def set(self, profile_id: str, kind: str, protection: str, data: bytes, now: float) -> None:
        self._db.execute(
            "INSERT INTO network_secrets (profile_id, kind, protection, data, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (profile_id, kind) DO UPDATE SET "
            "protection = excluded.protection, data = excluded.data, "
            "updated_at = excluded.updated_at",
            (profile_id, kind, protection, data, now),
        )

    def remove(self, profile_id: str, kind: str) -> None:
        self._db.execute(
            "DELETE FROM network_secrets WHERE profile_id = ? AND kind = ?", (profile_id, kind)
        )

    def remove_all(self, profile_id: str) -> None:
        self._db.execute("DELETE FROM network_secrets WHERE profile_id = ?", (profile_id,))


def _changeable(profile: NetworkProfile) -> dict[str, object]:
    return {
        "display_name": profile.display_name,
        "state": profile.state,
        "connection_type": profile.connection,
        "transport": profile.transport,
        "access": profile.access,
        "host": profile.host,
        "port": profile.port,
        "host_key": profile.host_key,
        "hosting_enabled": profile.hosting_enabled,
        "updated_at": profile.updated_at,
    }


def _profile(row: sqlite3.Row) -> NetworkProfile:
    connection = row["connection_type"]
    return NetworkProfile(
        id=row["id"],
        display_name=row["display_name"],
        mode=NetworkMode(row["mode"]),
        state=ProfileState(row["state"]),
        connection=ConnectionType(connection) if connection else None,
        network_id=row["network_id"],
        host=row["host"],
        port=row["port"],
        transport=Transport(row["transport"]),
        access=AccessMode(row["access"]),
        host_key=row["host_key"],
        hosting_enabled=bool(row["hosting_enabled"]),
        is_owner=bool(row["is_owner"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
