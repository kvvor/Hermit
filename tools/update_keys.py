"""Create and change the keys that updates of Hermit are signed with. See docs/SIGNING.md.

    python tools/update_keys.py create     once, before the first release that can update itself
    python tools/update_keys.py show       which keys are trusted, and until when
    python tools/update_keys.py renew      extend the trust in the same keys
    python tools/update_keys.py replace release      a new key instead of a lost or stolen one

The keys are encrypted files in a folder outside of the project. No command prints a private key,
sends anything, or replaces an existing key file.

    root.pem, root-backup.pem    only sign the list of trusted keys. Keep them offline, apart
    release.pem                  signs versions
    timestamp.pem                only confirms that nothing newer exists
"""

import argparse
import sys
from pathlib import Path

from securesystemslib.signer import CryptoSigner
from tuf.api.metadata import Root

import signing
from signing import KEYS, METADATA, TRUSTED_ROOT, ask_passphrase
from update_repository import RepositoryProblem, UpdateRepository, load_key, new_key, save_key

OFFLINE, ONLINE = "root keys", "release key"


def create(keys: Path, metadata: Path) -> None:
    keys = signing.outside_of_the_project(keys)
    if TRUSTED_ROOT.exists():
        raise RepositoryProblem(f"Hermit already trusts a key: {TRUSTED_ROOT}")
    names = ("root", "root-backup", "release", "timestamp")
    if any((keys / f"{name}.pem").exists() for name in names):
        raise RepositoryProblem(f"There are already keys in {keys}. They are never replaced.")
    print("Two passphrases are needed. Write them down and keep them apart from the key files.")
    offline = ask_passphrase(OFFLINE, is_new=True)
    online = ask_passphrase(ONLINE, is_new=True)
    if offline == online:
        raise RepositoryProblem("Use different passphrases for the root keys and the release key.")
    keys.mkdir(parents=True, exist_ok=True)
    signers = {}
    for name in names:
        file, passphrase = keys / f"{name}.pem", offline if name.startswith("root") else online
        save_key(new_key(), file, passphrase)
        # What counts is what can be read again.
        signers[name] = load_key(file.read_bytes(), passphrase)
    repository = UpdateRepository(metadata)
    root = repository.create(
        [signers["root"], signers["root-backup"]], signers["release"], signers["timestamp"]
    )
    repository.check_like_hermit(root)
    TRUSTED_ROOT.write_bytes(root)
    print(f"\nKeys            {keys}")
    print(f"Signed list     {metadata}")
    print(f"Trusted by      {TRUSTED_ROOT}")
    print(
        "\nNow copy root.pem and root-backup.pem to two different offline media, and check the\n"
        "copies. Whoever loses both can never change the keys again. Commit root.json; it only\n"
        "contains public keys."
    )


def renew(keys: Path, metadata: Path, replaced: str | None = None) -> None:
    """Sign the list of trusted keys again, with the same keys or with one other."""
    keys = signing.outside_of_the_project(keys)
    repository = UpdateRepository(metadata)
    repository.check_like_hermit(signing.trusted_root())
    old = repository.root.signed
    offline, online = ask_passphrase(OFFLINE), ask_passphrase(ONLINE)

    def signer(name: str) -> tuple[Path, CryptoSigner]:
        """The newest file of a key: ``release-2.pem`` replaces ``release.pem``."""
        files = list(keys.glob(f"{name}-[0-9]*.pem"))
        file = max(
            files, key=lambda f: int(f.stem.rpartition("-")[2]), default=keys / f"{name}.pem"
        )
        if name == "root" and not file.exists():
            file = keys / "root-backup.pem"
        return file, load_key(file.read_bytes(), offline if name.startswith("root") else online)

    signers = {name: signer(name)[1] for name in ("release", "timestamp")}
    (root_file, root), new_root = signer("root"), None
    root_keys = [old.keys[key_id] for key_id in old.roles[Root.type].keyids]
    if replaced is not None:
        number = 2 + sum(1 for _ in keys.glob(f"{replaced}-[0-9]*.pem"))
        file = keys / f"{replaced}-{number}.pem"
        passphrase = offline if replaced == "root" else online
        save_key(new_key(), file, passphrase)
        fresh = load_key(file.read_bytes(), passphrase)
        print(f"New key         {file}")
        if replaced == "root":
            # With the backup, a lost key is replaced. Otherwise, the one that was used now.
            is_kept = root_file.stem == "root-backup"
            used = root.public_key.keyid
            root_keys = [key for key in root_keys if (key.keyid == used) is is_kept]
            root_keys.append(fresh.public_key)
            new_root = fresh
        else:
            signers[replaced] = fresh
    repository.change_keys(root, root_keys, signers["release"], signers["timestamp"], new_root)
    repository.check_like_hermit(signing.trusted_root())
    print(f"Signed list     {metadata}")
    print("Existing copies of Hermit accept the new keys as soon as this folder is uploaded.")


def show(metadata: Path) -> None:
    repository = UpdateRepository(metadata)
    versions = repository.check_like_hermit(signing.trusted_root())
    root = repository.root.signed
    print(f"Trusted keys, list {root.version}, valid until {root.expires:%Y-%m-%d}")
    for role in ("root", "targets", "snapshot", "timestamp"):
        print(f"  {role:<12} {', '.join(key[:16] for key in root.roles[role].keyids)}")
    for name, part in (("versions", repository.targets), ("timestamp", repository.timestamp)):
        print(f"Signature of {name:<12} valid until {part.signed.expires:%Y-%m-%d}")
    print("Versions        " + (", ".join(entry.version for entry in versions) or "none yet"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["create", "show", "renew", "replace"])
    parser.add_argument("key", choices=["root", "release", "timestamp"], nargs="?")
    parser.add_argument("--keys", type=Path, default=KEYS, help=f"default: {KEYS}")
    parser.add_argument("--metadata", type=Path, default=METADATA, help=f"default: {METADATA}")
    arguments = parser.parse_args(argv)
    keys, metadata = arguments.keys, arguments.metadata.resolve()
    if (arguments.action == "replace") != (arguments.key is not None):
        parser.error("name a key, but only for “replace”")
    actions = {
        "create": lambda: create(keys, metadata),
        "show": lambda: show(metadata),
        "renew": lambda: renew(keys, metadata),
        "replace": lambda: renew(keys, metadata, arguments.key),
    }
    return signing.run(actions[arguments.action])


if __name__ == "__main__":
    sys.exit(main())
