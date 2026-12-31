import json
import subprocess
import sys

import pytest

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths, ProfileLock
from hermit.core.errors import IdentityStoreError, ProfileInUseError
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.utils import dpapi


@pytest.fixture
def paths(tmp_path):
    return AppPaths.resolve(tmp_path / "profile")


def open_profile(paths, name="Alice"):
    app = HermitApplication(paths)
    app.open()
    if app.needs_profile:
        app.create_profile(name)
    return app


def test_first_launch_creates_an_identity_only_after_the_name_was_chosen(paths):
    app = HermitApplication(paths)
    app.open()
    assert app.needs_profile
    assert not paths.identity_file.exists()

    profile = app.create_profile("Alice")
    assert paths.identity_file.exists()
    assert len(profile.lxmf_address) == 32
    assert profile.lxmf_address != profile.identity_hash
    app.close()


def test_restart_preserves_identity_address_and_name(paths):
    app = open_profile(paths, "Алиса")
    first, content = app.profile, paths.identity_file.read_bytes()
    app.close()

    app = HermitApplication(paths)
    app.open()
    assert not app.needs_profile
    assert app.profile == first
    assert paths.identity_file.read_bytes() == content
    app.close()


def test_independent_profiles_have_different_identities(tmp_path):
    apps = [open_profile(AppPaths.resolve(tmp_path / name)) for name in ("a", "b")]
    assert apps[0].profile.lxmf_address != apps[1].profile.lxmf_address
    for app in apps:
        app.close()


@pytest.mark.parametrize("damage", ["truncated", "garbage", "changed key", "empty"])
def test_damaged_identity_is_reported_and_never_overwritten(paths, damage):
    open_profile(paths).close()
    original = paths.identity_file.read_bytes()
    if damage == "changed key":
        document = json.loads(original)
        document["data"] = "A" * len(document["data"])
        content = json.dumps(document).encode()
    else:
        content = {"truncated": original[:40], "garbage": b"\xff\x00garbage", "empty": b""}[damage]
    paths.identity_file.write_bytes(content)

    app = HermitApplication(paths)
    with pytest.raises(IdentityStoreError):
        app.open()
    assert paths.identity_file.read_bytes() == content
    # The failed start must release the profile, so that a repaired file can be used.
    paths.identity_file.write_bytes(original)
    app = HermitApplication(paths)
    app.open()
    app.close()


def test_missing_identity_of_a_known_profile_is_not_replaced(paths):
    open_profile(paths).close()
    paths.identity_file.unlink()
    with pytest.raises(IdentityStoreError, match="missing"):
        HermitApplication(paths).open()
    assert not paths.identity_file.exists()


def test_identity_of_another_profile_is_refused(tmp_path):
    first, second = (AppPaths.resolve(tmp_path / name) for name in ("a", "b"))
    open_profile(first).close()
    open_profile(second).close()
    first.identity_file.write_bytes(second.identity_file.read_bytes())
    with pytest.raises(IdentityStoreError, match="does not belong"):
        HermitApplication(first).open()


def test_interrupted_first_launch_keeps_the_identity(paths):
    paths.create_directories()
    identity = IdentityStore(paths.identity_file).create()
    app = HermitApplication(paths)
    app.open()
    assert app.needs_profile
    assert app.create_profile("Alice").lxmf_address == delivery_address(identity)
    app.close()


def test_create_refuses_to_replace_an_existing_file(paths):
    paths.create_directories()
    paths.identity_file.write_bytes(b"something")
    with pytest.raises(IdentityStoreError):
        IdentityStore(paths.identity_file).create()
    assert paths.identity_file.read_bytes() == b"something"


def test_private_key_is_not_stored_in_plain_text_on_windows(paths, monkeypatch):
    # Not the replacement in conftest.py, but what this system really has.
    monkeypatch.setattr(dpapi, "AVAILABLE", sys.platform == "win32")
    paths.create_directories()
    identity = IdentityStore(paths.identity_file).create()
    document = json.loads(paths.identity_file.read_text("utf-8"))
    if sys.platform != "win32":
        assert document["protection"] == "none"
        assert paths.identity_file.stat().st_mode & 0o077 == 0
        return
    import base64

    assert document["protection"] == "dpapi"
    assert identity.get_private_key()[:32] not in base64.b64decode(document["data"])


def test_profile_cannot_be_opened_twice(paths):
    app = open_profile(paths)
    second = HermitApplication(paths)
    with pytest.raises(ProfileInUseError):
        second.open()
    app.close()
    lock = ProfileLock(paths.lock_file)
    lock.acquire()
    lock.release()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows passes no open files on")
def test_lock_ends_although_another_process_still_has_the_open_file(tmp_path):
    """On Linux, RNS calculates in copies of the process. A new start must not wait for them."""
    lock = ProfileLock(tmp_path / "lock")
    lock.acquire()
    process = subprocess.Popen(
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, pass_fds=[lock._file.fileno()]
    )
    try:
        with pytest.raises(ProfileInUseError):
            ProfileLock(tmp_path / "lock").acquire()
        lock.release()
        assert process.poll() is None
        other = ProfileLock(tmp_path / "lock")
        other.acquire()
        other.release()
    finally:
        process.communicate(b"\n")
