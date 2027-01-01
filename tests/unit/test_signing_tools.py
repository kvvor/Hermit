"""The commands of the developer. The keys are made for each test, and nothing is uploaded."""

import hashlib
import json
import shutil
import zipfile

import pytest

import sign_release
import signing
import update_keys
from hermit.core.release_version import parse_version
from hermit.updates.metadata import artifact_name
from update_repository import UpdateRepository, load_key, new_key, signer_for
from update_tools import package_of, release_files

VERSION, NEXT = "0.4.0-alpha.1", "0.4.0-alpha.2"
OFFLINE, ONLINE = "correct horse root", "correct horse release"


@pytest.fixture
def developer(tmp_path, monkeypatch):
    """The answers of the developer, and folders that are not the real ones."""
    monkeypatch.setattr(signing, "TRUSTED_ROOT", tmp_path / "root.json")
    monkeypatch.setattr(update_keys, "TRUSTED_ROOT", tmp_path / "root.json")
    monkeypatch.delenv(signing.KEY_VARIABLE, raising=False)
    monkeypatch.delenv(signing.PASSPHRASE_VARIABLE, raising=False)
    answers = {"root keys": OFFLINE, "release key": ONLINE}

    def ask(what, *, is_new=False):
        return answers.get(what, ONLINE).encode()

    monkeypatch.setattr(update_keys, "ask_passphrase", ask)
    monkeypatch.setattr(signing, "ask_passphrase", ask)

    class Developer:
        keys, metadata = tmp_path / "keys", tmp_path / "update-metadata"
        passphrases = answers

        def manage(self, *arguments):
            return update_keys.main(
                [*arguments, "--keys", str(self.keys), "--metadata", str(self.metadata)]
            )

        def sign(self, *arguments, key="release"):
            options = ["--key", str(self.keys / f"{key}.pem"), "--metadata", str(self.metadata)]
            return sign_release.main([*map(str, arguments), *options])

        def release(self, version, *, keys="root.json"):
            folder = tmp_path / f"v{version}"
            folder.mkdir()
            archive = folder / artifact_name(version)
            name = f"app-{version}/hermit/resources/update/root.json"
            inside = {name: (tmp_path / keys).read_bytes()} if keys else {}
            archive.write_bytes(package_of(version, release_files(version, extra=inside)))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (folder / "SHA256SUMS").write_text(f"{digest} *{archive.name}\n")
            (folder / "RELEASE_NOTES.md").write_text("- Новое", "utf-8")
            return folder

        def versions(self):
            repository = UpdateRepository(self.metadata)
            trusted = (tmp_path / "root.json").read_bytes()
            return [entry.version for entry in repository.check_like_hermit(trusted)]

    return Developer()


@pytest.fixture
def ready(developer):
    assert developer.manage("create") == 0
    return developer


def test_from_the_keys_to_a_signed_version(ready, capsys, tmp_path):
    folder = ready.release(VERSION)
    assert ready.sign("sign", folder) == 0
    output = capsys.readouterr().out
    assert f"Hermit accepts version {VERSION} as an update" in output
    assert ready.versions() == [VERSION]
    assert ready.sign("check", folder) == 0
    (target,) = UpdateRepository(ready.metadata).targets.signed.targets.values()
    with zipfile.ZipFile(folder / artifact_name(VERSION)) as zipped:
        size = sum(
            i.file_size for i in zipped.infolist() if not i.filename.endswith("release.json")
        )
    assert target.custom["installed_size"] == size
    assert target.custom["channel"] == "alpha" and target.custom["release_notes"] == "- Новое"
    # The same number never means two different files.
    assert ready.sign("sign", folder) == 1
    assert "already signed" in capsys.readouterr().err
    assert ready.sign("sign", ready.release(NEXT)) == 0
    assert ready.versions() == [NEXT, VERSION]
    assert ready.sign("withdraw", f"v{NEXT}") == 0
    assert ready.versions() == [VERSION]


def test_no_secret_is_printed_or_stored_openly(ready, capsys):
    ready.sign("sign", ready.release(VERSION))
    ready.manage("show")
    captured = capsys.readouterr()
    printed = captured.out + captured.err
    for file in ready.keys.iterdir():
        data = file.read_bytes()
        assert b"BEGIN ENCRYPTED PRIVATE KEY" in data
        assert data.splitlines()[1].decode() not in printed
        passphrase = OFFLINE if file.name.startswith("root") else ONLINE
        load_key(data, passphrase.encode())
    assert OFFLINE not in printed and ONLINE not in printed
    published = b"".join(file.read_bytes() for file in ready.metadata.iterdir())
    assert b"PRIVATE" not in published
    assert "valid until" in printed


def test_keys_are_never_replaced(ready, capsys, tmp_path):
    before = {file: file.read_bytes() for file in ready.keys.iterdir()}
    assert ready.manage("create") == 1
    assert "already trusts" in capsys.readouterr().err
    (tmp_path / "root.json").rename(tmp_path / "old-root.json")
    assert ready.manage("create") == 1
    assert "never replaced" in capsys.readouterr().err
    assert {file: file.read_bytes() for file in ready.keys.iterdir()} == before


def test_keys_stay_outside_of_the_project(developer, capsys):
    developer.keys = signing.ROOT / "keys"
    assert developer.manage("create") == 1
    assert "outside of the project" in capsys.readouterr().err
    assert not developer.keys.exists()


@pytest.mark.parametrize(
    ("root", "release", "problem"),
    [("short", ONLINE, "12 characters"), (ONLINE, ONLINE, "different passphrases")],
)
def test_weak_choices_are_refused(developer, capsys, root, release, problem):
    developer.passphrases |= {"root keys": root, "release key": release}
    assert developer.manage("create") == 1
    assert problem in capsys.readouterr().err
    assert not (developer.metadata / "1.root.json").exists()


def test_wrong_passphrase_and_wrong_key(ready, capsys):
    folder = ready.release(VERSION)
    assert ready.sign("sign", folder, key="timestamp") == 1
    assert "may not sign targets" in capsys.readouterr().err
    assert ready.versions() == []
    ready.passphrases["key release"] = "something else entirely"
    assert ready.sign("sign", folder) == 1
    assert "passphrase is wrong" in capsys.readouterr().err


def test_changed_files_are_not_signed(ready, capsys):
    folder = ready.release(VERSION)
    (folder / artifact_name(VERSION)).write_bytes(package_of(NEXT))
    assert ready.sign("sign", folder) == 1
    assert "does not describe" in capsys.readouterr().err
    assert not (folder / "SHA256SUMS.sig").exists()


def test_metadata_of_somebody_else_are_not_continued(ready, developer, tmp_path, capsys):
    """Whoever could change the release on GitHub cannot let the developer sign it."""
    folder = ready.release(VERSION)
    trusted = (tmp_path / "root.json").read_bytes()
    (tmp_path / "root.json").rename(tmp_path / "mine.json")
    developer.keys, developer.metadata = tmp_path / "attacker", tmp_path / "attacker-metadata"
    assert developer.manage("create") == 0
    (tmp_path / "root.json").write_bytes(trusted)
    assert ready.sign("sign", folder) == 1
    assert "Hermit would refuse these files" in capsys.readouterr().err


def test_version_that_could_not_update_itself_is_not_signed(ready, tmp_path, capsys):
    """Its users would have to install every later version by hand."""
    folder = ready.release(VERSION, keys=None)
    assert ready.sign("sign", folder) == 1
    assert "contains no trusted key" in capsys.readouterr().err
    somebody = UpdateRepository(tmp_path / "somebody")
    keys = [signer_for(new_key()) for _ in range(3)]
    (tmp_path / "other.json").write_bytes(somebody.create(keys[:1], *keys[1:]))
    other = ready.release(NEXT, keys="other.json")
    assert ready.sign("sign", other) == 1
    assert "Hermit would refuse these files" in capsys.readouterr().err
    assert ready.versions() == []
    assert not (folder / "SHA256SUMS.sig").exists() and not (other / "SHA256SUMS.sig").exists()


def test_build_server_uses_the_variables(ready, monkeypatch, capsys):
    key = (ready.keys / "timestamp.pem").read_text()
    monkeypatch.setenv(signing.KEY_VARIABLE, key)
    monkeypatch.setenv(signing.PASSPHRASE_VARIABLE, ONLINE)
    before = UpdateRepository(ready.metadata).timestamp.signed.version
    assert sign_release.main(["renew", "--metadata", str(ready.metadata)]) == 0
    assert UpdateRepository(ready.metadata).timestamp.signed.version == before + 1
    captured = capsys.readouterr()
    assert ONLINE not in captured.out + captured.err and key not in captured.out


@pytest.mark.parametrize("name", ["release", "timestamp", "root"])
def test_replaced_key_is_accepted_by_existing_copies(ready, name, capsys):
    ready.sign("sign", ready.release(VERSION))
    old = UpdateRepository(ready.metadata).root.signed
    assert ready.manage("replace", name) == 0
    assert (ready.keys / f"{name}-2.pem").is_file() and (ready.keys / f"{name}.pem").is_file()
    new = UpdateRepository(ready.metadata).root.signed
    role = "targets" if name == "release" else name
    assert set(new.roles[role].keyids) != set(old.roles[role].keyids)
    assert ready.versions() == [VERSION]  # Verified with the first list of keys.
    if name == "release":
        assert ready.sign("sign", ready.release(NEXT)) == 1  # The old key is worthless now.
        assert ready.sign("sign", next(ready.keys.parent.glob(f"v{NEXT}")), key="release-2") == 0
    # And once more: the newest key of each kind is used.
    assert ready.manage("replace", name) == 0
    assert (ready.keys / f"{name}-3.pem").is_file()
    assert ready.manage("renew") == 0
    assert VERSION in ready.versions()


def test_older_list_is_not_published_over_a_newer_one(ready, capsys, tmp_path):
    present = tmp_path / "present"
    shutil.copytree(ready.metadata, present)
    folder = ready.release(VERSION)
    assert ready.sign("sign", folder) == 0
    assert ready.sign("check", folder, "--after", present) == 0
    # Meanwhile, the workflow has renewed the published timestamp twice.
    for _ in range(2):
        UpdateRepository(present).refresh(
            load_key((ready.keys / "timestamp.pem").read_bytes(), ONLINE.encode())
        )
    assert ready.sign("check", folder, "--after", present) == 1
    assert "Sign it again" in capsys.readouterr().err


def test_backup_replaces_a_lost_root_key(ready, tmp_path):
    lost, backup = (
        load_key((ready.keys / f"{name}.pem").read_bytes(), OFFLINE.encode()).public_key.keyid
        for name in ("root", "root-backup")
    )
    (ready.keys / "root.pem").rename(tmp_path / "lost.pem")
    assert ready.manage("replace", "root") == 0
    trusted = UpdateRepository(ready.metadata).root.signed.roles["root"].keyids
    assert backup in trusted and lost not in trusted and len(trusted) == 2
    assert ready.versions() == []


def test_needed_updater_is_a_version():
    assert parse_version(sign_release.NEEDS_UPDATER) is not None
    assert json.loads((signing.TRUSTED_ROOT.parent / "source.json").read_text())["repository"]
