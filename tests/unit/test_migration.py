"""Conversion of data of Hermit 0.1.0. Only invented databases are used."""

import sqlite3
import time

import pytest

import legacy
from fakes import ALICE, BOB, OfflineApplication
from hermit.config.paths import AppPaths
from hermit.config.settings import MessagePolicy
from hermit.core.errors import StorageError
from hermit.models.contact import ContactState
from hermit.models.message import DeliveryStatus
from hermit.models.network_profile import PUBLIC_PROFILE_ID, NetworkMode
from hermit.storage import migrations
from hermit.storage.database import Database, backup_file, remove_old_backups
from hermit.storage.repositories import ContactRepository, MessageRepository


def dump(file) -> dict[str, list]:
    raw = sqlite3.connect(file)
    try:
        return {
            table: raw.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()  # noqa: S608
            for table in ("contacts", "messages", "settings")
        }
    finally:
        raw.close()


@pytest.fixture
def old_file(tmp_path):
    file = tmp_path / "hermit.db"
    legacy.create_database(file)
    return file


def test_messages_and_contacts_survive_the_migration(old_file):
    database = Database(old_file)
    messages = MessageRepository(database)
    stored = messages.page(ALICE, 10)
    expected = [entry for entry in legacy.MESSAGES if entry[1] == ALICE]
    assert [
        (m.protocol_message_id, m.direction, m.content, m.created_at, m.received_at,
         m.delivery_status, m.error_message, int(m.is_read))
        for m in stored
    ] == [entry[:1] + entry[2:] for entry in expected]  # fmt: skip
    assert stored[1].delivery_status is DeliveryStatus.DELIVERED

    contacts = ContactRepository(database)
    alice = contacts.by_address(ALICE)
    assert (alice.display_name, alice.created_at, alice.state) == (
        "Алиса",
        100.0,
        ContactState.ACCEPTED,
    )
    assert contacts.by_address(BOB).state is ContactState.REQUEST
    database.close()


def test_ignored_sender_becomes_a_blocked_user(old_file):
    database = Database(old_file)
    rows = database.query("SELECT address, created_at FROM blocked_users")
    assert [tuple(row) for row in rows] == [(legacy.CAROL, 140.0)]
    peers = [c.peer_address for c in MessageRepository(database).conversations()]
    assert set(peers) == {ALICE, BOB}
    assert len(MessageRepository(database).page(legacy.CAROL, 10)) == 1
    database.close()


def test_messages_that_were_read_before_never_cause_a_read_receipt(old_file):
    database = Database(old_file)
    rows = database.query("SELECT content, receipt_state FROM messages WHERE direction = 'in'")
    assert {row["content"]: row["receipt_state"] for row in rows} == {
        "Привет 🌲\nвторая строка": "withheld",
        "not read yet": None,
        "let me in": None,
        "spam": None,
    }
    database.close()


def test_a_copy_of_the_old_database_is_kept(old_file):
    before = dump(old_file)
    Database(old_file).close()
    copy = backup_file(old_file, 1)
    assert dump(copy) == before
    raw = sqlite3.connect(copy)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
    raw.close()
    # Opening the converted database again leaves the copy alone.
    changed = copy.stat().st_mtime_ns
    Database(old_file).close()
    assert copy.stat().st_mtime_ns == changed


def test_copy_is_deleted_after_a_month(old_file):
    """It contains messages that the user may have deleted meanwhile."""
    Database(old_file).close()
    copy, now = backup_file(old_file, 1), time.time()
    remove_old_backups(old_file, now + 29 * 24 * 3600)
    assert copy.exists()
    remove_old_backups(old_file, now + 31 * 24 * 3600)
    assert not copy.exists() and old_file.exists()


def test_new_database_needs_no_copy(tmp_path):
    Database(tmp_path / "new.db").close()
    assert not backup_file(tmp_path / "new.db", 1).exists()


@pytest.mark.parametrize("position", [0, 5, -1])
def test_failed_migration_changes_nothing_and_names_the_copy(old_file, monkeypatch, position):
    before = dump(old_file)
    statements = list(migrations.MIGRATIONS[1])
    statements.insert(position if position >= 0 else len(statements), "THIS IS NOT SQL")
    broken = (migrations.MIGRATIONS[0], tuple(statements))
    monkeypatch.setattr(migrations, "MIGRATIONS", broken)
    with pytest.raises(StorageError, match="Nothing was changed") as error:
        Database(old_file)
    copy = backup_file(old_file, 1)
    assert str(copy) in str(error.value)
    assert dump(old_file) == dump(copy) == before
    monkeypatch.undo()
    # A corrected version of Hermit can convert it afterwards.
    database = Database(old_file)
    assert len(MessageRepository(database).page(ALICE, 10)) == 5
    database.close()


def test_migration_does_not_start_without_a_copy(old_file, monkeypatch):
    before = dump(old_file)
    backup_file(old_file, 1).mkdir()  # The copy cannot be written.
    with pytest.raises(StorageError, match="Nothing was changed"):
        Database(old_file)
    assert dump(old_file) == before


def test_existing_installation_becomes_the_public_profile(tmp_path, qapp):
    paths = AppPaths(tmp_path / "data")
    address = legacy.create_profile(paths)
    identity = paths.identity_file.read_bytes()
    app = OfflineApplication(paths)
    app.open()
    try:
        app.start()
        assert app.profile.lxmf_address == address
        assert paths.identity_file.read_bytes() == identity
        assert app.network_profile.id == PUBLIC_PROFILE_ID
        assert app.network_profile.mode is NetworkMode.PUBLIC
        assert app.paths.root == paths.root
        settings = app.settings.current
        assert (settings.display_name, settings.tcp_host, settings.tcp_port) == (
            "Me",
            "node.example.org",
            4242,
        )
        assert settings.tcp_enabled and not settings.lan_enabled
        # Appearance now belongs to all profiles.
        assert not app.preferences.grain_enabled
        assert not app.preferences.startup_animation
        # Contacts rely on the announcements of 0.1, so they stay on, and the user is told.
        assert settings.auto_announce and settings.announce_notice
        assert settings.message_policy is MessagePolicy.REQUESTS
        assert not settings.send_read_receipts
        assert len(app.messaging.history(ALICE, 10)) == 5
        assert app.contacts.blocked_addresses() == [legacy.CAROL]
    finally:
        app.close()


def test_new_installation_starts_with_everything_private(tmp_path, qapp):
    app = OfflineApplication(AppPaths(tmp_path / "data"))
    app.open()
    app.create_profile("Me")
    settings = app.settings.current
    assert not (settings.auto_announce or settings.announce_notice or settings.send_read_receipts)
    assert not settings.tcp_enabled
    app.close()
