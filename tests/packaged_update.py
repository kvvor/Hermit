"""Builds and offers versions of Hermit that only exist for ``tools/packaged_update_test.ps1``.

    python tests/packaged_update.py build DIRECTORY
    python tests/packaged_update.py serve DIRECTORY

``build`` makes real programs with PyInstaller, from copies of the source code. They differ from a
release in three ways: their number, the key that they trust, and the server that they ask. The
release tool refuses to publish them. ``serve`` is that server. It reads commands from its input.

    first     the present version. It has to update itself
    second    the next one
    broken    converts the database, and then does not open its window
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from hermit import __version__
from hermit.updates.package import FOLDER, contents_name
from hermit.updates.source import METADATA_TAG
from update_repository import UpdateRepository, load_key, new_key, save_key, signer_for
from update_tools import REPOSITORY, GitHub, artifact_name, make_certificate

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = {"first": __version__, "second": "0.99.0-alpha.1", "broken": "0.99.0-alpha.2"}
#: Protects keys that are worth nothing outside of one temporary folder.
PASSPHRASE = b"only for this test"
SECOND_NOTES = """The **second** version of this test.

- It asks before it installs anything
- <b>No HTML</b> and no pictures: ![x](https://example.org/x.png)
"""


# --- Builds ---------------------------------------------------------------------------------------


def build(directory: Path) -> None:
    directory.mkdir(parents=True)
    signers = {}
    for name in ("root", "release", "timestamp"):
        key = new_key()
        save_key(key, directory / f"{name}.pem", PASSPHRASE)
        signers[name] = signer_for(key)
    root = UpdateRepository(directory / "metadata").create(
        [signers["root"]], signers["release"], signers["timestamp"]
    )
    make_certificate(directory / "server")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (directory / "port.txt").write_text(str(port))
    with ThreadPoolExecutor(len(VERSIONS)) as pool:
        list(pool.map(lambda kind: _build(directory, kind, root, port), VERSIONS))


def _build(directory: Path, kind: str, root: bytes, port: int) -> None:
    version, copy = VERSIONS[kind], directory / kind
    ignored = shutil.ignore_patterns("__pycache__", "*.egg-info")
    for name in ("src", "tools"):
        shutil.copytree(ROOT / name, copy / name, ignore=ignored)
    package = copy / "src" / "hermit"
    _replace(package / "__init__.py", f'"{__version__}"', f'"{version}"')
    update, address = package / "resources" / "update", f"https://localhost:{port}"
    source = {
        "repository": REPOSITORY,
        "api": address,
        "web": address,
        "hosts": ["localhost"],
        "authority": "authority.crt",
    }
    (update / "source.json").write_text(json.dumps(source))
    (update / "root.json").write_bytes(root)
    shutil.copy(directory / "server" / "authority.crt", update)
    if kind == "broken":
        _break(package)

    environment = os.environ | {"PYTHONPATH": str(copy / "src")}

    def run(*arguments: object) -> None:
        subprocess.run([sys.executable, *map(str, arguments)], env=environment, check=True)

    result = copy / "dist" / FOLDER
    run(
        "-m", "PyInstaller", "--log-level", "WARN", "--distpath", copy / "dist",
        "--workpath", copy / "build", copy / "tools" / "hermit.spec",
    )  # fmt: skip
    bundle = json.loads((package / "resources" / "tor_bundle.json").read_text("utf-8"))["version"]
    shutil.copytree(ROOT / "vendor" / f"tor-{bundle}", result / contents_name(version) / "tor")
    (result / "README.txt").write_text(f"Test version {version}", "utf-8")
    if kind == "second":
        (result / "NEW_DOCUMENT.txt").write_text("Only in the second version", "utf-8")
    run(copy / "tools" / "release.py", "list", result)
    with zipfile.ZipFile(
        directory / artifact_name(version), "w", zipfile.ZIP_DEFLATED, compresslevel=1
    ) as zipped:
        for file in result.rglob("*"):
            if file.is_file():
                zipped.write(file, f"{FOLDER}/{file.relative_to(result).as_posix()}")
    print(f"built {kind}: {version}", flush=True)


def _break(package: Path) -> None:
    """The worst case: the failure comes after the database was converted."""
    _replace(
        package / "storage" / "migrations.py",
        "\ndef migrate(",
        '\nMIGRATIONS += (("CREATE TABLE only_in_broken_version (x INTEGER)",),)\n\n\ndef migrate(',
    )
    _replace(
        package / "ui" / "startup.py",
        "        from hermit.ui.main_window import MainWindow\n\n        assert",
        '        raise RuntimeError("test")\n        assert',
    )


def _replace(file: Path, old: str, new: str) -> None:
    text = file.read_text("utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{file.name} has changed, adapt this test: {old!r}")
    file.write_text(text.replace(old, new), "utf-8")


# --- Server ---------------------------------------------------------------------------------------


def serve(directory: Path) -> None:
    """Every line of the input is a command, and gets one line as the answer."""
    release = load_key((directory / "release.pem").read_bytes(), PASSPHRASE)
    metadata = directory / f"metadata-{os.getpid()}"
    shutil.copytree(directory / "metadata", metadata)
    repository = UpdateRepository(metadata)
    github = GitHub(directory / "server", int((directory / "port.txt").read_text()))
    github.delay = 0.0005

    def publish(kind: str) -> None:
        version = VERSIONS[kind]
        archive = directory / artifact_name(version)
        with zipfile.ZipFile(archive) as zipped:
            size = sum(entry.file_size for entry in zipped.infolist())
        repository.add(archive, version, size, "1.0.0", SECOND_NOTES, release)
        github.files[f"v{version}"] = {archive.name: archive.read_bytes()}
        github.files[METADATA_TAG] = {file.name: file.read_bytes() for file in metadata.iterdir()}

    def change(kind: str) -> None:
        """Somebody replaces the archive on GitHub. Its size stays the same."""
        files = github.files[f"v{VERSIONS[kind]}"]
        ((name, data),) = files.items()
        middle = len(data) // 2
        files[name] = data[:middle] + bytes([data[middle] ^ 1]) + data[middle + 1 :]

    def restore(kind: str) -> None:
        archive = directory / artifact_name(VERSIONS[kind])
        github.files[f"v{VERSIONS[kind]}"] = {archive.name: archive.read_bytes()}

    def cut(size: str) -> None:
        github.cuts.append(int(size))

    commands = {"publish": publish, "change": change, "restore": restore, "cut": cut}
    print("ready", flush=True)
    for line in sys.stdin:
        command, _, argument = line.strip().partition(" ")
        if command == "requests":
            fields = {name.lower() for _, headers in github.requests for name in headers}
            print(json.dumps({"paths": github.paths(), "fields": sorted(fields)}), flush=True)
        elif command == "quit":
            break
        else:
            commands[command](argument)
            print("ok", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["build", "serve"])
    parser.add_argument("directory", type=Path)
    arguments = parser.parse_args()
    (build if arguments.action == "build" else serve)(arguments.directory.resolve())


if __name__ == "__main__":
    main()
