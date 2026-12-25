"""Network profiles: isolation of their data, passwords, and changes."""

import pytest

from fakes import ALICE, OfflineApplication, incoming
from hermit.config.paths import AppPaths
from hermit.config.settings import Preferences
from hermit.core import credentials
from hermit.core.credentials import generate_network_id, generate_password
from hermit.core.errors import CredentialError, StorageError, ValidationError
from hermit.core.identity_service import IdentityStore
from hermit.core.profile_service import ProfileService
from hermit.models.network import NetworkPhase
from hermit.models.network_profile import (
    PUBLIC_PROFILE_ID,
    ConnectionType,
    NetworkMode,
    ProfileState,
)

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
def paths(tmp_path):
    paths = AppPaths(tmp_path / "data")
    paths.create_directories()
    return paths


@pytest.fixture
def profiles(paths):
    service = ProfileService(paths)
    yield service
    service.close()


def create(profiles, **changes):
    values = {
        "name": "Friends",
        "network_id": "friends-network",
        "password": PASSWORD,
        "connection": ConnectionType.LAN,
        "user_name": "Viktor",
    }
    return profiles.create_private(**(values | changes))


def files(directory) -> list:
    return [path for path in directory.rglob("*") if path.is_file()]


# --- Creation -----------------------------------------------------------------------------------


def test_public_profile_always_exists(profiles):
    (public,) = profiles.all()
    assert (public.id, public.mode) == (PUBLIC_PROFILE_ID, NetworkMode.PUBLIC)
    assert profiles.selected == public


def test_private_network_gets_its_own_identity_and_files(profiles, paths):
    first, second = create(profiles), create(profiles, name="Family")
    locations = [profiles.paths_of(profile) for profile in (first, second)]
    identities = {IdentityStore(p.identity_file).load().hash for p in locations}
    assert len(identities) == 2
    for location in locations:
        assert location.root.parent == paths.root / "profiles"
        assert location.database_file.exists()
        assert location.log_file == paths.log_file
        assert location.lock_file == paths.lock_file
    assert len({p.reticulum_dir for p in locations} | {paths.reticulum_dir}) == 3


def test_creation_alone_neither_selects_nor_hosts_anything(profiles):
    profile = create(profiles, connection=ConnectionType.TCP_HOST, host="127.0.0.1", port="4242")
    assert profiles.selected.id == PUBLIC_PROFILE_ID
    assert profile.is_owner and not profile.hosting_enabled
    assert profile.endpoint == "127.0.0.1:4242"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "  "}, "name"),
        ({"network_id": ""}, "identifier"),
        ({"network_id": "a b"}, "may only contain"),
        ({"network_id": "сеть"}, "may only contain"),
        ({"network_id": "abc"}, "characters"),
        ({"network_id": "None"}, "reserved"),
        ({"password": ""}, "Enter the network password"),
        ({"password": "short"}, "at least 12"),
        ({"password": " " + PASSWORD}, "space"),
        ({"password": "aaaaaaaaaaaaaaaa"}, "easy to guess"),
        ({"password": "Friends-Network"}, "easy to guess"),
        ({"password": "line\nbreak-in-the-middle"}, "cannot be used"),
        ({"user_name": ""}, "name"),
        ({"connection": ConnectionType.TCP_HOST, "host": "example.org", "port": 1}, "listen"),
        ({"connection": ConnectionType.TCP_HOST, "host": "127.0.0.1", "port": 0}, "port"),
        ({"connection": ConnectionType.TCP_CLIENT, "host": "a", "port": 1}, "Join"),
    ],
)
def test_invalid_private_network_is_refused_without_traces(profiles, paths, changes, message):
    with pytest.raises(ValidationError, match=message):
        create(profiles, **changes)
    assert len(profiles.all()) == 1
    assert not (paths.root / "profiles").exists() or not files(paths.root / "profiles")


def test_failed_creation_leaves_nothing_behind(profiles, paths, monkeypatch):
    def fail(*_arguments):
        raise CredentialError("Windows refused it.")

    # The identity and the database of the new profile exist at this point.
    monkeypatch.setattr(credentials.CredentialStore, "save", fail)
    with pytest.raises(CredentialError):
        create(profiles)
    assert len(profiles.all()) == 1
    assert files(paths.root / "profiles") == []


def test_joining_accepts_the_password_of_an_existing_network(profiles):
    profile = profiles.join_private(
        name="Friends",
        network_id="friends",
        password="short",
        connection=ConnectionType.TCP_CLIENT,
        user_name="Alice",
        host="host.example.org",
        port="4242",
    )
    assert not profile.is_owner
    assert profile.endpoint == "host.example.org:4242"
    with pytest.raises(ValidationError, match="owner"):
        profiles.join_private(
            name="x", network_id="friends", password="x", connection=ConnectionType.TCP_HOST,
            user_name="Alice", host="127.0.0.1", port=1,
        )  # fmt: skip


def test_generated_values_are_random_and_valid(profiles):
    passwords = {generate_password() for _ in range(200)}
    assert len(passwords) == 200
    assert all(len(password.replace("-", "")) == 25 for password in passwords)
    create(profiles, network_id=generate_network_id(), password=generate_password())


# --- Passwords ----------------------------------------------------------------------------------


def test_password_is_never_stored_as_readable_text(profiles, paths):
    profile = create(profiles)
    assert profiles.password(profile.id) == PASSWORD
    profiles.close()
    for encoding in ("utf-8", "utf-16-le"):
        assert [f for f in files(paths.root) if PASSWORD.encode(encoding) in f.read_bytes()] == []
    assert PASSWORD not in repr(profile)


def test_password_of_another_profile_or_user_cannot_be_used(profiles, monkeypatch):
    first, second = create(profiles), create(profiles, password=PASSWORD + "-2")
    with profiles._database.transaction():
        profiles._database.execute(
            "UPDATE network_credentials SET data = "
            "(SELECT data FROM network_credentials WHERE profile_id = ?) WHERE profile_id = ?",
            (first.id, second.id),
        )
    with pytest.raises(CredentialError, match="another Windows user"):
        profiles.password(second.id)
    assert profiles.password(first.id) == PASSWORD


def test_password_can_be_changed(profiles):
    profile = create(profiles)
    with pytest.raises(ValidationError):
        profiles.set_password(profile.id, "short")
    profiles.set_password(profile.id, "another-long-password")
    assert profiles.password(profile.id) == "another-long-password"
    with pytest.raises(ValidationError):
        profiles.set_password(PUBLIC_PROFILE_ID, "another-long-password")


# --- Leaving and deleting -----------------------------------------------------------------------


def test_leaving_forgets_the_password_and_keeps_the_data(profiles):
    profile = create(profiles)
    before = files(profiles.paths_of(profile).root)
    left = profiles.leave(profile.id)
    assert left.state is ProfileState.LEFT
    with pytest.raises(CredentialError):
        profiles.password(profile.id)
    assert files(profiles.paths_of(profile).root) == before
    again = profiles.set_password(profile.id, PASSWORD)
    assert again.state is ProfileState.READY


def test_public_profile_can_be_neither_left_nor_deleted(profiles, paths):
    with pytest.raises(ValidationError):
        profiles.leave(PUBLIC_PROFILE_ID)
    with pytest.raises(ValidationError):
        profiles.delete(PUBLIC_PROFILE_ID, in_use=False)
    assert paths.root.exists()


def test_deleting_removes_only_the_files_of_this_profile(profiles, paths):
    keep, remove = create(profiles), create(profiles)
    profiles.select(remove.id)
    kept = files(profiles.paths_of(keep).root)
    profiles.delete(remove.id, in_use=False)
    assert not profiles.paths_of(remove).root.exists()
    assert files(profiles.paths_of(keep).root) == kept
    assert [p.id for p in profiles.all()] == [PUBLIC_PROFILE_ID, keep.id]
    assert profiles.selected.id == PUBLIC_PROFILE_ID


def test_profile_in_use_is_deleted_at_the_next_start(profiles):
    profile = create(profiles)
    profiles.delete(profile.id, in_use=True)
    assert profiles.paths_of(profile).root.exists()
    assert [p.id for p in profiles.all()] == [PUBLIC_PROFILE_ID]
    profiles.finish_deletions()
    assert not profiles.paths_of(profile).root.exists()


@pytest.mark.parametrize("profile_id", ["", "..", "../x", "A" * 32, "a" * 31, "a/b"])
def test_damaged_profile_id_never_becomes_a_path(paths, profile_id):
    with pytest.raises(StorageError):
        paths.for_profile(profile_id)


def test_missing_profile_never_leads_to_the_public_network(profiles, paths):
    profiles.preferences.update(active_profile="ab" * 16)
    with pytest.raises(StorageError, match="not connected to any other network"):
        _ = profiles.selected


# --- Complete application -----------------------------------------------------------------------


@pytest.fixture
def open_app(paths, qapp):
    """Opens the selected profile, as every start of Hermit does."""
    running = []

    def open_app() -> OfflineApplication:
        while running:
            running.pop().close()
        app = OfflineApplication(paths)
        running.append(app)
        app.open()
        if app.needs_profile:
            app.create_profile("Me")
        app.start()
        return app

    yield open_app
    for app in running:
        app.close()


def test_profiles_never_share_contacts_messages_or_settings(open_app):
    app = open_app()
    public_address = app.profile.lxmf_address
    app.contacts.add("Alice", ALICE)
    app.messaging.handle_incoming(incoming(ALICE, "public message"))
    app.messaging.send(ALICE, "waits for the public network")
    app.update_settings(tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)
    app.update_settings(auto_announce=True)
    app.profiles.select(create(app.profiles).id)
    assert app.restart_required

    app = open_app()
    assert app.network_profile.display_name == "Friends"
    assert app.profile.lxmf_address != public_address
    assert app.profile.display_name == "Viktor"
    assert app.messaging.conversations() == []
    assert app.contacts.get(ALICE) is None
    assert app.transport.submissions == app.transport.path_requests == []
    assert not app.settings.current.tcp_enabled and not app.settings.current.auto_announce
    app.messaging.handle_incoming(incoming(ALICE, "private message"))
    app.profiles.select(PUBLIC_PROFILE_ID)

    app = open_app()
    assert app.profile.lxmf_address == public_address
    contents = [message.content for message in app.messaging.history(ALICE, 10)]
    assert contents == ["public message", "waits for the public network"]


def test_private_configuration_never_contains_public_settings(open_app):
    app = open_app()
    app.update_settings(tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)
    app.profiles.select(create(app.profiles).id)
    app = open_app()
    config = app.network_configs[0]
    assert config.mode is NetworkMode.PRIVATE
    assert not (config.lan_enabled or config.tcp_enabled or config.tcp_host or config.tcp_port)
    assert config.private.password == PASSWORD
    assert PASSWORD not in repr(config)


@pytest.mark.parametrize("left", [True, False])
def test_network_is_not_started_without_a_password(open_app, left):
    app = open_app()
    profile = create(app.profiles)
    app.profiles.select(profile.id)
    if left:
        app.profiles.leave(profile.id)
    else:
        app.profiles._credentials.delete(profile.id)
    app = open_app()
    assert app.network_configs == []
    status = app.network_status
    assert status.phase is (NetworkPhase.STOPPED if left else NetworkPhase.ERROR)
    assert status.error and not status.has_interface
    assert app.messaging.conversations() == []  # Reading still works.


def test_local_only_has_no_tcp_connection(open_app):
    app = open_app()
    app.update_settings(tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)
    profile = app.profiles.create_local_only("Me")
    with pytest.raises(ValidationError):
        app.profiles.create_local_only("Me")
    app.profiles.select(profile.id)
    app = open_app()
    # Not even if somebody writes it into the database of this profile.
    app.update_settings(tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)
    app = open_app()
    config = app.network_configs[0]
    assert config.mode is NetworkMode.LOCAL_ONLY
    assert config.lan_enabled and not config.tcp_enabled and config.endpoint is None


def test_missing_data_of_a_profile_are_reported(open_app, paths):
    app = open_app()
    profile = create(app.profiles)
    app.profiles.select(profile.id)
    app.close()
    location = paths.for_profile(profile.id)
    location.database_file.unlink()
    with pytest.raises(StorageError, match="Friends"):
        open_app()
    assert not location.database_file.exists()


def test_restart_is_required_exactly_when_the_network_changes(open_app):
    app = open_app()
    profile = create(app.profiles, connection=ConnectionType.TCP_HOST, host="127.0.0.1", port=9)
    assert not app.restart_required
    app.profiles.select(profile.id)
    app = open_app()
    assert not app.restart_required
    app.profiles.rename(profile.id, "Best friends")
    app.update_settings(auto_announce=True)
    assert not app.restart_required
    app.profiles.update_connection(profile.id, host="127.0.0.1", port=9, hosting_enabled=True)
    assert app.restart_required
    app.profiles.update_connection(profile.id, host="127.0.0.1", port=9, hosting_enabled=False)
    assert not app.restart_required
    app.profiles.set_password(profile.id, PASSWORD + "-new")
    assert app.restart_required
    app.profiles.set_password(profile.id, PASSWORD)
    app.profiles.delete(profile.id, in_use=True)
    assert app.restart_required


def test_preferences_are_shared_by_all_profiles(open_app):
    app = open_app()
    app.update_preferences(grain_enabled=False)
    app.profiles.select(create(app.profiles).id)
    app = open_app()
    assert app.preferences == Preferences(
        active_profile=app.network_profile.id, grain_enabled=False
    )
