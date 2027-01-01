"""Sign a release of Hermit, so that existing copies accept it as an update. See docs/SIGNING.md.

    python tools/sign_release.py sign releases/v<version>     needs release.pem
    python tools/sign_release.py check releases/v<version>    needs no key
    python tools/sign_release.py withdraw <version>           do not offer a broken version
    python tools/sign_release.py renew                        needs timestamp.pem or release.pem

``--metadata`` is a copy of the files in the release ``update-metadata`` on GitHub. They are
verified with the key list in the source code before anything is added. Nothing is uploaded.

On a build server, the encrypted key is in HERMIT_SIGNING_KEY and its passphrase in
HERMIT_SIGNING_PASSPHRASE. Otherwise the passphrase is asked for.
"""

import argparse
import json
import sys
import zipfile
from pathlib import Path

from securesystemslib.signer import CryptoSigner

import signing
from hermit.updater import NEEDS_UPDATER
from hermit.updates.metadata import artifact_name
from hermit.updates.package import FOLDER, MANIFEST, ReleaseManifest, contents_name, digest_of
from release import CHECKSUMS, NOTES
from signing import KEYS, METADATA, TRUSTED_ROOT
from update_repository import (
    RepositoryProblem,
    UpdateRepository,
    check_checksums,
    load_key,
    sign_checksums,
)


def get_signer(key: Path) -> CryptoSigner:
    data, passphrase = (
        signing.variable(signing.KEY_VARIABLE),
        signing.variable(signing.PASSPHRASE_VARIABLE),
    )
    encoded = data.encode() if data else signing.outside_of_the_project(key).read_bytes()
    return load_key(
        encoded, passphrase.encode() if passphrase else signing.ask_passphrase(f"key {key.stem}")
    )


def read_release(folder: Path) -> tuple[Path, ReleaseManifest]:
    """The archive of a release, after its checksum was compared."""
    version = folder.resolve().name.removeprefix("v")
    archive = folder / artifact_name(version)
    listed = dict(
        reversed(line.split(" *", 1)) for line in (folder / CHECKSUMS).read_text().splitlines()
    )
    if listed != {archive.name: digest_of(archive)}:
        raise RepositoryProblem(f"{CHECKSUMS} does not describe {archive.name}.")
    with zipfile.ZipFile(archive) as zipped:
        try:
            data = zipped.read(f"{FOLDER}/{contents_name(version)}/{MANIFEST}")
            manifest = ReleaseManifest.parse(data)
        except (KeyError, ValueError, TypeError) as exc:
            raise RepositoryProblem("The archive has no valid list of files.") from exc
    if manifest.version != version:
        raise RepositoryProblem("The archive contains another version.")
    return archive, manifest


def keys_inside(archive: Path, version: str) -> bytes:
    """The key list in the archive itself. It decides whether this version finds the next one."""
    name = f"{FOLDER}/{contents_name(version)}/hermit/resources/update/{TRUSTED_ROOT.name}"
    with zipfile.ZipFile(archive) as zipped:
        try:
            return zipped.read(name)
        except KeyError as exc:
            raise RepositoryProblem(
                "The archive contains no trusted key, so this version could never update itself. "
                "Build it again."
            ) from exc


def sign(folder: Path, metadata: Path, key: Path) -> None:
    trusted, repository = signing.trusted_root(), UpdateRepository(metadata)
    archive, manifest = read_release(folder)
    known = repository.check_like_hermit(trusted)
    repository.check_like_hermit(keys_inside(archive, manifest.version))
    if known and manifest.version in {entry.version for entry in known}:
        raise RepositoryProblem(f"Version {manifest.version} is already signed. Use a new number.")
    signer = get_signer(key)
    notes = (folder / NOTES).read_text("utf-8")
    sign_checksums(folder / CHECKSUMS, signer)
    repository.add(archive, manifest.version, manifest.size, NEEDS_UPDATER, notes, signer)
    check(folder, metadata)
    print(f"\nHermit {manifest.version} is signed, but not published. Upload in this order:")
    print(f"  1. everything in {folder} to the release v{manifest.version}")
    print(f"  2. everything in {metadata} to the release update-metadata, timestamp.json last")


def check(folder: Path, metadata: Path, present: Path | None = None) -> None:
    """Do what an existing Hermit will do with these files, which may know ``present`` ones."""
    repository = UpdateRepository(metadata)
    archive, manifest = read_release(folder)
    for keys in (signing.trusted_root(), keys_inside(archive, manifest.version)):
        repository.check_like_hermit(keys, archive)
    if present is not None:
        _check_order(repository, UpdateRepository(present))
    if not check_checksums(folder / CHECKSUMS, repository.root.signed):
        raise RepositoryProblem(f"{CHECKSUMS}.sig was not made with the release key.")
    (listed,) = [
        entry
        for entry in repository.targets.signed.targets.values()
        if entry.custom["version"] == manifest.version
    ]
    print("Signed description\n" + json.dumps(listed.to_dict(), indent=2, ensure_ascii=False))
    print(f"\n[ok] Hermit accepts version {manifest.version} as an update")
    print("[ok] This version trusts the same keys, so it can find the next one")
    print(f"[ok] {CHECKSUMS}.sig belongs to the release key")


def _check_order(new: UpdateRepository, present: UpdateRepository) -> None:
    """Copies of Hermit refuse everything that is older than what they have already seen."""
    present.check_like_hermit(signing.trusted_root())
    for role in ("root", "timestamp", "snapshot", "targets"):
        before, after = getattr(present, role).signed.version, getattr(new, role).signed.version
        if after < before or (after == before and role != "root"):
            raise RepositoryProblem(
                f"The published {role} has number {before}, this one has {after}. Something was "
                "published after this release was signed. Sign it again with the present files."
            )
    print("[ok] The signed list continues the published one")


def withdraw(version: str, metadata: Path, key: Path) -> None:
    repository = UpdateRepository(metadata)
    repository.check_like_hermit(signing.trusted_root())
    repository.withdraw(version, get_signer(key))
    repository.check_like_hermit(signing.trusted_root())
    print(f"Version {version} is not offered any more as soon as {metadata} is uploaded.")
    print("Copies that have already installed it only change to a version with a higher number.")


def renew(metadata: Path, key: Path) -> None:
    repository = UpdateRepository(metadata)
    repository.check_like_hermit(signing.trusted_root())
    repository.refresh(get_signer(key))
    repository.check_like_hermit(signing.trusted_root())
    print(f"timestamp.json is valid until {repository.timestamp.signed.expires:%Y-%m-%d}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["sign", "check", "withdraw", "renew"])
    parser.add_argument("release", nargs="?", help="a folder, or a version for “withdraw”")
    parser.add_argument("--metadata", type=Path, default=METADATA, help=f"default: {METADATA}")
    parser.add_argument("--after", type=Path, help="for “check”: the files that are published now")
    parser.add_argument("--key", type=Path, help=f"default: release.pem in {KEYS}")
    arguments = parser.parse_args(argv)
    if (arguments.action == "renew") != (arguments.release is None):
        parser.error("name a release, but not for “renew”")
    metadata = arguments.metadata.resolve()
    key = arguments.key or KEYS / "release.pem"
    actions = {
        "sign": lambda: sign(Path(arguments.release), metadata, key),
        "check": lambda: check(Path(arguments.release), metadata, arguments.after),
        "withdraw": lambda: withdraw(arguments.release.removeprefix("v"), metadata, key),
        "renew": lambda: renew(metadata, key),
    }
    return signing.run(actions[arguments.action])


if __name__ == "__main__":
    sys.exit(main())
