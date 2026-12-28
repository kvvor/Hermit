"""Signed descriptions of releases, protected by The Update Framework (https://theupdateframework.io).

The library ``python-tuf`` does everything that matters: it checks the signatures and the chain of
trusted keys, refuses expired and older descriptions, and binds each archive to its size and hash.
Hermit only provides the connection and reads the result.

    root       the trusted keys. Changed with a key that is not on any build computer
    targets    every version with its size, hash, platform and release notes
    snapshot   which version of ``targets`` belongs together
    timestamp  that this is still the newest state. Expires after a short time
"""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path

from tuf.api.exceptions import (
    DownloadError,
    DownloadHTTPError,
    ExpiredMetadataError,
    LengthOrHashMismatchError,
    RepositoryError,
)
from tuf.api.metadata import Metadata, TargetFile, Targets
from tuf.ngclient import FetcherInterface, Updater, UpdaterConfig

from hermit.core.errors import UntrustedUpdateError, UpdateError
from hermit.core.release_version import channel_of, parse_version
from hermit.models.update import SignedRelease

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_LIMITS = UpdaterConfig(max_root_rotations=64, targets_max_length=2_000_000)
_MAX_NOTES = 40_000

EXPIRED = (
    "The signed list of versions has expired, so Hermit cannot say whether there is a new one. "
    "The developer has to sign it again. Your version keeps working."
)
UNTRUSTED = (
    "Hermit could not verify the signed list of versions. Nothing was changed, and your version "
    "keeps working."
)
CHANGED = (
    "Hermit could not verify the authenticity of the downloaded update. It was not installed, and "
    "your version keeps working."
)
UNWRITABLE = "Hermit could not store the information about updates."

#: Returns the content of an address in pieces. Raises ``FileNotFoundError`` if it does not exist.
Fetch = Callable[[str], Iterator[bytes]]


class _Fetcher(FetcherInterface):
    """Gives the library a connection. Its own one would not know anything of Tor."""

    def __init__(self, fetch: Fetch) -> None:
        self._get = fetch
        #: The reason of the application, which the library would otherwise hide.
        self.problem: UpdateError | None = None

    def _fetch(self, url: str) -> Iterator[bytes]:
        try:
            yield from self._get(url)
        except FileNotFoundError as exc:
            raise DownloadHTTPError("not found", 404) from exc
        except UpdateError as exc:
            self.problem = exc
            raise DownloadError(type(exc).__name__) from exc


class SignedReleases:
    """The verified list of versions, and its copy on this computer.

    The copy is never trusted either: it is verified in the same way whenever it is used.
    """

    def __init__(self, directory: Path, root: bytes) -> None:
        self._directory, self._root = directory, root
        self._updater: Updater | None = None

    def refresh(self, address: str, fetch: Fetch) -> list[SignedRelease]:
        """Get the newest state. Raises ``UpdateError``, or ``UntrustedUpdateError``."""
        fetcher = _Fetcher(fetch)
        self._updater = None
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            updater = Updater(
                str(self._directory),
                address,
                fetcher=fetcher,
                config=_LIMITS,
                bootstrap=self._root,
            )
            updater.refresh()
            releases = self._read(updater)
        except ExpiredMetadataError as exc:
            log.warning("The update metadata has expired")
            raise UpdateError(EXPIRED) from exc
        except RepositoryError as exc:
            log.error("The update metadata was refused: %s", type(exc).__name__)
            raise UntrustedUpdateError(UNTRUSTED) from exc
        except DownloadError as exc:
            if fetcher.problem is not None:
                raise fetcher.problem from exc
            log.info("The update metadata was not received: %s", type(exc).__name__)
            raise UpdateError("The signed list of versions was not found on GitHub.") from exc
        except OSError as exc:
            raise UpdateError(UNWRITABLE) from exc
        self._updater = updater
        return releases

    def load(self) -> list[SignedRelease]:
        """Verify the copy on this computer, without any connection."""

        def read_copy(address: str) -> Iterator[bytes]:
            name = address.rpartition("/")[2].split(".", 1)[-1]
            if name == "root.json":  # Newer ones are found in the directory by the library.
                raise FileNotFoundError(name)
            yield (self._directory / (name if name != "json" else "timestamp.json")).read_bytes()

        return self.refresh("https://localhost/", read_copy)

    def verify(self, release: SignedRelease, archive: Path) -> None:
        """Compare size and hash of a file with the signed values."""
        target = self._updater.get_targetinfo(release.artifact) if self._updater else None
        if target is None:
            raise UntrustedUpdateError(CHANGED)
        try:
            with archive.open("rb") as file:
                target.verify_length_and_hashes(file)
        except LengthOrHashMismatchError as exc:
            log.error("A downloaded update differs from its signed description")
            raise UntrustedUpdateError(CHANGED) from exc
        except OSError as exc:
            raise UpdateError("The downloaded update cannot be read.") from exc

    def _read(self, updater: Updater) -> list[SignedRelease]:
        """The library only answers questions about known names. They are in the verified file."""
        listed = Metadata[Targets].from_file(str(self._directory / "targets.json"))
        releases = []
        for name in listed.signed.targets:
            target = updater.get_targetinfo(name)
            release = _describe(target) if target is not None else None
            if release is None:
                log.info("A signed file was left out, because its description is not known")
            else:
                releases.append(release)
        return sorted(releases, key=lambda entry: parse_version(entry.version), reverse=True)


def _describe(target: TargetFile) -> SignedRelease | None:
    """Read what the developer has written about a file. Unknown formats are left out."""
    values = target.custom
    if not isinstance(values, dict) or values.get("schema_version") != SCHEMA_VERSION:
        return None
    version = parse_version(values.get("version"))
    if (
        version is None
        or (values.get("platform"), values.get("architecture")) != ("windows", "x86_64")
        or target.path != artifact_name(str(version))
        or parse_version(values.get("minimum_updater_version")) is None
        or not isinstance(values.get("installed_size"), int)
        or "sha256" not in target.hashes
    ):
        return None
    notes, published = values.get("release_notes", ""), values.get("published_at", "")
    return SignedRelease(
        version=str(version),
        channel=channel_of(version),
        artifact=target.path,
        size=target.length,
        sha256=target.hashes["sha256"],
        installed_size=values["installed_size"],
        minimum_updater_version=values["minimum_updater_version"],
        published_at=published if isinstance(published, str) else "",
        notes=notes[:_MAX_NOTES] if isinstance(notes, str) else "",
    )


def artifact_name(version: str) -> str:
    return f"Hermit-v{version}-Windows-x64.zip"


def describe_for_signing(
    version: str, installed_size: int, minimum_updater_version: str, published_at: str, notes: str
) -> dict[str, object]:
    """The part of ``targets`` that :func:`_describe` reads. Used by the signing tool."""
    parsed = parse_version(version)
    if parsed is None:
        raise ValueError(f"not a version of Hermit: {version}")
    return {
        "schema_version": SCHEMA_VERSION,
        "version": str(parsed),
        "channel": str(channel_of(parsed)),
        "platform": "windows",
        "architecture": "x86_64",
        "installed_size": installed_size,
        "minimum_updater_version": minimum_updater_version,
        "published_at": published_at,
        "release_notes": notes,
    }
