"""Check a build of Hermit, and pack it as a release archive.

    python tools/release.py check dist/Hermit
    python tools/release.py pack dist/Hermit

``pack`` creates ``releases/Hermit-v<version>-Windows-x64.zip`` and a file with its SHA-256.
Nothing is deleted or replaced: an archive with the same name gets the time in its name first.

Every file has to be allowed by ``tools/release_manifest.json``. Independently of its name, no
file may contain a database, a private key, or the paths and the name of the developer.
"""

import argparse
import fnmatch
import getpass
import hashlib
import json
import re
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath

from hermit import DISPLAY_VERSION
from hermit.network.tor.bundle import load_manifest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("release_manifest.json")
FOLDER = "Hermit"

_SQLITE = b"SQLite format 3\x00"
_KEY_BLOCK = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----\s+[A-Za-z0-9+/=\s]{40,}-----END"
)
_ONION_KEY = b"== ed25519v1-secret: type0 =="
#: The name of an account that says nothing about a person, and is part of many texts.
_COMMON_NAMES = {"user", "users", "admin", "administrator", "runneradmin"}


class ReleaseError(Exception):
    """The build must not be published."""


def matches(path: str, pattern: str) -> bool:
    """``*`` stays inside of one folder, ``**`` crosses folders."""
    expression = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(expression, path) is not None


def problems_of(files: dict[str, bytes], manifest: dict, private: list[bytes]) -> list[str]:
    """Everything that speaks against publishing these files."""
    problems = [f"missing: {name}" for name in manifest["required"] if name not in files]
    pinned = {f"tor/{name}": entry["sha256"] for name, entry in load_manifest()["files"].items()}
    for path, data in sorted(files.items()):
        parts = PurePosixPath(path)
        if parts.is_absolute() or ".." in parts.parts or "\\" in path or ":" in path:
            problems.append(f"unsafe path: {path}")
        name = parts.name.lower()
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in manifest["forbidden_names"]):
            problems.append(f"private or temporary file: {path}")
        elif not any(matches(path, pattern) for pattern in manifest["allowed"]):
            problems.append(f"unexpected: {path}")
        if path in pinned and hashlib.sha256(data).hexdigest() != pinned[path]:
            problems.append(f"differs from the pinned file of the Tor Project: {path}")
        problems += [f"{what}: {path}" for what in _private_contents(data, private)]
    return problems


def _private_contents(data: bytes, private: list[bytes]) -> list[str]:
    found = []
    if data.startswith(_SQLITE):
        found.append("contains a database")
    if _KEY_BLOCK.search(data) or data.startswith(_ONION_KEY):
        found.append("contains a private key")
    lowered = data.lower()
    if any(text in lowered for text in private):
        found.append("contains a path or the name of the developer")
    return found


def private_texts() -> list[bytes]:
    """Texts of this computer that must not be in a release, in both encodings of Windows."""
    texts = {str(Path.home()), Path.home().as_posix(), str(ROOT / "src"), (ROOT / "src").as_posix()}
    name = getpass.getuser()
    if name.lower() not in _COMMON_NAMES and len(name) > 3:
        texts.add(name)
    lowered = [text.lower() for text in texts]
    return [text.encode(encoding) for text in lowered for encoding in ("utf-8", "utf-16-le")]


def read_build(directory: Path) -> dict[str, bytes]:
    if not directory.is_dir():
        raise ReleaseError(f"There is no build in {directory}")
    return {
        file.relative_to(directory).as_posix(): file.read_bytes()
        for file in directory.rglob("*")
        if file.is_file()
    }


def read_archive(archive: Path) -> dict[str, bytes]:
    """The files below the only folder of an archive."""
    with zipfile.ZipFile(archive) as zipped:
        damaged = zipped.testzip()
        if damaged:
            raise ReleaseError(f"The archive is damaged: {damaged}")
        names = [entry.filename for entry in zipped.infolist() if not entry.is_dir()]
        if len(names) != len(set(names)):
            raise ReleaseError("The archive contains a file twice.")
        outside = [name for name in names if not name.startswith(f"{FOLDER}/")]
        if outside:
            raise ReleaseError(f"Files outside of the folder {FOLDER}: {outside}")
        return {name.removeprefix(f"{FOLDER}/"): zipped.read(name) for name in names}


def check(files: dict[str, bytes], private: list[bytes] | None = None) -> None:
    manifest = json.loads(MANIFEST.read_text("utf-8"))
    problems = problems_of(files, manifest, private_texts() if private is None else private)
    if problems:
        raise ReleaseError("The build must not be published:\n  " + "\n  ".join(problems))


def pack(build: Path, releases: Path, private: list[bytes] | None = None) -> Path:
    """Create the archive, and check it again as somebody who has downloaded it would see it."""
    files = read_build(build)
    check(files, private)
    releases.mkdir(parents=True, exist_ok=True)
    archive = releases / f"Hermit-v{DISPLAY_VERSION}-Windows-x64.zip"
    checksum = archive.with_name(archive.name + ".sha256")
    keep(archive, checksum)
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
        for name in sorted(files):
            entry = zipfile.ZipInfo.from_file(build / name, f"{FOLDER}/{name}")
            entry.compress_type = zipfile.ZIP_DEFLATED
            zipped.writestr(entry, files[name])
    packed = read_archive(archive)
    if packed != files:
        raise ReleaseError("The archive differs from the build.")
    check(packed, private)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum.write_text(f"{digest} *{archive.name}\n", "ascii", newline="\n")
    return archive


def keep(archive: Path, checksum: Path) -> None:
    """Give an older archive another name instead of replacing it."""
    if archive.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(archive.stat().st_mtime))
        old = archive.with_name(f"{archive.stem}-{stamp}.zip")
        archive.rename(old)
        if checksum.exists():
            checksum.rename(old.with_name(old.name + ".sha256"))
        print(f"The previous archive is now {old}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["check", "pack"])
    parser.add_argument("build", type=Path)
    parser.add_argument("--releases", type=Path, default=ROOT / "releases")
    arguments = parser.parse_args()
    try:
        if arguments.action == "check":
            files = read_build(arguments.build)
            check(files)
            print(f"OK: {len(files)} files, all of them expected")
            return 0
        archive = pack(arguments.build, arguments.releases)
    except ReleaseError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(archive)
    print(f"{archive.stat().st_size / 1e6:.1f} MB")
    print(f"SHA-256 {archive.with_name(archive.name + '.sha256').read_text('ascii').split()[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
