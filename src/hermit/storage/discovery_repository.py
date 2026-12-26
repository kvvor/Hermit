"""The optional history of discovered users."""

import sqlite3
from collections.abc import Iterable

from hermit.models.discovery import DiscoveredPeer
from hermit.storage.database import Database


class DiscoveryRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def newest(self, limit: int) -> list[DiscoveredPeer]:
        rows = self._db.query(
            "SELECT * FROM discovered_peers ORDER BY last_announced DESC LIMIT ?", (limit,)
        )
        return [_peer(row) for row in rows]

    def save(self, peers: Iterable[DiscoveredPeer]) -> None:
        with self._db.transaction():
            for peer in peers:
                self._db.execute(
                    "INSERT INTO discovered_peers (address, display_name, first_seen, "
                    "last_announced, announce_count, hops, interface) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (address) DO UPDATE SET display_name = excluded.display_name, "
                    "last_announced = excluded.last_announced, "
                    "announce_count = excluded.announce_count, hops = excluded.hops, "
                    "interface = excluded.interface",
                    (
                        peer.address,
                        peer.display_name,
                        peer.first_seen,
                        peer.last_announced,
                        peer.announce_count,
                        peer.hops,
                        peer.interface,
                    ),
                )

    def remove(self, address: str) -> None:
        self._db.execute("DELETE FROM discovered_peers WHERE address = ?", (address,))

    def clear(self) -> None:
        self._db.execute("DELETE FROM discovered_peers")

    def prune(self, oldest: float | None, limit: int) -> None:
        """Delete what is older than ``oldest``, and then the oldest above the limit."""
        with self._db.transaction():
            if oldest is not None:
                self._db.execute("DELETE FROM discovered_peers WHERE last_announced < ?", (oldest,))
            self._db.execute(
                "DELETE FROM discovered_peers WHERE address IN (SELECT address FROM "
                "discovered_peers ORDER BY last_announced DESC LIMIT -1 OFFSET ?)",
                (limit,),
            )


def _peer(row: sqlite3.Row) -> DiscoveredPeer:
    return DiscoveredPeer(
        address=row["address"],
        display_name=row["display_name"],
        first_seen=row["first_seen"],
        last_announced=row["last_announced"],
        announce_count=row["announce_count"],
        hops=row["hops"],
        interface=row["interface"],
    )
