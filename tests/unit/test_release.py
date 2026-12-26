"""The check of a release archive. The builds here are invented and tiny."""

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"


@pytest.fixture(scope="module")
def release():
    spec = importlib.util.spec_from_file_location("release", TOOLS / "release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def build(release, tmp_path, monkeypatch):
    """A folder with every required file."""
    manifest = json.loads(release.MANIFEST.read_text("utf-8"))
    contents = {name: f"contents of {name}".encode() for name in manifest["required"]}
    pinned = {
        name.removeprefix("tor/"): {"sha256": hashlib.sha256(data).hexdigest()}
        for name, data in contents.items()
        if name.startswith("tor/")
    }
    monkeypatch.setattr(release, "load_manifest", lambda: {"files": pinned})
    directory = tmp_path / "dist" / "Hermit"
    for name, data in contents.items():
        add(directory, name, data)
    return directory


def add(directory: Path, name: str, data: bytes = b"x") -> None:
    (directory / name).parent.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)


def test_archive_contains_exactly_the_build(release, build, tmp_path):
    # Files whose names look private, but which belong to libraries.
    add(build, "_internal/_sqlite3.pyd")
    add(build, "_internal/cryptography-51.0.1.dist-info/licenses/LICENSE")
    add(build, "_internal/RNS/Identity.py", b"# loads an identity")
    archive = release.pack(build, tmp_path / "releases", [])
    assert archive.name.startswith("Hermit-v") and archive.name.endswith("-Windows-x64.zip")
    with zipfile.ZipFile(archive) as zipped:
        assert all(name.startswith("Hermit/") for name in zipped.namelist())
    assert release.read_archive(archive) == release.read_build(build)
    digest, name = archive.with_name(archive.name + ".sha256").read_text().split()
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert name == f"*{archive.name}"


def test_older_archives_are_kept(release, build, tmp_path):
    first = release.pack(build, tmp_path / "releases", []).read_bytes()
    add(build, "_internal/PySide6/another.dll")
    archive = release.pack(build, tmp_path / "releases", [])
    kept = [file for file in archive.parent.glob("*.zip") if file != archive]
    assert [file.read_bytes() for file in kept] == [first]
    assert len(list(archive.parent.glob("*.sha256"))) == 2


@pytest.mark.parametrize(
    "name",
    [
        "identity",
        "_internal/RNS/identity",
        "hermit.db",
        "_internal/hermit.db-wal",
        "hermit.db.v3.bak",
        "logs/hermit.log",
        "tor/torrc",
        "tor/data/control_auth_cookie",
        "tor/data/cached-microdescs",
        "tor/data/state",
        "tor/hidden_service/hs_ed25519_secret_key",
        "credentials/a.credential",
        "_internal/hermit/resources/server.key",
        "profiles/abc/reticulum/config",
        "tests/test_x.py",
        "_internal/hermit/application.py",
        ".git/HEAD",
        "tor/obfs4proxy.exe",
        "setup.exe",
        "_internal/libcrypto-3-x64.dll",
    ],
)
def test_unexpected_files_stop_the_release(release, build, tmp_path, name):
    add(build, name)
    with pytest.raises(release.ReleaseError, match="must not be published"):
        release.pack(build, tmp_path / "releases", [])
    assert not (tmp_path / "releases").exists()


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"SQLite format 3\x00" + b"\x00" * 50, "database"),
        (
            b"-----BEGIN OPENSSH PRIVATE KEY-----\n" + b"QUJD" * 20 + b"\n-----END OPENSSH",
            "private key",
        ),
        (b"== ed25519v1-secret: type0 ==\x00\x00\x00", "private key"),
        (b"... C:\\Users\\Somebody\\project ...", "developer"),
        ("… C:\\USERS\\Somebody …".encode("utf-16-le"), "developer"),
    ],
)
def test_private_contents_are_found_under_any_name(release, build, data, problem):
    add(build, "_internal/PySide6/harmless.dll", data)
    texts = [r"c:\users\somebody".encode(code) for code in ("utf-8", "utf-16-le")]
    with pytest.raises(release.ReleaseError, match=problem):
        release.check(release.read_build(build), texts)


def test_text_about_keys_is_no_key(release, build):
    text = b"-----BEGIN RSA PRIVATE KEY-----\x00-----BEGIN PUBLIC"
    add(build, "_internal/PySide6/crypto.dll", text)
    release.check(release.read_build(build), [])


def test_missing_and_changed_files_are_found(release, build):
    add(build, "tor/tor.exe", b"another program")
    (build / "_internal/python312.dll").rename(build / "_internal/python311.dll")
    with pytest.raises(release.ReleaseError) as caught:
        release.check(release.read_build(build), [])
    assert "missing: _internal/python312.dll" in str(caught.value)
    assert "differs from the pinned file" in str(caught.value)


def test_unsafe_archives_are_refused(release, tmp_path):
    archive = tmp_path / "x.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("../outside.txt", "x")
    with pytest.raises(release.ReleaseError, match="outside"):
        release.read_archive(archive)
