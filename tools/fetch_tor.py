"""Get the Tor program that Hermit distributes, and verify it.

    python tools/fetch_tor.py

The version, the checksums and the fingerprint of the signing key are pinned in
``src/hermit/resources/tor_bundle.json``. The archive only comes from the servers of the Tor
Project. It has to pass three checks before anything is unpacked: its SHA-256, the OpenPGP
signature of the Tor Browser developers, and afterwards the SHA-256 of every single file.

The result is ``vendor/tor-<version>``. Nothing is deleted or replaced, and nothing is downloaded
if the verified files are already there. See docs/BUILDING.md for how to update Tor.
"""

import argparse
import base64
import hashlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from hermit.network.tor.bundle import TorBundle, load_manifest

ROOT = Path(__file__).resolve().parents[1]
KEY_FILE = ROOT / "tools" / "tor" / "tor-browser-signing-key.asc"
ALLOWED_HOSTS = ("https://dist.torproject.org/", "https://archive.torproject.org/")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download(sources: list[str], name: str, target: Path) -> None:
    """Save a file from the first server that answers."""
    if target.exists():
        return
    problems = []
    for source in sources:
        if not source.startswith(ALLOWED_HOSTS):
            raise SystemExit(f"FAILED: {source} is no server of the Tor Project")
        try:
            print(f"Downloading {source}{name}")
            with urllib.request.urlopen(source + name, timeout=60) as response:
                data = response.read()
        except OSError as exc:
            problems.append(f"{source}: {exc}")
            continue
        target.write_bytes(data)
        return
    raise SystemExit("FAILED: no server could be reached\n" + "\n".join(problems))


def find_gpgv() -> str:
    """GnuPG is part of Git for Windows."""
    found = shutil.which("gpgv")
    if found:
        return found
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        candidate = parent / "usr" / "bin" / "gpgv.exe"
        if candidate.exists():
            return str(candidate)
    raise SystemExit("FAILED: gpgv was not found. Install Git for Windows or GnuPG.")


def binary_key(armored: str) -> bytes:
    """Decode an ASCII-armored public key, because gpgv only reads binary key files."""
    body = armored.split("\n\n", 1)[1].split("\n=", 1)[0]
    return base64.b64decode(body)


def verify_signature(directory: Path, archive: str, fingerprint: str) -> str:
    """Check the signature and return the fingerprint of the key that has made it."""
    (directory / "signing-key.gpg").write_bytes(binary_key(KEY_FILE.read_text("ascii")))
    result = subprocess.run(
        [find_gpgv(), "--status-fd", "1", "--keyring", "./signing-key.gpg",
         f"{archive}.asc", archive],
        cwd=directory, capture_output=True, encoding="utf-8", check=False,
    )  # fmt: skip
    valid = [line.split() for line in result.stdout.splitlines() if " VALIDSIG " in line]
    if result.returncode != 0 or len(valid) != 1 or valid[0][-1] != fingerprint:
        raise SystemExit(f"FAILED: the signature is not valid\n{result.stdout}\n{result.stderr}")
    return valid[0][2]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor")
    vendor = parser.parse_args().vendor
    manifest = load_manifest()
    bundle = TorBundle(vendor / f"tor-{manifest['version']}", manifest)
    if bundle.is_present:
        bundle.verify()
        print(f"Tor {manifest['tor']} is already there and verified: {bundle.directory}")
        return

    downloads = vendor / "downloads" / manifest["version"]
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / manifest["archive"]
    for name in (manifest["archive"], f"{manifest['archive']}.asc"):
        download(manifest["sources"], name, downloads / name)
    if digest(archive.read_bytes()) != manifest["sha256"]:
        raise SystemExit(f"FAILED: {archive} has another SHA-256 than the pinned one")
    print("SHA-256 of the archive: as pinned")
    subkey = verify_signature(downloads, archive.name, manifest["signing_key"])
    print(f"Signature: valid, primary key {manifest['signing_key']}, subkey {subkey}")

    with tarfile.open(archive) as package:
        for name, entry in manifest["files"].items():
            source = package.extractfile(entry["from"])
            assert source is not None
            data = source.read()
            if digest(data) != entry["sha256"]:
                raise SystemExit(f"FAILED: {entry['from']} has another SHA-256 than the pinned one")
            target = bundle.directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    bundle.verify()
    print(f"Tor {manifest['tor']} is ready: {bundle.directory}")


if __name__ == "__main__":
    sys.exit(main())
