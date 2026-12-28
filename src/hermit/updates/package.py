"""The structure of a release: which files it has, and how an archive becomes a folder.

    Hermit.exe               the program. It loads everything from its own folder
    HermitUpdater.exe        installs the next version
    app-<version>/           libraries, resources and Tor of exactly this version
    app-<version>/release.json   the list of all files
    README.txt, …            documents

The folder of a version has its name, so an update never changes a file that the old version needs.
The new version becomes active when ``Hermit.exe`` is replaced, which is one single operation.
"""

import hashlib
import json
import logging
import os
import re
import stat
import sys
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from hermit.core.errors import UntrustedUpdateError, UpdateError
from hermit.core.release_version import parse_version

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
PROGRAM = "Hermit.exe"
UPDATER = "HermitUpdater.exe"
MANIFEST = "release.json"
#: The only folder in an archive.
FOLDER = "Hermit"
_CONTENTS = "app-"

_MAX_FILES = 5000
_MAX_BYTES = 1_500_000_000
_MAX_MANIFEST = 3_000_000
_HASH = re.compile(r"[0-9a-f]{64}")
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)
_FORBIDDEN = re.compile(r'[<>:"|?*\\\x00-\x1f]')

STRANGE = "The archive of the update does not have the expected structure. It was not installed."
DAMAGED = "The archive of the update is damaged. It was not installed."
INCOMPLETE = "The installation of Hermit is not complete."
NOT_UNPACKED = "The update could not be unpacked. Check the free disk space."


@dataclass(frozen=True, slots=True)
class FileEntry:
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ReleaseManifest:
    """The list of all files of one version. It does not contain itself."""

    version: str
    updater_version: str
    files: Mapping[str, FileEntry] = field(repr=False)

    @property
    def contents(self) -> str:
        """The folder of this version."""
        return contents_name(self.version)

    @property
    def top_level(self) -> list[str]:
        """The files beside the folder. The program is the last one."""
        names = sorted(name for name in self.files if "/" not in name)
        return [name for name in names if name != PROGRAM] + [PROGRAM]

    @property
    def size(self) -> int:
        return sum(entry.size for entry in self.files.values())

    def to_json(self) -> str:
        files = {
            name: {"size": entry.size, "sha256": entry.sha256}
            for name, entry in sorted(self.files.items())
        }
        values = {
            "schema_version": SCHEMA_VERSION,
            "version": self.version,
            "platform": "windows",
            "architecture": "x86_64",
            "updater_version": self.updater_version,
            "files": files,
        }
        return json.dumps(values, indent=1)

    @classmethod
    def parse(cls, data: bytes) -> "ReleaseManifest":
        """Raises ``ValueError`` if this is not the list of a complete version for Windows."""
        values = json.loads(data)
        if not isinstance(values, dict) or values.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unknown schema")
        if (values.get("platform"), values.get("architecture")) != ("windows", "x86_64"):
            raise ValueError("another platform")
        version = parse_version(values.get("version"))
        if version is None or parse_version(values.get("updater_version")) is None:
            raise ValueError("unknown version")
        files = {}
        for name, entry in dict(values["files"]).items():
            if not is_safe_name(name) or not _HASH.fullmatch(entry["sha256"]):
                raise ValueError("unsafe entry")
            files[name] = FileEntry(int(entry["size"]), entry["sha256"])
        manifest = cls(str(version), values["updater_version"], files)
        prefix = f"{manifest.contents}/"
        if (
            len({name.lower() for name in files}) != len(files)
            or not {PROGRAM, UPDATER} <= files.keys()
            or any("/" in name and not name.startswith(prefix) for name in files)
            or f"{prefix}{MANIFEST}" in files
        ):
            raise ValueError("unknown layout")
        return manifest


def contents_name(version: str) -> str:
    return f"{_CONTENTS}{version}"


def is_safe_name(name: object) -> bool:
    """Whether a relative path stays below its folder on Windows, and means only one file."""
    if not isinstance(name, str) or not name or len(name) > 240 or _FORBIDDEN.search(name):
        return False
    return all(
        part not in ("", ".", "..")
        and not part.endswith((".", " "))
        and not _RESERVED.fullmatch(part)
        for part in name.split("/")
    )


def read_manifest(directory: Path, version: str) -> ReleaseManifest:
    """The list of a version that is installed or unpacked in ``directory``."""
    file = directory / contents_name(version) / MANIFEST
    try:
        manifest = ReleaseManifest.parse(file.read_bytes())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise UpdateError(INCOMPLETE) from exc
    if manifest.version != version:
        raise UpdateError(INCOMPLETE)
    return manifest


def installed_version(directory: Path) -> str:
    """The version that ``Hermit.exe`` in this folder belongs to.

    Several versions can be there during an update. Raises ``UpdateError`` if this is not the
    folder of a Hermit that can be updated.
    """
    try:
        digest = digest_of(directory / PROGRAM)
    except OSError as exc:
        raise UpdateError(INCOMPLETE) from exc
    for version in present_versions(directory):
        try:
            manifest = read_manifest(directory, version)
        except UpdateError:
            continue
        if manifest.files[PROGRAM].sha256 == digest:
            return version
    raise UpdateError(INCOMPLETE)


def present_versions(directory: Path) -> list[str]:
    """All versions that have a folder here, whether they are complete or not."""
    try:
        folders = [entry.name for entry in os.scandir(directory) if _is_plain_folder(entry)]
    except OSError as exc:
        raise UpdateError(INCOMPLETE) from exc
    names = [name.removeprefix(_CONTENTS) for name in folders if name.startswith(_CONTENTS)]
    return [name for name in names if str(parse_version(name)) == name]


def unpack(
    archive: Path, target: Path, version: str, on_progress: Callable[[int, int], None]
) -> ReleaseManifest:
    """Unpack a release into an empty folder and compare every file with the list.

    The archive was already authenticated as a whole. These checks protect against mistakes in
    the release itself, damaged disks, and unusual paths.
    """
    try:
        with zipfile.ZipFile(archive) as zipped:
            entries = _checked_entries(zipped)
            manifest = _read_manifest(zipped, entries, version)
            done, total = 0, manifest.size
            for name, info in entries.items():
                expected = manifest.files.get(name)
                done += _extract(zipped, info, target / name, expected)
                on_progress(done, total)
    except (UpdateError, UntrustedUpdateError):
        raise
    except OSError as exc:
        log.error("Unpacking failed: %s", exc.strerror or type(exc).__name__)
        raise UpdateError(NOT_UNPACKED) from exc
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, ValueError, EOFError) as exc:
        log.error("The archive cannot be read: %s", type(exc).__name__)
        raise UntrustedUpdateError(DAMAGED) from exc
    return manifest


def _checked_entries(zipped: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """All files by their path below the only folder. Raises if anything is unusual."""
    entries: dict[str, zipfile.ZipInfo] = {}
    known: set[str] = set()
    size = 0
    for info in zipped.infolist():
        # Python has already replaced the separator of Windows. The original must not have it.
        name = info.orig_filename.rstrip("/") if info.is_dir() else info.orig_filename
        first, _, rest = name.partition("/")
        mode = info.external_attr >> 16
        is_link = stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
        if first != FOLDER or is_link or (rest and not is_safe_name(rest)):
            raise UntrustedUpdateError(STRANGE)
        if info.is_dir():
            continue
        size += info.file_size
        if not rest or rest.lower() in known or len(known) >= _MAX_FILES or size > _MAX_BYTES:
            raise UntrustedUpdateError(STRANGE)
        known.add(rest.lower())
        entries[rest] = info
    return entries


def _read_manifest(
    zipped: zipfile.ZipFile, entries: dict[str, zipfile.ZipInfo], version: str
) -> ReleaseManifest:
    path = f"{contents_name(version)}/{MANIFEST}"
    info = entries.get(path)
    if info is None or info.file_size > _MAX_MANIFEST:
        raise UntrustedUpdateError(STRANGE)
    try:
        manifest = ReleaseManifest.parse(zipped.read(info))
    except (ValueError, KeyError, TypeError) as exc:
        raise UntrustedUpdateError(STRANGE) from exc
    if manifest.version != version or entries.keys() - {path} != manifest.files.keys():
        raise UntrustedUpdateError(STRANGE)
    return manifest


def _extract(
    zipped: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path, expected: FileEntry | None
) -> int:
    """Write one file. ``expected`` is only ``None`` for the list itself."""
    if expected is not None and info.file_size != expected.size:
        raise UntrustedUpdateError(DAMAGED)
    long_path(target.parent).mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    with zipped.open(info) as source, open(long_path(target), "xb") as file:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > info.file_size:
                raise UntrustedUpdateError(DAMAGED)
            digest.update(chunk)
            file.write(chunk)
        file.flush()
        os.fsync(file.fileno())
    if expected is not None and (size, digest.hexdigest()) != (expected.size, expected.sha256):
        raise UntrustedUpdateError(DAMAGED)
    return size


def differences(directory: Path, manifest: ReleaseManifest, only: str | None = None) -> list[str]:
    """The files of a version that are missing or changed. ``only`` limits it to a prefix."""
    found = []
    for name, entry in manifest.files.items():
        if only is not None and not name.startswith(only):
            continue
        file = long_path(directory / name)
        try:
            if file.stat().st_size != entry.size or digest_of(file) != entry.sha256:
                found.append(name)
        except OSError:
            found.append(name)
    return found


def remove_listed(directory: Path, manifest: ReleaseManifest) -> bool:
    """Remove the folder of one version, but only what belongs to this version.

    Files that somebody else has put there or has changed remain, and their folders as well.
    Returns whether everything is gone.
    """
    contents = directory / manifest.contents
    changed = set(differences(directory, manifest, f"{manifest.contents}/"))
    folders = {contents}
    for name in manifest.files:
        if name.startswith(f"{manifest.contents}/") and name not in changed:
            _unlink(directory / name)
            path = PurePosixPath(name)
            folders |= {directory / parent for parent in path.parents if str(parent) != "."}
    rest = [entry for entry in _walk(contents) if entry != contents / MANIFEST]
    if not rest:
        _unlink(contents / MANIFEST)
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        try:
            long_path(folder).rmdir()  # Only works for an empty folder.
        except OSError:
            log.debug("A folder is not empty and was kept")
    return not contents.exists()


def _walk(directory: Path) -> list[Path]:
    root = long_path(directory)
    return [
        directory / Path(path).relative_to(root) / name
        for path, _, names in os.walk(root)
        for name in names
    ]


def _unlink(file: Path) -> None:
    try:
        long_path(file).unlink(missing_ok=True)
    except OSError as exc:
        log.info("A file of an old version could not be removed: %s", exc.strerror)


def _is_plain_folder(entry: os.DirEntry) -> bool:
    return entry.is_dir(follow_symlinks=False) and not entry.is_junction()


def digest_of(file: Path) -> str:
    with open(file, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def long_path(path: Path) -> Path:
    """Windows only accepts more than 260 characters with this prefix."""
    text = os.path.abspath(path)
    if sys.platform != "win32" or text.startswith("\\\\"):
        return Path(text)
    return Path(f"\\\\?\\{text}")
