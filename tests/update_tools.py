"""A small GitHub on this computer, test keys, and small releases. Nothing leaves the computer."""

import hashlib
import io
import json
import socket
import ssl
import threading
import zipfile
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from hermit.updates.metadata import artifact_name
from hermit.updates.package import FileEntry, ReleaseManifest
from hermit.updates.source import METADATA_TAG, UpdateSource
from update_repository import UpdateRepository, new_key, signer_for

REPOSITORY = "kvvor/Hermit"


#: Tests replace the function in the module to see what the program does.
_create_connection = socket.create_connection


def connect(host: str, port: int, _is_cancelled) -> socket.socket:
    """Windows would first wait two seconds for "::1", where nobody listens."""
    address = "127.0.0.1" if host == "localhost" else host
    return _create_connection((address, port), timeout=5)


# --- Releases -------------------------------------------------------------------------------------


def release_files(version: str, *, extra: dict[str, bytes] | None = None) -> dict[str, bytes]:
    """The files of a tiny version, with the same structure as the real one."""
    contents = f"app-{version}"
    files = {
        "Hermit.exe": f"program {version}".encode(),
        "HermitUpdater.exe": f"updater {version}".encode(),
        "README.txt": b"Read me",
        "CHANGELOG.md": f"# {version}".encode(),
        f"{contents}/python312.dll": b"library" * 500,
        f"{contents}/hermit/resources/styles/dark.qss": f"/* {version} */".encode(),
        f"{contents}/tor/tor.exe": f"tor {version}".encode(),
    }
    return files | (extra or {})


def manifest_of(version: str, files: dict[str, bytes]) -> ReleaseManifest:
    entries = {
        name: FileEntry(len(data), hashlib.sha256(data).hexdigest()) for name, data in files.items()
    }
    return ReleaseManifest(version, "1.0.0", entries)


def archive_of(files: dict[str, bytes], folder: str = "Hermit") -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name, data in files.items():
            zipped.writestr(f"{folder}/{name}", data)
    return stream.getvalue()


def package_of(version: str, files: dict[str, bytes] | None = None) -> bytes:
    """The archive of a complete release."""
    files = files if files is not None else release_files(version)
    listed = manifest_of(version, files).to_json().encode()
    return archive_of(files | {f"app-{version}/release.json": listed})


def install(directory: Path, version: str, files: dict[str, bytes] | None = None) -> None:
    """Unpack a release like a user, without an update."""
    with zipfile.ZipFile(io.BytesIO(package_of(version, files))) as zipped:
        for name in zipped.namelist():
            target = directory / name.removeprefix("Hermit/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zipped.read(name))


# --- The developer --------------------------------------------------------------------------------


class Developer:
    """Has keys that only exist in this test, and signs versions with the real tools."""

    def __init__(self, directory: Path) -> None:
        self.time = datetime.now(UTC).replace(microsecond=0)
        self.root, self.backup, self.release, self.timestamp = (
            signer_for(new_key()) for _ in range(4)
        )
        self.archives = directory / "archives"
        self.archives.mkdir(parents=True)
        self.repository = UpdateRepository(directory / "metadata", lambda: self.time)
        self.trusted_root = self.repository.create(
            [self.root, self.backup], self.release, self.timestamp
        )

    def publish(self, version: str, data: bytes | None = None, notes: str = "", **options) -> bytes:
        data = data if data is not None else package_of(version)
        archive = self.archives / artifact_name(version)
        archive.write_bytes(data)
        updater = options.get("updater", "1.0.0")
        size = options.get("installed_size", 20_000)
        self.repository.add(archive, version, size, updater, notes, self.release)
        return data

    def metadata(self) -> dict[str, bytes]:
        return {file.name: file.read_bytes() for file in self.repository.directory.iterdir()}


# --- GitHub ---------------------------------------------------------------------------------------


def make_certificate(directory: Path) -> tuple[Path, Path]:
    """A certificate for ``localhost`` that nobody else trusts."""
    directory.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Hermit test server")])
    today = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(today - timedelta(days=1))
        .not_valid_after(today + timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    public, private = directory / "authority.crt", directory / "server-private.txt"
    public.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return public, private


class GitHub:
    """Answers like GitHub: a list of releases, and downloads that lead to another address."""

    def __init__(self, directory: Path, port: int = 0) -> None:
        if (directory / "authority.crt").exists():  # Builds for tests already contain it.
            self.authority, private = directory / "authority.crt", directory / "server-private.txt"
        else:
            self.authority, private = make_certificate(directory)
        #: tag -> name of the file -> content
        self.files: dict[str, dict[str, bytes]] = {METADATA_TAG: {}}
        self.drafts: set[str] = set()
        self.requests: list[tuple[str, dict[str, str]]] = []
        #: Answers instead of the normal ones, by the beginning of the path.
        self.answers: dict[str, tuple[int, dict[str, str], bytes]] = {}
        #: End the connection after so many bytes of an archive, once for each entry.
        self.cuts: list[int] = []
        #: Seconds before each part of an archive.
        self.delay = 0.0
        self.page_size = 50
        self.supports_ranges = True
        github = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                github._answer(self)

            def log_message(self, *_: object) -> None:
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_: object) -> None:
                """Clients end connections on purpose."""

        self._server = Server(("127.0.0.1", port), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.authority, private)
        self._server.socket = context.wrap_socket(self._server.socket, server_side=True)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def address(self) -> str:
        return f"https://localhost:{self.port}"

    def source(self, root: bytes | None) -> UpdateSource:
        hosts = frozenset({"localhost"})
        return UpdateSource(REPOSITORY, self.address, self.address, hosts, root, self.authority)

    def upload(self, developer: Developer, *versions: str) -> None:
        """What the developer does after signing."""
        for version in versions:
            name = artifact_name(version)
            self.files[f"v{version}"] = {name: (developer.archives / name).read_bytes()}
        self.files[METADATA_TAG] = developer.metadata()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]

    # --- Answers ----------------------------------------------------------------------------------

    def _answer(self, handler: BaseHTTPRequestHandler) -> None:
        path, headers = handler.path, dict(handler.headers.items())
        self.requests.append((path, headers))
        for prefix, (status, fields, body) in self.answers.items():
            if path.startswith(prefix):
                self._send(handler, status, fields, body)
                return
        if path.startswith(f"/repos/{REPOSITORY}/releases"):
            self._list(handler, path, headers)
        elif path.startswith(f"/{REPOSITORY}/releases/download/"):
            self._send(handler, 302, {"Location": f"/storage{path}?signature=secret"}, b"")
        elif path.startswith("/storage/"):
            tag, _, name = path.partition("?")[0].partition("/download/")[2].partition("/")
            data = self.files.get(tag, {}).get(name)
            if data is None:
                self._send(handler, 404, {}, b"not found")
            else:
                self._file(handler, headers, data, name.endswith(".zip"))
        else:
            self._send(handler, 404, {}, b"")

    def _send(self, handler, status: int, fields: dict[str, str], body: bytes) -> None:
        handler.send_response(status)
        for name, value in ({"Content-Length": str(len(body))} | fields).items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(body)

    def _list(self, handler, path: str, headers: dict[str, str]) -> None:
        page = int(path.partition("&page=")[2] or 1)
        tags = list(reversed(self.files))
        shown = tags[(page - 1) * self.page_size : page * self.page_size]
        body = json.dumps(
            [
                {
                    "tag_name": tag,
                    "name": f"Hermit {tag}",
                    "draft": tag in self.drafts,
                    "prerelease": "-" in tag,
                    "published_at": "2026-12-28T12:00:00Z",
                    "body": "<script>alert(1)</script>",
                    "assets": [
                        {"name": name, "size": len(data), "state": "uploaded"}
                        for name, data in self.files[tag].items()
                    ],
                }
                for tag in shown
            ]
        ).encode()
        etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'
        fields = {"ETag": etag, "Content-Type": "application/json"}
        if page * self.page_size < len(tags):
            following = f"{self.address}/repos/{REPOSITORY}/releases?per_page=1&page={page + 1}"
            fields["Link"] = f'<{following}>; rel="next"'
        if headers.get("If-None-Match") == etag:
            self._send(handler, 304, {"Content-Length": "0"}, b"")
            return
        self._send(handler, 200, fields, body)

    def _file(self, handler, headers: dict[str, str], data: bytes, is_archive: bool) -> None:
        start = 0
        if self.supports_ranges and headers.get("Range"):
            start = int(headers["Range"].removeprefix("bytes=").rstrip("-"))
        handler.send_response(206 if start else 200)
        handler.send_header("Content-Length", str(len(data) - start))
        if start:
            handler.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        handler.end_headers()
        end = len(data)
        if is_archive and self.cuts:
            end = min(end, start + self.cuts.pop(0))
        for position in range(start, end, 20_000):
            if is_archive and self.delay:
                threading.Event().wait(self.delay)
            handler.wfile.write(data[position : min(end, position + 20_000)])
        if end < len(data):
            handler.close_connection = True
            handler.connection.close()
