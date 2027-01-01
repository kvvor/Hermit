"""Check a build of Hermit, and pack it as a release.

    python tools/release.py list dist/Hermit      write app-<version>/release.json, the file list
    python tools/release.py check dist/Hermit     look for anything that must not be published
    python tools/release.py pack dist/Hermit      create releases/v<version>
    python tools/release.py unpack releases/v<version> DIRECTORY    like the updater does it
    python tools/release.py tag v<version>        whether this tag fits to the source code

The folder of a release contains the archive, ``SHA256SUMS``, the notes from ``CHANGELOG.md`` and
a report of all checks. ``tools/sign_release.py`` adds the signatures. Nothing is deleted or
replaced: an existing folder with the same name gets the time in its name first.

Every file has to be allowed by ``tools/release_manifest.json``. Independently of its name, no
file may contain a database, a private key, or the paths and the name of the developer. Packages of
others can contain paths of the computer where they were made. Such a path is only accepted if the
manifest names it together with the SHA-256 of the file.
"""

import argparse
import fnmatch
import getpass
import hashlib
import json
import re
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from tuf.api.metadata import Metadata, Root

from hermit import __version__, resources
from hermit.core.errors import HermitError
from hermit.core.release_version import channel_of, parse_version
from hermit.network.tor.bundle import load_manifest
from hermit.updater import UPDATER_VERSION
from hermit.updates import package
from hermit.updates.metadata import artifact_name
from hermit.updates.package import FOLDER, MANIFEST, FileEntry, ReleaseManifest, contents_name

ROOT = Path(__file__).resolve().parents[1]
RULES = Path(__file__).with_name("release_manifest.json")
CHANGELOG = ROOT / "CHANGELOG.md"
CHECKSUMS = "SHA256SUMS"
NOTES = "RELEASE_NOTES.md"
REPORT = "RELEASE_REPORT.txt"
#: The keys that every copy of Hermit trusts from its first start. See docs/SIGNING.md.
TRUSTED_ROOT = resources.UPDATE / "root.json"

#: Every other source of updates belongs to a test, and must not be published.
OFFICIAL_SOURCE = {
    "repository": "kvvor/Hermit",
    "api": "https://api.github.com",
    "web": "https://github.com",
    "hosts": [
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    ],
}
#: A key list that ends soon would make a new version useless after a short time.
ROOT_RESERVE = timedelta(days=90)

_SQLITE = b"SQLite format 3\x00"
_KEY_BLOCK = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----\s+[A-Za-z0-9+/=\s]{40,}-----END"
)
_ONION_KEY = b"== ed25519v1-secret: type0 =="
#: The name of an account that says nothing about a person, and is part of many texts.
_COMMON_NAMES = {"user", "users", "admin", "administrator", "runneradmin"}
#: The folder of the account on every Windows computer of GitHub. Many packages are made there too,
#: and name it in their files. Every computer looks for it, so that a build that passes on the
#: computer of the developer is not refused on GitHub.
GITHUB_HOME = "C:\\Users\\runneradmin"


class ReleaseError(Exception):
    """The build must not be published."""


# --- Version --------------------------------------------------------------------------------------


def file_version(version: str) -> tuple[int, int, int, int]:
    """Four numbers for Windows. A later version always has the greater ones."""
    parsed = parse_version(version)
    if parsed is None:
        raise ReleaseError(f"{version} is not a version of Hermit.")
    if not parsed.prerelease:
        return parsed.major, parsed.minor, parsed.patch, 40_000
    kind, _, number = parsed.prerelease.partition(".")
    first = {"alpha": 0, "beta": 10_000, "rc": 20_000}.get(kind)
    if first is None or not number.isdecimal() or int(number) >= 10_000:
        raise ReleaseError(f"{version} has no number for Windows. Use for example 1.2.3-beta.4.")
    return parsed.major, parsed.minor, parsed.patch, first + int(number)


def check_tag(tag: str) -> None:
    """A tag has to name the version in the source code, and the change log has to know it."""
    if tag != f"v{__version__}":
        raise ReleaseError(f"The tag is {tag}, but the source code is version {__version__}.")
    file_version(__version__)
    notes_of(__version__, CHANGELOG.read_text("utf-8"))


def notes_of(version: str, changelog: str) -> str:
    """The part of the change log about one version, without its headline."""
    parts = re.split(r"(?m)^## ", changelog)
    for part in parts[1:]:
        headline, _, text = part.partition("\n")
        if headline.split(" ")[0] == version:
            return text.strip() + "\n"
    raise ReleaseError(f"CHANGELOG.md does not say what is new in {version}.")


# --- Checks ---------------------------------------------------------------------------------------


def matches(path: str, pattern: str) -> bool:
    """``*`` stays inside of one folder, ``**`` crosses folders."""
    expression = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(expression, path) is not None


def problems_of(files: dict[str, bytes], rules: dict, private: list[bytes]) -> list[str]:
    """Everything that speaks against publishing these files."""
    contents = contents_name(__version__)
    required = {name.replace("{app}", contents) for name in rules["required"]}
    allowed = [pattern.replace("{app}", contents) for pattern in rules["allowed"]]
    problems = [f"missing: {name}" for name in sorted(required) if name not in files]
    pinned = {
        f"{contents}/tor/{name}": entry["sha256"]
        for name, entry in load_manifest()["files"].items()
    }
    foreign = {entry["file"].replace("{app}", contents): entry for entry in rules["foreign_paths"]}
    for path, data in sorted(files.items()):
        parts = PurePosixPath(path)
        if not package.is_safe_name(path):
            problems.append(f"unsafe path: {path}")
        name = parts.name.lower()
        if path not in required:
            if any(fnmatch.fnmatchcase(name, pattern) for pattern in rules["forbidden_names"]):
                problems.append(f"private or temporary file: {path}")
            elif not any(matches(path, pattern) for pattern in allowed):
                problems.append(f"unexpected: {path}")
        if path in pinned and hashlib.sha256(data).hexdigest() != pinned[path]:
            problems.append(f"differs from the pinned file of the Tor Project: {path}")
        found = _private_contents(data, private, foreign.get(path))
        problems += [f"{what}: {path}" for what in found]
    return problems + _wrong_list(files) + _wrong_update_source(files)


def _private_contents(data: bytes, private: list[bytes], foreign: dict | None) -> list[str]:
    """``foreign`` is a path that somebody has already seen in exactly this file of a package."""
    found = []
    if data.startswith(_SQLITE):
        found.append("contains a database")
    if _KEY_BLOCK.search(data) or data.startswith(_ONION_KEY):
        found.append("contains a private key")
    searched = data.lower()
    if foreign is not None and hashlib.sha256(data).hexdigest() == foreign["sha256"]:
        for known in spellings(foreign["path"]):
            searched = searched.replace(known, b"\x00")
    named = next((text for text in private if text in searched), None)
    if named is not None:
        readable = named.replace(b"\x00", b"").decode("utf-8", "replace")
        found.append(f"contains a path or the name of the developer ({readable})")
    return found


def _wrong_list(files: dict[str, bytes]) -> list[str]:
    """The updater refuses a version whose own file list is not exact."""
    path = f"{contents_name(__version__)}/{MANIFEST}"
    try:
        listed = ReleaseManifest.parse(files[path])
    except (KeyError, ValueError, TypeError):
        return [f"no valid list of files: {path}"]
    if listed != file_list(files):
        return [f"the list of files does not describe this build: {path}"]
    return []


def _wrong_update_source(files: dict[str, bytes]) -> list[str]:
    folder = f"{contents_name(__version__)}/hermit/resources/update"
    problems = []
    try:
        is_official = json.loads(files[f"{folder}/source.json"]) == OFFICIAL_SOURCE
    except (KeyError, ValueError):
        is_official = False
    if not is_official:
        problems.append(f"updates would not come from the repository of Hermit: {folder}")
    root = trusted_root(files)
    if isinstance(root, str):
        problems.append(root)
    elif root is not None and files[f"{folder}/root.json"] != TRUSTED_ROOT.read_bytes():
        problems.append(f"the trusted key list is not the one of the source code: {folder}")
    others = [name for name in files if name.startswith(f"{folder}/")]
    known = {f"{folder}/source.json", f"{folder}/root.json"}
    return problems + [f"unexpected: {name}" for name in others if name not in known]


def trusted_root(files: dict[str, bytes]) -> Root | str | None:
    """The first trusted keys, or what is wrong with them. ``None`` if the file is missing."""
    data = files.get(f"{contents_name(__version__)}/hermit/resources/update/root.json")
    if data is None:
        return None
    try:
        metadata = Metadata[Root].from_bytes(data)
        metadata.signed.verify_delegate(Root.type, metadata.signed_bytes, metadata.signatures)
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, it is not a key list
        return f"the trusted key list is not valid: {type(exc).__name__}"
    if metadata.signed.expires < datetime.now(UTC) + ROOT_RESERVE:
        return "the trusted key list ends in less than 90 days. Renew it first"
    return metadata.signed


def private_texts() -> list[bytes]:
    """Texts of this computer, and of the ones of GitHub, that must not be in a release."""
    texts = [str(Path.home()), str(ROOT / "src"), GITHUB_HOME]
    name = getpass.getuser()
    if name.lower() not in _COMMON_NAMES and len(name) > 3:
        texts.append(name)
    return [spelling for text in texts for spelling in spellings(text)]


def spellings(text: str) -> list[bytes]:
    """How a path or a name can appear in a file: normal, in a URL or quoted as in JSON.

    Both encodings of Windows. Small letters are made from the bytes, as in the files. Other
    letters than A to Z would not be found otherwise.
    """
    forms = {text, text.replace("\\", "/"), text.replace("\\", "\\\\")}
    return [form.encode(code).lower() for form in sorted(forms) for code in ("utf-8", "utf-16-le")]


# --- Files ----------------------------------------------------------------------------------------


def file_list(files: dict[str, bytes]) -> ReleaseManifest:
    listed = f"{contents_name(__version__)}/{MANIFEST}"
    entries = {
        name: FileEntry(len(data), hashlib.sha256(data).hexdigest())
        for name, data in files.items()
        if name != listed
    }
    return ReleaseManifest(__version__, UPDATER_VERSION, entries)


def write_list(directory: Path) -> None:
    listed = file_list(read_build(directory))
    target = directory / listed.contents / MANIFEST
    target.write_text(listed.to_json(), "utf-8", newline="\n")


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
    rules = json.loads(RULES.read_text("utf-8"))
    problems = problems_of(files, rules, private_texts() if private is None else private)
    if problems:
        raise ReleaseError("The build must not be published:\n  " + "\n  ".join(problems))


def pack(build: Path, releases: Path, private: list[bytes] | None = None) -> Path:
    """Create the release, and check it again as somebody who has downloaded it would see it."""
    files = read_build(build)
    check(files, private)
    notes = notes_of(__version__, CHANGELOG.read_text("utf-8"))
    folder = releases / f"v{__version__}"
    keep(folder)
    folder.mkdir(parents=True)
    archive = folder / artifact_name(__version__)
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
        for name in sorted(files):
            entry = zipfile.ZipInfo.from_file(build / name, f"{FOLDER}/{name}")
            entry.compress_type = zipfile.ZIP_DEFLATED
            zipped.writestr(entry, files[name])
    packed = read_archive(archive)
    if packed != files:
        raise ReleaseError("The archive differs from the build.")
    check(packed, private)
    digest = package.digest_of(archive)
    (folder / CHECKSUMS).write_text(f"{digest} *{archive.name}\n", "ascii", newline="\n")
    (folder / NOTES).write_text(notes, "utf-8", newline="\n")
    (folder / REPORT).write_text(report(archive, files, digest), "utf-8")
    return folder


def keep(folder: Path) -> None:
    """Give an older release another name instead of replacing it."""
    if folder.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(folder.stat().st_mtime))
        old = folder.with_name(f"{folder.name}-{stamp}")
        folder.rename(old)
        print(f"The previous release is now {old}")


def unpack(folder: Path, target: Path) -> Path:
    """Unpack the archive of a release with the same code as the updater, into a new folder."""
    if target.exists():
        raise ReleaseError(f"{target} already exists.")
    target.mkdir(parents=True)
    archive = folder / artifact_name(__version__)
    package.unpack(archive, target / FOLDER, __version__, lambda _done, _total: None)
    return target / FOLDER


# --- Report ---------------------------------------------------------------------------------------


def report(archive: Path, files: dict[str, bytes], digest: str) -> str:
    """For people. It only names what this program has checked itself."""
    root = trusted_root(files)
    assert isinstance(root, Root)  # Without valid keys, the check has stopped the release.
    keys = ", ".join(key[:16] for key in root.roles[Root.type].keyids)
    size = sum(map(len, files.values()))
    lines = [
        f"Release verification report for Hermit {__version__}",
        "",
        f"Created                {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"Source                 {_revision()}",
        f"Channel                {str(channel_of(parse_version(__version__))).capitalize()}",
        f"Archive                {archive.name}",
        f"Size                   {archive.stat().st_size:,} bytes, {size:,} unpacked",
        f"Files                  {len(files)}",
        f"SHA-256                {digest}",
        f"Tor                    {load_manifest()['tor']}",
        f"Updater                {UPDATER_VERSION}",
        "Automatic updates      can verify updates",
        f"  root keys            {keys}",
        f"  key list             version {root.version}, valid until {root.expires:%Y-%m-%d}",
        "",
        "Checked in the archive",
        "  [ok] Every file is allowed by tools/release_manifest.json, and none is missing",
        "  [ok] No profile, identity, database, log, password or runtime file of Tor",
        "  [ok] No private key and no database in any file, whatever its name is",
        "  [ok] No path and no name of the account that has made the build. Paths of others that",
        "       were already in a package are named in tools/release_manifest.json",
        "  [ok] The files of Tor are the pinned ones of the Tor Project",
        "  [ok] The list of files is exact, and the updater accepts the structure",
        "  [ok] Updates come from the repository of Hermit and from nowhere else",
        "  [ok] The trusted keys are the ones in the source code",
        "",
        "Not part of this report",
        "  The tests, and the start of the unpacked program. tools/build_windows.ps1 does both",
        "  checks of the program after it has created this file, and stops if one of them fails.",
        "  The programs have no signature of Windows (Authenticode).",
        "  tools/sign_release.py adds SHA256SUMS.sig and the signed list of versions.",
        "",
    ]
    return "\n".join(lines)


def _revision() -> str:
    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(ROOT), *arguments], capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        changed = " with uncommitted changes" if git("status", "--porcelain") else ""
        return f"commit {git('rev-parse', 'HEAD')}{changed}"
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["list", "check", "pack", "unpack", "tag"])
    parser.add_argument("folder", type=Path, help="a folder, or the name for “tag”")
    parser.add_argument("target", type=Path, nargs="?")
    parser.add_argument("--releases", type=Path, default=ROOT / "releases")
    arguments = parser.parse_args()
    try:
        if arguments.action == "tag":
            check_tag(str(arguments.folder))
            print(f"OK: {arguments.folder}")
        elif arguments.action == "list":
            write_list(arguments.folder)
        elif arguments.action == "check":
            files = read_build(arguments.folder)
            check(files)
            print(f"OK: {len(files)} files, all of them expected")
        elif arguments.action == "unpack":
            if arguments.target is None:
                parser.error("the target is missing")
            print(unpack(arguments.folder, arguments.target))
        else:
            folder = pack(arguments.folder, arguments.releases)
            print((folder / REPORT).read_text("utf-8"))
            print(folder)
    except (ReleaseError, HermitError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
