"""Creates and signs the list of versions that Hermit trusts (The Update Framework).

``tools/update_keys.py`` and ``tools/sign_release.py`` are the commands for it. The files of a
directory are exactly what is uploaded to the release ``update-metadata`` on GitHub:

    <n>.root.json       the trusted keys, all versions since the first one
    <n>.targets.json    every version of Hermit
    <n>.snapshot.json
    timestamp.json

The four roles use three keys. The root key only signs the other keys, and stays offline. The
release key signs versions. The timestamp key only says that nothing newer exists, so it can do
little harm on a build server; the release key can do its work too.
"""

import base64
import hashlib
import re
import tempfile
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from securesystemslib.signer import CryptoSigner, Key, SSlibKey
from semver import Version
from tuf.api.metadata import (
    Metadata,
    MetaFile,
    Role,
    Root,
    Snapshot,
    TargetFile,
    Targets,
    Timestamp,
)
from tuf.api.serialization.json import JSONSerializer

from hermit.core.errors import HermitError
from hermit.core.release_version import parse_version
from hermit.models.update import SignedRelease
from hermit.updates.metadata import SignedReleases, artifact_name, describe_for_signing

#: Days until a signature has to be renewed.
LIFETIME = {"root": 730, "targets": 400, "snapshot": 400, "timestamp": 60}
#: Older versions leave the list. Everybody gets the newest one anyway.
KEPT_VERSIONS = 20
_READABLE = JSONSerializer(compact=False)

Clock = Callable[[], datetime]


class RepositoryProblem(Exception):
    """The files are not what they should be. Nothing was signed."""


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


# --- Keys -----------------------------------------------------------------------------------------


def new_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def signer_for(private: Ed25519PrivateKey) -> CryptoSigner:
    return CryptoSigner(private, SSlibKey.from_crypto(private.public_key()))


def save_key(private: Ed25519PrivateKey, file: Path, passphrase: bytes) -> None:
    """Write a new, encrypted file. An existing one is never replaced."""
    if len(passphrase) < 12:
        raise RepositoryProblem("The passphrase needs at least 12 characters.")
    data = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase),
    )
    with file.open("xb") as stream:
        stream.write(data)


def load_key(data: bytes, passphrase: bytes) -> CryptoSigner:
    if b"ENCRYPTED" not in data:
        raise RepositoryProblem("This key is not encrypted. Hermit does not use it.")
    try:
        private = serialization.load_pem_private_key(data, passphrase)
    except ValueError as exc:
        raise RepositoryProblem("The passphrase is wrong, or this is not a key.") from exc
    if not isinstance(private, Ed25519PrivateKey):
        raise RepositoryProblem("This is not a signing key of Hermit.")
    return signer_for(private)


# --- The signed files -----------------------------------------------------------------------------


class UpdateRepository:
    def __init__(self, directory: Path, clock: Clock = now) -> None:
        self.directory, self._clock = directory, clock

    # --- Reading ----------------------------------------------------------------------------------

    def check_like_hermit(self, trusted: bytes, archive: Path | None = None) -> list[SignedRelease]:
        """Read the files exactly like a Hermit that contains the key list ``trusted``.

        The files may come from the Internet, so this has to be done before they are signed again.
        """

        def read(address: str) -> Iterator[bytes]:
            yield (self.directory / address.rpartition("/")[2]).read_bytes()

        with tempfile.TemporaryDirectory(prefix="hermit-signing-") as copy:
            releases = SignedReleases(Path(copy), trusted)
            try:
                known = releases.refresh("https://localhost/", read)
                if archive is not None:
                    (release,) = [entry for entry in known if entry.artifact == archive.name]
                    releases.verify(release, archive)
            except (HermitError, ValueError) as exc:
                raise RepositoryProblem(f"Hermit would refuse these files: {exc}") from exc
        return known

    @property
    def root(self) -> Metadata[Root]:
        numbers = [
            int(match.group(1))
            for file in self.directory.glob("*.root.json")
            if (match := re.fullmatch(r"(\d+)\.root\.json", file.name))
        ]
        if not numbers:
            raise RepositoryProblem(f"There is no root.json in {self.directory}")
        return Metadata[Root].from_file(str(self.directory / f"{max(numbers)}.root.json"))

    @property
    def timestamp(self) -> Metadata[Timestamp]:
        return self._checked(Timestamp.type, self.directory / "timestamp.json")

    @property
    def snapshot(self) -> Metadata[Snapshot]:
        version = self.timestamp.signed.snapshot_meta.version
        return self._checked(Snapshot.type, self.directory / f"{version}.snapshot.json")

    @property
    def targets(self) -> Metadata[Targets]:
        version = self.snapshot.signed.meta["targets.json"].version
        return self._checked(Targets.type, self.directory / f"{version}.targets.json")

    def _checked(self, role: str, file: Path) -> Metadata:
        """Never continue the work of somebody else: every file needs a valid signature."""
        try:
            metadata = Metadata.from_file(str(file))
            self.root.signed.verify_delegate(role, metadata.signed_bytes, metadata.signatures)
        except Exception as exc:
            raise RepositoryProblem(f"{file.name} is missing or not signed correctly.") from exc
        return metadata

    # --- Keys -------------------------------------------------------------------------------------

    def create(
        self, root_keys: Iterable[CryptoSigner], release: CryptoSigner, timestamp: CryptoSigner
    ) -> bytes:
        """Start with an empty list. Returns the root file that a build has to contain."""
        self.directory.mkdir(parents=True, exist_ok=True)
        if any(self.directory.iterdir()):
            raise RepositoryProblem(f"{self.directory} is not empty.")
        signers = list(root_keys)
        root = Root(version=1, expires=self._expiry("root"), consistent_snapshot=True)
        self._assign(root, [signer.public_key for signer in signers], release, timestamp)
        self._write_root(root, signers)
        self._write_all(Targets(version=1, expires=self._expiry("targets")), 1, 1, release)
        return (self.directory / "1.root.json").read_bytes()

    def change_keys(
        self,
        current_root: CryptoSigner,
        root_keys: Iterable[Key],
        release: CryptoSigner,
        timestamp: CryptoSigner,
        new_root: CryptoSigner | None = None,
    ) -> None:
        """Trust other keys from now on, or renew the signature. Old programs learn it by itself.

        It has to be signed with an old and with a new root key.
        """
        old = self.root.signed
        if current_root.public_key.keyid not in old.roles[Root.type].keyids:
            raise RepositoryProblem("This is not a trusted root key.")
        targets, snapshot = self.targets.signed, self.snapshot.signed
        stamp = self.timestamp.signed
        root = Root(old.version + 1, expires=self._expiry("root"), consistent_snapshot=True)
        self._assign(root, list(root_keys), release, timestamp)
        signers = [current_root] + ([new_root] if new_root is not None else [])
        if not {signer.public_key.keyid for signer in signers} & set(root.roles["root"].keyids):
            raise RepositoryProblem("One of the new root keys has to sign as well.")
        self._write_root(root, signers)
        targets.version += 1
        targets.expires = self._expiry("targets")
        self._write_all(targets, snapshot.version + 1, stamp.version + 1, release)

    def _assign(
        self, root: Root, root_keys: list[Key], release: CryptoSigner, timestamp: CryptoSigner
    ) -> None:
        for key in root_keys:
            root.add_key(key, Root.type)
        for role in (Targets.type, Snapshot.type, Timestamp.type):
            root.add_key(release.public_key, role)
        root.add_key(timestamp.public_key, Timestamp.type)
        root.roles[Root.type] = Role(root.roles[Root.type].keyids, 1)

    # --- Versions ---------------------------------------------------------------------------------

    def add(
        self,
        archive: Path,
        version: str,
        installed_size: int,
        minimum_updater_version: str,
        notes: str,
        release: CryptoSigner,
    ) -> None:
        """Offer a version to everybody."""
        name = artifact_name(version)
        if archive.name != name:
            raise RepositoryProblem(f"The archive has to be called {name}.")
        targets = self.targets.signed
        if name in targets.targets:
            raise RepositoryProblem(f"Version {version} is already signed. Use a new number.")
        target = TargetFile.from_file(name, str(archive), ["sha256"])
        target.unrecognized_fields["custom"] = describe_for_signing(
            version,
            installed_size,
            minimum_updater_version,
            self._clock().isoformat().replace("+00:00", "Z"),
            notes,
        )
        targets.targets[name] = target
        by_age = sorted(targets.targets, key=lambda name: _version_of(targets.targets[name]))
        for old in by_age[:-KEPT_VERSIONS]:
            del targets.targets[old]
        self._replace_targets(targets, release)

    def withdraw(self, version: str, release: CryptoSigner) -> None:
        """Do not offer a broken version any more."""
        targets = self.targets.signed
        if targets.targets.pop(artifact_name(version), None) is None:
            raise RepositoryProblem(f"Version {version} is not in the list.")
        self._replace_targets(targets, release)

    def refresh(self, signer: CryptoSigner) -> None:
        """Confirm that this is still the newest state. The timestamp key is enough."""
        stamp = self.timestamp.signed
        stamp.version += 1
        stamp.expires = self._expiry("timestamp")
        self._write("timestamp.json", Metadata(stamp), signer, Timestamp.type)

    def _replace_targets(self, targets: Targets, release: CryptoSigner) -> None:
        snapshot, stamp = self.snapshot.signed, self.timestamp.signed
        targets.version += 1
        targets.expires = self._expiry("targets")
        self._write_all(targets, snapshot.version + 1, stamp.version + 1, release)

    # --- Writing ----------------------------------------------------------------------------------

    def _expiry(self, role: str) -> datetime:
        return self._clock() + timedelta(days=LIFETIME[role])

    def _write_root(self, root: Root, signers: list[CryptoSigner]) -> None:
        metadata = Metadata(root)
        for signer in signers:
            metadata.sign(signer, append=True)
        (self.directory / f"{root.version}.root.json").write_bytes(metadata.to_bytes(_READABLE))

    def _write_all(
        self, targets: Targets, snapshot: int, stamp: int, release: CryptoSigner
    ) -> None:
        data = self._write(
            f"{targets.version}.targets.json", Metadata(targets), release, Targets.type
        )
        meta = {"targets.json": MetaFile(targets.version, len(data), _hashes(data))}
        data = self._write(
            f"{snapshot}.snapshot.json",
            Metadata(Snapshot(snapshot, expires=self._expiry("snapshot"), meta=meta)),
            release,
            Snapshot.type,
        )
        self._write(
            "timestamp.json",
            Metadata(
                Timestamp(
                    stamp,
                    expires=self._expiry("timestamp"),
                    snapshot_meta=MetaFile(snapshot, len(data), _hashes(data)),
                )
            ),
            release,
            Timestamp.type,
        )

    def _write(self, name: str, metadata: Metadata, signer: CryptoSigner, role: str) -> bytes:
        if signer.public_key.keyid not in self.root.signed.roles[role].keyids:
            raise RepositoryProblem(f"This key may not sign {role}.")
        metadata.sign(signer)
        data = metadata.to_bytes(_READABLE)
        (self.directory / name).write_bytes(data)
        return data


def _version_of(target: TargetFile) -> Version:
    version = parse_version(target.custom["version"])
    assert version is not None
    return version


def _hashes(data: bytes) -> dict[str, str]:
    return {"sha256": hashlib.sha256(data).hexdigest()}


# --- Checksums ------------------------------------------------------------------------------------


def sign_checksums(file: Path, signer: CryptoSigner) -> Path:
    """Write ``SHA256SUMS.sig``, for people who download an archive with their browser."""
    signature = base64.b64encode(bytes.fromhex(signer.sign(file.read_bytes()).signature))
    result = file.with_name(f"{file.name}.sig")
    result.write_bytes(signature + b"\n")
    return result


def check_checksums(file: Path, root: Root) -> bool:
    """Whether the checksums were signed with a trusted release key."""
    signature = base64.b64decode(file.with_name(f"{file.name}.sig").read_bytes())
    for key_id in root.roles[Targets.type].keyids:
        public = Ed25519PublicKey.from_public_bytes(
            bytes.fromhex(root.keys[key_id].keyval["public"])
        )
        try:
            public.verify(signature, file.read_bytes())
            return True
        except InvalidSignature:
            continue
    return False
