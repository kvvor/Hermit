"""The check of a release archive. The builds here are invented and tiny."""

import hashlib
import json
import sys
import sysconfig
import zipfile
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path

import pytest

import release as tool
from hermit import __version__, resources
from hermit.updates.metadata import artifact_name
from update_tools import Developer

APP = f"app-{__version__}"
ARCHIVE = artifact_name(__version__)
UPDATE = f"{APP}/hermit/resources/update"


@pytest.fixture
def release(tmp_path, monkeypatch):
    changes = tmp_path / "CHANGELOG.md"
    changes.write_text(
        f"# Changelog\n\n## {__version__} — 2026-12-28\n\nNew.\n\n### Fixed\n\n- A\n"
        "\n## 0.1.0 — old\n\nOld.\n",
        "utf-8",
    )
    monkeypatch.setattr(tool, "CHANGELOG", changes)
    return tool


@pytest.fixture
def build(release, tmp_path, monkeypatch):
    """A folder with every required file."""
    rules = json.loads(release.RULES.read_text("utf-8"))
    names = [name.replace("{app}", APP) for name in rules["required"]]
    contents = {name: f"contents of {name}".encode() for name in names}
    for name in ("source.json", "root.json"):
        contents[f"{UPDATE}/{name}"] = (resources.UPDATE / name).read_bytes()
    pinned = {
        name.removeprefix(f"{APP}/tor/"): {"sha256": hashlib.sha256(data).hexdigest()}
        for name, data in contents.items()
        if name.startswith(f"{APP}/tor/")
    }
    monkeypatch.setattr(release, "load_manifest", lambda: {"tor": "1.2.3", "files": pinned})
    directory = tmp_path / "dist" / "Hermit"
    for name, data in contents.items():
        write(directory, name, data)
    release.write_list(directory)
    return directory


def write(directory: Path, name: str, data: bytes) -> None:
    (directory / name).parent.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)


def add(directory: Path, name: str, data: bytes = b"x") -> None:
    """Put a file into the build before its list is written."""
    write(directory, name, data)
    tool.write_list(directory)


def test_archive_contains_exactly_the_build(release, build, tmp_path):
    # Files whose names look private, but which belong to libraries.
    add(build, f"{APP}/_sqlite3.pyd")
    add(build, f"{APP}/cryptography-51.0.1.dist-info/licenses/LICENSE")
    add(build, f"{APP}/RNS/Identity.py", b"# loads an identity")
    folder = release.pack(build, tmp_path / "releases", [])
    assert folder == tmp_path / "releases" / f"v{__version__}"
    archive = folder / ARCHIVE
    with zipfile.ZipFile(archive) as zipped:
        assert all(name.startswith("Hermit/") for name in zipped.namelist())
    assert release.read_archive(archive) == release.read_build(build)
    digest, name = (folder / "SHA256SUMS").read_text().split()
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert name == f"*{archive.name}"


def test_older_releases_are_kept(release, build, tmp_path):
    first = (release.pack(build, tmp_path / "releases", []) / ARCHIVE).read_bytes()
    add(build, f"{APP}/PySide6/another.dll")
    folder = release.pack(build, tmp_path / "releases", [])
    (kept,) = [other for other in folder.parent.iterdir() if other != folder]
    assert (kept / ARCHIVE).read_bytes() == first != (folder / ARCHIVE).read_bytes()
    assert len(list(kept.iterdir())) == 4


def test_release_can_be_installed_by_the_updater(release, build, tmp_path):
    folder = release.pack(build, tmp_path / "releases", [])
    directory = release.unpack(folder, tmp_path / "clean")
    assert release.read_build(directory) == release.read_build(build)
    with pytest.raises(release.ReleaseError, match="already exists"):
        release.unpack(folder, tmp_path / "clean")


def test_notes_and_report(release, build, tmp_path):
    folder = release.pack(build, tmp_path / "releases", [])
    assert (folder / "RELEASE_NOTES.md").read_text("utf-8") == "New.\n\n### Fixed\n\n- A\n"
    report = (folder / "RELEASE_REPORT.txt").read_text("utf-8")
    digest = hashlib.sha256((folder / ARCHIVE).read_bytes()).hexdigest()
    assert digest in report and "[ok]" in report
    assert "can verify updates" in report
    with pytest.raises(release.ReleaseError, match="does not say what is new"):
        release.notes_of("9.9.9", "## 9.9.90 — today\n")


@pytest.mark.parametrize(
    "name",
    [
        "identity",
        f"{APP}/RNS/identity",
        "hermit.db",
        f"{APP}/hermit.db-wal",
        "hermit.db.v3.bak",
        "logs/hermit.log",
        f"{APP}/tor/torrc",
        f"{APP}/tor/data/control_auth_cookie",
        f"{APP}/tor/data/cached-microdescs",
        f"{APP}/tor/data/state",
        f"{APP}/tor/hidden_service/hs_ed25519_secret_key",
        "credentials/a.credential",
        f"{APP}/hermit/resources/server.key",
        "profiles/abc/reticulum/config",
        "tests/test_x.py",
        f"{APP}/hermit/application.py",
        ".git/HEAD",
        f"{APP}/tor/obfs4proxy.exe",
        "setup.exe",
        f"{APP}/libcrypto-3-x64.dll",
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
    add(build, f"{APP}/PySide6/harmless.dll", data)
    texts = [r"c:\users\somebody".encode(code) for code in ("utf-8", "utf-16-le")]
    with pytest.raises(release.ReleaseError, match=problem):
        release.check(release.read_build(build), texts)


# --- Paths and names ------------------------------------------------------------------------------

COMPILED = f"{APP}/cryptography/hazmat/bindings/_rust.pyd"
CARGO = rb"C:\Users\runneradmin\.cargo\registry\src\index.crates.io-1\asn1-0.1\src\lib.rs"


@pytest.fixture
def computer(monkeypatch):
    """Let the check run with the account of somebody else."""

    def use(home: str, account: str) -> None:
        for variable in ("HOME", "USERPROFILE"):
            monkeypatch.setenv(variable, home)
        for variable in ("LOGNAME", "USER", "LNAME", "USERNAME"):
            monkeypatch.setenv(variable, account)
        assert str(Path.home()) == home

    return use


def on_github(computer) -> None:
    computer(tool.GITHUB_HOME, "runneradmin")


def on_my_computer(computer) -> None:
    computer(r"C:\Users\Somebody", "Somebody")


@pytest.fixture
def reviewed(release, build, tmp_path, monkeypatch):
    """A build with a library from GitHub, whose path somebody has seen and entered."""
    data = b"\x7f code " + CARGO + b"\x00 more code " + CARGO
    rules = json.loads(release.RULES.read_text("utf-8"))
    (entry,) = [e for e in rules["foreign_paths"] if e["file"].endswith("_rust.pyd")]
    entry["sha256"] = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(release, "RULES", tmp_path / "rules.json")
    release.RULES.write_text(json.dumps(rules), "utf-8")
    add(build, COMPILED, data)
    return data


@pytest.mark.parametrize("where", [on_github, on_my_computer])
def test_path_of_others_is_only_accepted_in_the_reviewed_file(
    release, build, reviewed, computer, tmp_path, where
):
    """Run 53122403486: cryptography is compiled on GitHub, like the release of Hermit."""
    where(computer)
    release.pack(build, tmp_path / "releases")

    def refused() -> bool:
        with pytest.raises(release.ReleaseError, match=r"developer \(c:.users.runneradmin\)"):
            release.check(release.read_build(build))
        return True

    add(build, COMPILED, reviewed + b"\x00")  # Another version, or compiled by somebody else.
    assert refused()
    add(build, COMPILED, reviewed)
    add(build, f"{APP}/cryptography/hazmat/bindings/_other.pyd", reviewed)
    assert refused()


@pytest.mark.parametrize(
    ("where", "secret", "problem"),
    [
        (on_my_computer, rb"C:\Users\Somebody\.cargo\registry\src\lib.rs", "developer"),
        (on_my_computer, rb"C:\Users\runneradmin\AppData\Local\Temp\hermit", "developer"),
        (on_github, rb"C:\Users\runneradmin\AppData\Local\Temp\hermit", "developer"),
        (
            on_github,
            b"-----BEGIN PRIVATE KEY-----\n" + b"QUJD" * 20 + b"\n-----END PRIVATE KEY-----",
            "private key",
        ),
    ],
)
def test_reviewed_file_is_still_searched_for_everything_else(
    release, build, reviewed, computer, where, secret, problem
):
    """Even if somebody has entered the SHA-256 without looking at the whole file."""
    where(computer)
    data = reviewed + b"\x00" + secret
    rules = release.RULES.read_text("utf-8")
    old, new = (hashlib.sha256(content).hexdigest() for content in (reviewed, data))
    assert old in rules
    release.RULES.write_text(rules.replace(old, new), "utf-8")
    add(build, COMPILED, data)
    with pytest.raises(release.ReleaseError, match=problem):
        release.check(release.read_build(build))


@pytest.mark.parametrize(
    ("home", "account"),
    [
        (r"C:\Users\Somebody", "Somebody"),
        (r"C:\Users\User", "User"),  # The name is common, but the path is not.
        ("C:\\Users\\Иван", "Иван"),
        (tool.GITHUB_HOME, "runneradmin"),
    ],
)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
def test_own_paths_are_found_in_every_spelling(release, build, computer, home, account, encoding):
    computer(home, account)
    spellings = [
        f"{home}\\Hermit\\main.py",
        f"{home.upper()}\\x" if home.isascii() else f"{home}\\x",
        "file:///" + home.replace("\\", "/") + "/Hermit",
        json.dumps({"source": f"{home}\\Hermit"}, ensure_ascii=False),
        repr([f"{home}\\Hermit"]),
        str(release.ROOT / "src" / "hermit" / "main.py"),
    ]
    for name in (COMPILED, f"{APP}/PySide6/QtCore.pyd", f"{APP}/lxmf-1.dist-info/METADATA"):
        for text in spellings:
            files = release.read_build(build) | {name: f"… {text} …".encode(encoding)}
            with pytest.raises(release.ReleaseError, match=rf"of the developer \(.*{name}"):
                release.check(files)


def test_names_are_found_but_not_those_of_everybody(release, build, computer):
    computer(r"D:\Home", "Kowalski")
    add(build, f"{APP}/PySide6/a.dll", b"made by KOWALSKI")
    with pytest.raises(release.ReleaseError, match=r"developer \(kowalski\)"):
        release.check(release.read_build(build))
    computer(r"D:\Home", "runneradmin")
    add(build, f"{APP}/PySide6/a.dll", b"made by runneradmin, a user")
    release.check(release.read_build(build))


def foreign_paths() -> list[dict]:
    return json.loads(tool.RULES.read_text("utf-8"))["foreign_paths"]


def test_exceptions_are_narrow():
    """One file, one content, and never a path that could belong to a person."""
    locked = (tool.ROOT / "requirements-lock.txt").read_text("utf-8").split()
    for entry in foreign_paths():
        assert set(entry) == {"package", "file", "sha256", "path", "reason"} and entry["reason"]
        assert entry["package"] in locked, "see “Paths of others” in docs/BUILDING.md"
        assert entry["file"].startswith("{app}/") and "*" not in entry["file"]
        assert len(bytes.fromhex(entry["sha256"])) == 32
        inside = entry["path"].removeprefix(tool.GITHUB_HOME + "\\")
        assert inside != entry["path"] and inside.count("\\") >= 3


@pytest.mark.skipif(sys.platform != "win32", reason="the packages for Windows are not here")
@pytest.mark.parametrize("where", [on_github, on_my_computer])
@pytest.mark.parametrize("entry", foreign_paths(), ids=lambda entry: entry["package"])
def test_real_files_of_packages_can_be_published(release, build, computer, where, entry):
    package, _, locked = entry["package"].partition("==")
    if version(package) != locked:
        pytest.skip(f"{package} {version(package)} is installed, and never gets into a release")
    name = entry["file"].removeprefix("{app}/")
    add(build, f"{APP}/{name}", (Path(sysconfig.get_path("purelib")) / name).read_bytes())
    where(computer)
    release.check(release.read_build(build))


def test_text_about_keys_is_no_key(release, build):
    text = b"-----BEGIN RSA PRIVATE KEY-----\x00-----BEGIN PUBLIC"
    add(build, f"{APP}/PySide6/crypto.dll", text)
    release.check(release.read_build(build), [])


def test_missing_and_changed_files_are_found(release, build):
    (build / f"{APP}/python312.dll").rename(build / f"{APP}/python311.dll")
    add(build, f"{APP}/tor/tor.exe", b"another program")
    with pytest.raises(release.ReleaseError) as caught:
        release.check(release.read_build(build), [])
    assert f"missing: {APP}/python312.dll" in str(caught.value)
    assert "differs from the pinned file" in str(caught.value)


def test_unsafe_archives_are_refused(release, tmp_path):
    archive = tmp_path / "x.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("../outside.txt", "x")
    with pytest.raises(release.ReleaseError, match="outside"):
        release.read_archive(archive)


def test_changes_after_the_list_was_written_are_found(release, build):
    write(build, "README.txt", b"changed")
    with pytest.raises(release.ReleaseError, match="does not describe this build"):
        release.check(release.read_build(build), [])
    (build / APP / "release.json").write_text("{}")
    with pytest.raises(release.ReleaseError, match="no valid list"):
        release.check(release.read_build(build), [])


@pytest.mark.parametrize(
    "change",
    [
        {"api": "https://localhost:8000"},
        {"repository": "somebody/Hermit"},
        {"authority": "authority.crt"},
        {"hosts": ["github.com", "example.org"]},
    ],
)
def test_builds_for_tests_cannot_be_published(release, build, change):
    source = json.loads((resources.UPDATE / "source.json").read_text("utf-8")) | change
    add(build, f"{UPDATE}/source.json", json.dumps(source).encode())
    with pytest.raises(release.ReleaseError, match="repository of Hermit"):
        release.check(release.read_build(build), [])


def test_trusted_keys(release, build, tmp_path, monkeypatch):
    developer = Developer(tmp_path / "developer")
    monkeypatch.setattr(release, "TRUSTED_ROOT", tmp_path / "root.json")
    release.TRUSTED_ROOT.write_bytes(developer.trusted_root)
    add(build, f"{UPDATE}/root.json", developer.trusted_root)
    report = release.pack(build, tmp_path / "releases", []) / "RELEASE_REPORT.txt"
    assert "can verify updates" in report.read_text("utf-8")
    for key in (developer.root, developer.backup):
        assert key.public_key.keyid[:16] in report.read_text("utf-8")

    add(
        build,
        f"{UPDATE}/root.json",
        developer.trusted_root.replace(b'"expires": "202', b'"expires": "203'),
    )
    with pytest.raises(release.ReleaseError, match="not valid"):
        release.check(release.read_build(build), [])

    add(build, f"{UPDATE}/root.json", developer.trusted_root)
    later = datetime.now(UTC) + timedelta(days=700)
    monkeypatch.setattr(release, "datetime", type("Later", (), {"now": lambda _zone: later}))
    with pytest.raises(release.ReleaseError, match="less than 90 days"):
        release.check(release.read_build(build), [])


def test_release_without_the_keys_of_the_source_code_is_refused(release, build, tmp_path):
    """It would be a version that can never update itself, or that believes somebody else."""
    add(build, f"{UPDATE}/root.json", Developer(tmp_path / "somebody").trusted_root)
    with pytest.raises(release.ReleaseError, match="not the one of the source code"):
        release.check(release.read_build(build), [])
    (build / UPDATE / "root.json").rename(tmp_path / "root.json")
    release.write_list(build)
    with pytest.raises(release.ReleaseError, match=f"missing: {UPDATE}/root.json"):
        release.pack(build, tmp_path / "releases", [])
    assert not (tmp_path / "releases").exists()


def test_tag_has_to_fit_to_the_source_code(release, monkeypatch, capsys):
    release.check_tag(f"v{__version__}")
    for tag in (__version__, "v9.9.9", f"v{__version__}.1", "vulnerable", ""):
        with pytest.raises(release.ReleaseError):
            release.check_tag(tag)


def test_numbers_for_windows_grow_with_the_version(release):
    versions = [
        "0.3.1-alpha.1",
        "0.3.1-alpha.10",
        "0.3.1-beta.1",
        "0.3.1-rc.2",
        "0.3.1",
        "0.4.0-alpha.1",
    ]
    numbers = [release.file_version(version) for version in versions]
    assert numbers == sorted(numbers) and numbers[0] == (0, 3, 1, 1)
    for text in ("0.3", "0.3.1-alpha.20000", "1.0.0-dev.1"):
        with pytest.raises(release.ReleaseError):
            release.file_version(text)
