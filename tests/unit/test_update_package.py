"""The archive of an update, before anything of it is used."""

import io
import json
import stat
import zipfile

import pytest

from hermit.core.errors import UntrustedUpdateError, UpdateError
from hermit.updates import package
from hermit.updates.package import ReleaseManifest, is_safe_name
from update_tools import archive_of, install, manifest_of, package_of, release_files

V = "0.4.0-alpha.1"


@pytest.fixture
def unpack(tmp_path):
    def run(data, version=V):
        archive = tmp_path / "update.zip"
        archive.write_bytes(data)
        return package.unpack(archive, tmp_path / "staged", version, lambda *_: None)

    return run


def files_below(directory):
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_complete_archive(unpack, tmp_path):
    manifest = unpack(package_of(V))
    found = files_below(tmp_path / "staged")
    assert json.loads(found.pop(f"app-{V}/release.json"))["version"] == V
    assert found == release_files(V)
    assert manifest.version == V
    assert manifest.top_level[-1] == "Hermit.exe"
    assert package.differences(tmp_path / "staged", manifest) == []


def test_progress_ends_with_the_size(tmp_path):
    archive = tmp_path / "update.zip"
    archive.write_bytes(package_of(V))
    seen = []
    manifest = package.unpack(archive, tmp_path / "staged", V, lambda *step: seen.append(step))
    assert seen[-1][1] == manifest.size
    assert [done for done, _ in seen] == sorted(done for done, _ in seen)


def test_long_and_unicode_paths(tmp_path):
    name = f"app-{V}/" + "/".join(["very-long-folder-name-of-a-library"] * 6) + "/file.dll"
    archive = tmp_path / "update.zip"
    archive.write_bytes(package_of(V, release_files(V, extra={name: b"content"})))
    target = tmp_path / "Моя программа (тест) — ü" / ("x" * 60)
    manifest = package.unpack(archive, target, V, lambda *_: None)
    assert package.differences(target, manifest) == []


@pytest.mark.parametrize(
    "name",
    [
        "a.txt", "app-0.4.0/a/b.dll", "Ünïcode.txt", "with space.txt", "a..b", ".hidden", "consul",
    ],
)  # fmt: skip
def test_safe_names(name):
    assert is_safe_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "", "/a", "a/", "a//b", ".", "..", "../a", "a/../b", "a/..", "a\\b", "C:/a", "C:a", "a:b",
        "a.", "a ", "a /b", "con", "CON.txt", "a/nul", "lpt1.dll", "com9", "a\0b", "a\nb", "a?b",
        "a*b", '"a', "a|b", "a<b", "x" * 241, None, 5,
    ],
)  # fmt: skip
def test_unsafe_names(name):
    assert not is_safe_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "Hermit/../evil.exe",
        "Hermit/app-0.4.0-alpha.1/../../evil.exe",
        "Hermit\\evil.exe",
        "/Hermit/evil.exe",
        "C:/evil.exe",
        "evil.exe",
        "Other/evil.exe",
        "Hermit/evil.exe:stream",
        "Hermit/hermit.EXE",  # The same file for Windows.
        "Hermit/nul",
    ],
)
def test_archive_with_a_dangerous_path_is_refused(unpack, tmp_path, name):
    stream = io.BytesIO(package_of(V))
    with zipfile.ZipFile(stream, "a") as zipped:
        info = zipfile.ZipInfo("placeholder")
        info.filename = info.orig_filename = name
        zipped.writestr(info, b"evil")
    with pytest.raises(UntrustedUpdateError):
        unpack(stream.getvalue())
    assert not (tmp_path / "staged").exists()  # Noticed before the first file was written.
    assert not list(tmp_path.rglob("evil*"))


def test_link_in_an_archive_is_refused(unpack, tmp_path):
    stream = io.BytesIO(package_of(V))
    with zipfile.ZipFile(stream, "a") as zipped:
        info = zipfile.ZipInfo("Hermit/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zipped.writestr(info, "C:/Windows")
    with pytest.raises(UntrustedUpdateError):
        unpack(stream.getvalue())
    assert not (tmp_path / "staged").exists()


def test_files_must_be_exactly_the_listed_ones(unpack):
    files = release_files(V)
    listed = manifest_of(V, files).to_json().encode()
    path = f"app-{V}/release.json"
    additional = files | {path: listed, f"app-{V}/more.dll": b"x"}
    missing = {name: data for name, data in files.items() if name != "README.txt"} | {path: listed}
    without_list = files
    for changed in (additional, missing, without_list):
        with pytest.raises(UntrustedUpdateError, match="structure"):
            unpack(archive_of(changed))


@pytest.mark.parametrize("content", [b"program 0.4.0-alpha.2", b"short"])
def test_file_that_differs_from_the_list_is_refused(unpack, content):
    files = release_files(V)
    listed = manifest_of(V, files).to_json().encode()
    files["Hermit.exe"] = content
    with pytest.raises(UntrustedUpdateError, match="damaged"):
        unpack(archive_of(files | {f"app-{V}/release.json": listed}))


def test_archive_of_another_version_is_refused(unpack):
    with pytest.raises(UntrustedUpdateError):
        unpack(package_of("0.4.0-alpha.2"))


@pytest.mark.parametrize("damage", ["cut", "changed", "text", "empty"])
def test_damaged_archive(unpack, damage):
    data = bytearray(package_of(V))
    if damage == "changed":
        position = data.index(b"PK\x03\x04", 200) + 60
        data[position : position + 8] = b"\xff" * 8
    data = {"cut": data[:-300], "changed": data, "text": b"not an archive", "empty": b""}[damage]
    with pytest.raises(UntrustedUpdateError):
        unpack(bytes(data))


def test_huge_archives_are_refused(unpack, monkeypatch):
    monkeypatch.setattr(package, "_MAX_BYTES", 1000)
    with pytest.raises(UntrustedUpdateError):
        unpack(package_of(V))
    monkeypatch.undo()
    monkeypatch.setattr(package, "_MAX_FILES", 3)
    with pytest.raises(UntrustedUpdateError):
        unpack(package_of(V))


def test_full_disk(unpack, monkeypatch):
    def no_space(_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("hermit.updates.package.os.fsync", no_space)
    with pytest.raises(UpdateError) as caught:
        unpack(package_of(V))
    assert not isinstance(caught.value, UntrustedUpdateError)
    assert "disk space" in caught.value.user_message


# --- The list of files ----------------------------------------------------------------------------


def values_of(**changes):
    values = json.loads(manifest_of(V, release_files(V)).to_json())
    return json.dumps(values | changes).encode()


def test_list_can_be_read_again():
    manifest = manifest_of(V, release_files(V))
    assert ReleaseManifest.parse(manifest.to_json().encode()) == manifest


@pytest.mark.parametrize(
    "data",
    [
        b"[]",
        b"{}",
        b"{",
        values_of(schema_version=2),
        values_of(platform="linux"),
        values_of(architecture="arm64"),
        values_of(version="0.4"),
        values_of(updater_version=None),
        values_of(files={}),
        values_of(files={"Hermit.exe": {"size": 1, "sha256": "0" * 64}}),
        values_of(version="0.4.0-alpha.2"),  # The folder has another name.
    ],
)
def test_strange_lists(data):
    with pytest.raises((ValueError, KeyError)):
        ReleaseManifest.parse(data)


# --- Installed versions ---------------------------------------------------------------------------


def test_version_of_an_installation(tmp_path):
    install(tmp_path, "0.4.0-alpha.1")
    assert package.installed_version(tmp_path) == "0.4.0-alpha.1"
    (tmp_path / "app-notes").mkdir()
    (tmp_path / "app-0.3.0-alpha.1").mkdir()
    program = (tmp_path / "Hermit.exe").read_bytes()
    install(tmp_path, "0.4.0-alpha.2")
    assert package.installed_version(tmp_path) == "0.4.0-alpha.2"
    (tmp_path / "Hermit.exe").write_bytes(program)
    assert package.installed_version(tmp_path) == "0.4.0-alpha.1"
    (tmp_path / "Hermit.exe").write_bytes(b"changed by somebody")
    with pytest.raises(UpdateError):
        package.installed_version(tmp_path)


def test_only_listed_files_are_removed(tmp_path):
    install(tmp_path, V)
    manifest = package.read_manifest(tmp_path, V)
    own, changed = tmp_path / f"app-{V}/my notes.txt", tmp_path / f"app-{V}/tor/tor.exe"
    own.write_text("mine")
    changed.write_bytes(b"changed")
    assert not package.remove_listed(tmp_path, manifest)
    left = {name for name in files_below(tmp_path) if name.startswith("app-")}
    assert left == {f"app-{V}/my notes.txt", f"app-{V}/tor/tor.exe", f"app-{V}/release.json"}
    assert (tmp_path / "Hermit.exe").exists()

    install(tmp_path, V)
    own.unlink()
    assert package.remove_listed(tmp_path, manifest)
    assert not (tmp_path / f"app-{V}").exists()
