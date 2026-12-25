"""Access to the list of network profiles and their encrypted passwords."""

import sqlite3
from dataclasses import replace

from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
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
        self._db.execute(
            "INSERT INTO network_profiles (id, display_name, mode, state, connection_type, "
            "network_id, host, port, hosting_enabled, is_owner, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                profile.id,
                profile.display_name,
                profile.mode,
                profile.state,
                profile.connection,
                profile.network_id,
                profile.host,
                profile.port,
                profile.hosting_enabled,
                profile.is_owner,
                profile.created_at,
                profile.updated_at,
            ),
        )
        return profile

    def save(self, profile: NetworkProfile, now: float) -> NetworkProfile:
        """Store what can change. The mode, the network and the owner of a profile cannot."""
        profile = replace(profile, updated_at=now)
        self._db.execute(
            "UPDATE network_profiles SET display_name = ?, state = ?, connection_type = ?, "
            "host = ?, port = ?, hosting_enabled = ?, updated_at = ? WHERE id = ?",
            (
                profile.display_name,
                profile.state,
                profile.connection,
                profile.host,
                profile.port,
                profile.hosting_enabled,
                profile.updated_at,
                profile.id,
            ),
        )
        return profile

    def remove(self, profile_id: str) -> None:
        """Remove the entry and its password."""
        self._db.execute("DELETE FROM network_profiles WHERE id = ?", (profile_id,))


class CredentialRepository:
    """Stores passwords that are already encrypted. It never sees a readable one."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, profile_id: str) -> tuple[str, bytes] | None:
        row = self._db.query_one(
            "SELECT protection, data FROM network_credentials WHERE profile_id = ?",
            (profile_id,),
        )
        return (row["protection"], row["data"]) if row else None

    def set(self, profile_id: str, protection: str, data: bytes, now: float) -> None:
        self._db.execute(
            "INSERT INTO network_credentials (profile_id, protection, data, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (profile_id) DO UPDATE SET "
            "protection = excluded.protection, data = excluded.data, "
            "updated_at = excluded.updated_at",
            (profile_id, protection, data, now),
        )

    def remove(self, profile_id: str) -> None:
        self._db.execute("DELETE FROM network_credentials WHERE profile_id = ?", (profile_id,))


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
        hosting_enabled=bool(row["hosting_enabled"]),
        is_owner=bool(row["is_owner"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
