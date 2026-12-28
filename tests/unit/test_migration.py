"""Conversion of data of Hermit 0.1.0. Only invented databases are used."""

import sqlite3

import pytest

import legacy
from fakes import ALICE, BOB, OfflineApplication
from hermit.config.paths import AppPaths
from hermit.config.settings import MessagePolicy, SettingsService
from hermit.core.errors import StorageError
from hermit.models.contact import ContactState
from hermit.models.message import DeliveryStatus, Reference
from hermit.models.network_profile import (
    PUBLIC_PROFILE_ID,
    AccessMode,
    ConnectionType,
    NetworkMode,
    ProfileState,
    Transport,
)
from hermit.storage import migrations
from hermit.storage.database import Database, backup_file
from hermit.storage.profile_registry import CredentialRepository, ProfileRepository
from hermit.storage.repositories import ContactRepository, MessageRepository, SettingsRepository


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


# --- From 0.2 to 0.3 ------------------------------------------------------------------------------


def registry_of_version_1(file) -> None:
    """The list of networks as Hermit 0.2 has written it."""
    raw = sqlite3.connect(file)
    raw.execute("PRAGMA foreign_keys = ON")
    for statement in migrations.REGISTRY_MIGRATIONS[0]:
        raw.execute(statement)
    raw.execute("PRAGMA user_version = 1")
    raw.executemany(
        "INSERT INTO network_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("public", "Public", "public", "ready", None, None, None, None, 0, 0, 1.0, 2.0),
            ("a1", "Home", "private", "ready", "lan", "home-1", None, None, 0, 1, 3.0, 4.0),
            ("b2", "Host", "private", "ready", "tcp_host", "h-1", None, 4242, 1, 1, 5.0, 6.0),
            ("c3", "Guest", "private", "left", "tcp_client", "g-1", "h.example.org", 4243, 0, 0,
             7.0, 8.0),
        ],
    )  # fmt: skip
    raw.executemany(
        "INSERT INTO network_credentials VALUES (?, 'dpapi', ?, 9.0)",
        [("a1", b"secret of a1"), ("b2", b"secret of b2")],
    )
    raw.execute("INSERT INTO settings VALUES ('reduce_motion', '1')")
    raw.commit()
    raw.close()


def test_networks_and_their_passwords_survive_the_new_registry(tmp_path):
    file = tmp_path / "profiles.db"
    registry_of_version_1(file)
    database = Database(file, migrations.REGISTRY_MIGRATIONS)
    profiles = {profile.id: profile for profile in ProfileRepository(database).all()}
    assert list(profiles) == ["public", "a1", "b2", "c3"]
    for profile in profiles.values():
        assert (profile.transport, profile.access) == (Transport.DIRECT, AccessMode.PASSWORD)
        assert profile.host_key is None
    host, guest = profiles["b2"], profiles["c3"]
    assert (host.connection, host.port, host.hosting_enabled, host.is_owner) == (
        ConnectionType.TCP_HOST, 4242, True, True,
    )  # fmt: skip
    assert (guest.host, guest.port, guest.state) == ("h.example.org", 4243, ProfileState.LEFT)
    assert (guest.created_at, guest.updated_at) == (7.0, 8.0)
    secrets = CredentialRepository(database)
    assert secrets.get("a1", "password") == ("dpapi", b"secret of a1")
    assert secrets.get("b2", "password") == ("dpapi", b"secret of b2")
    assert database.query("PRAGMA foreign_key_check") == []
    assert database.query_one("SELECT value FROM settings")["value"] == "1"
    # Secrets still disappear together with their network.
    ProfileRepository(database).remove("a1")
    assert secrets.get("a1", "password") is None
    database.close()
    assert backup_file(file, 1).exists()


@pytest.mark.parametrize("position", range(8))
def test_interrupted_change_of_the_registry_loses_no_network(tmp_path, monkeypatch, position):
    file = tmp_path / "profiles.db"
    registry_of_version_1(file)
    statements = list(migrations.REGISTRY_MIGRATIONS[1])
    statements.insert(position, "THIS IS NOT SQL")
    with pytest.raises(StorageError, match="Nothing was changed"):
        Database(file, (migrations.REGISTRY_MIGRATIONS[0], tuple(statements)))
    database = Database(file, migrations.REGISTRY_MIGRATIONS)
    assert len(ProfileRepository(database).all()) == 4
    assert CredentialRepository(database).get("b2", "password")[1] == b"secret of b2"
    database.close()


@pytest.mark.parametrize(
    ("mode", "connection", "transport"),
    [
        ("private", "onion_host", "direct"),
        ("private", "lan", "tor"),
        ("private", "tcp_host", "tor"),
        ("local_only", None, "tor"),
    ],
)
def test_registry_refuses_impossible_combinations(tmp_path, mode, connection, transport):
    database = Database(tmp_path / "profiles.db", migrations.REGISTRY_MIGRATIONS)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(
            "INSERT INTO network_profiles (id, display_name, mode, state, connection_type, "
            "transport, network_id, created_at, updated_at) "
            "VALUES ('x', 'x', ?, 'ready', ?, ?, ?, 1, 1)",
            (mode, connection, transport, "x-1" if mode == "private" else None),
        )
    database.close()


def test_profile_of_0_2_keeps_its_data_and_its_visible_name(tmp_path):
    file = tmp_path / "hermit.db"
    legacy.create_database(file, {"lxmf_address": "ab" * 16})
    old = sqlite3.connect(file)
    for statement in migrations.MIGRATIONS[1]:
        old.execute(statement)
    old.execute("PRAGMA user_version = 2")
    old.commit()
    old.close()
    before = dump(file)
    database = Database(file)
    settings = SettingsService(SettingsRepository(database)).current
    # Contacts have always seen the name of this profile, so nothing changes silently.
    assert settings.announce_name
    assert settings.discovery_enabled and not settings.discovery_history
    for table in ("discovered_peers", "network_invitations", "network_members"):
        assert database.query(f"SELECT * FROM {table}") == []  # noqa: S608
    database.close()
    after = dump(file)
    assert after["messages"] == before["messages"] and after["contacts"] == before["contacts"]
    assert dump(backup_file(file, 2)) == before


def test_messages_of_0_3_stay_valid_and_need_no_reference(tmp_path):
    file = tmp_path / "hermit.db"
    legacy.create_database(file, {"lxmf_address": "ab" * 16})
    old = sqlite3.connect(file)
    for statement in (*migrations.MIGRATIONS[1], *migrations.MIGRATIONS[2]):
        old.execute(statement)
    old.execute("PRAGMA user_version = 3")
    old.commit()
    old.close()
    before = dump(file)
    database = Database(file)
    repository = MessageRepository(database)
    messages = repository.page(ALICE, 10)
    assert len(messages) == 5 and all(message.reply is None for message in messages)
    # The old messages can be answered at once.
    answer = repository.add_outgoing(ALICE, "answer", 300.0, reply_to=Reference("m1"))
    assert answer.reply.original.id == messages[0].id
    database.execute("DELETE FROM messages WHERE id = ?", (answer.id,))
    assert database.query("SELECT * FROM message_replies") == []
    database.close()
    assert dump(file)["messages"] == before["messages"]
    assert dump(backup_file(file, 3)) == before


def test_new_profile_does_not_announce_its_name(tmp_path):
    database = Database(tmp_path / "new.db")
    assert not SettingsService(SettingsRepository(database)).current.announce_name
    database.close()
