"""Creates data directories exactly as Hermit 0.1.0 left them, with invented content."""

import sqlite3
from pathlib import Path

from fakes import ALICE, BOB
from hermit.config.paths import AppPaths
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.storage.migrations import MIGRATIONS

CAROL = "33" * 16

CONTACTS = [
    (ALICE, "Алиса", 100.0, 110.0, "accepted"),
    (BOB, "22222222…2222", 120.0, 120.0, "request"),
    (CAROL, "Carol", 130.0, 140.0, "ignored"),
]
#: protocol id, peer, direction, content, created, received, status, error, read
MESSAGES = [
    ("m1", ALICE, "in", "Привет 🌲\nвторая строка", 200.5, 201.5, None, None, 1),
    ("m2", ALICE, "out", "hello", 202.0, None, "DELIVERED", None, 1),
    ("m3", ALICE, "out", "lost", 203.0, None, "FAILED", "No route", 1),
    (None, ALICE, "out", "uncertain", 204.0, None, "UNKNOWN", "No proof", 1),
    ("m4", ALICE, "in", "not read yet", 205.0, 206.0, None, None, 0),
    ("m5", BOB, "in", "let me in", 207.0, 208.0, None, None, 0),
    ("m6", CAROL, "in", "spam", 209.0, 210.0, None, None, 0),
]
SETTINGS = {
    "display_name": "Me",
    "lan_enabled": "0",
    "tcp_enabled": "1",
    "tcp_host": "node.example.org",
    "tcp_port": "4242",
    "grain_enabled": "0",
    "reduce_motion": "1",
    "startup_animation": "0",
}


def create_database(file: Path, settings: dict[str, str] | None = None) -> None:
    """Write a database with schema version 1. The statements are those of the release."""
    file.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(file)
    for statement in MIGRATIONS[0]:
        raw.execute(statement)
    raw.execute("PRAGMA user_version = 1")
    raw.executemany(
        "INSERT INTO contacts (lxmf_address, display_name, created_at, updated_at, "
        "contact_state) VALUES (?, ?, ?, ?, ?)",
        CONTACTS,
    )
    raw.executemany(
        "INSERT INTO messages (protocol_message_id, peer_address, direction, content, "
        "created_at, received_at, delivery_status, error_message, is_read) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        MESSAGES,
    )
    raw.executemany("INSERT INTO settings VALUES (?, ?)", (settings or SETTINGS).items())
    raw.commit()
    raw.close()


def create_profile(paths: AppPaths) -> str:
    """Create a complete profile of Hermit 0.1.0 and return its address."""
    paths.create_directories()
    address = delivery_address(IdentityStore(paths.identity_file).create())
    create_database(paths.database_file, SETTINGS | {"lxmf_address": address})
    return address
