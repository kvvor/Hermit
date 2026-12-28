"""Requests to GitHub, the list of releases, the signed list, and the download.

A real HTTPS server runs on this computer. Only GitHub itself is replaced.
"""

import json
import socket
import threading
import time
from dataclasses import replace
from datetime import timedelta

import pytest

from hermit.core.errors import (
    UntrustedUpdateError,
    UpdateCancelledError,
    UpdateConnectionError,
    UpdateError,
)
from hermit.models.update import Channel, Progress
from hermit.network.update_transport import UpdateTransport
from hermit.updates.download import NO_SPACE, NOT_AVAILABLE, Download
from hermit.updates.github import NOT_FOUND, UNREADABLE, RateLimitError, ReleaseList
from hermit.updates.metadata import EXPIRED, UNTRUSTED, SignedReleases
from hermit.updates.source import UpdateSource
from update_repository import RepositoryProblem, new_key, signer_for
from update_tools import Developer, GitHub, connect, package_of

V1, V2 = "0.4.0-alpha.1", "0.4.0-alpha.2"


@pytest.fixture
def github(tmp_path):
    server = GitHub(tmp_path / "server")
    yield server
    server.close()


@pytest.fixture
def developer(tmp_path):
    return Developer(tmp_path / "developer")


@pytest.fixture
def transport(github):
    return UpdateTransport(github.source(None), connect)


@pytest.fixture
def client(tmp_path, github, developer, transport):
    """The signed list as Hermit reads it."""
    return Client(tmp_path / "client", github, developer.trusted_root, transport)


class Client(SignedReleases):
    def __init__(self, directory, github, root, transport):
        super().__init__(directory, root)
        self._address, self._transport = github.source(root).metadata_url, transport

    def fetch(self, url):
        with self._transport.get(url) as response:
            if response.status == 404:
                raise FileNotFoundError
            yield from response.chunks()

    def update(self):
        return self.refresh(self._address, self.fetch)

    def versions(self):
        return [release.version for release in self.update()]


# --- Transport ------------------------------------------------------------------------------------


def test_real_source_is_the_repository_of_hermit():
    source = UpdateSource.load()
    assert source.releases_url == "https://api.github.com/repos/kvvor/Hermit/releases"
    assert source.metadata_url == (
        "https://github.com/kvvor/Hermit/releases/download/update-metadata/"
    )
    assert source.authority is None
    assert all(host.endswith(("github.com", ".githubusercontent.com")) for host in source.hosts)


def test_requests_tell_nothing_about_the_user(github, transport):
    github.files["v1.0.0"] = {"a.zip": b"data"}
    url = github.source(None).download_url("v1.0.0", "a.zip")
    with transport.get(url) as response:
        assert (response.status, response.read(100)) == (200, b"data")
    assert len(github.requests) == 2  # GitHub redirects to another address.
    for _, headers in github.requests:
        assert headers == {
            "Host": f"localhost:{github.port}",
            "User-Agent": "Hermit",
            "Accept-Encoding": "identity",
        }


@pytest.mark.parametrize(
    "location",
    [
        "https://example.org/file",
        "http://localhost/file",
        "https://user@localhost/file",
        "file:///C:/secret",
        "//example.org/file",
        "https://localhost.example.org/",
    ],
)
def test_other_servers_are_never_asked(github, location):
    asked = []

    def connect_and_remember(host, port, is_cancelled):
        asked.append((host, port))
        return connect(host, port, is_cancelled)

    transport = UpdateTransport(github.source(None), connect_and_remember)
    github.answers["/start"] = (302, {"Location": location}, b"")
    with pytest.raises(UntrustedUpdateError):
        transport.get(f"{github.address}/start")
    assert asked == [("localhost", github.port)]


def test_endless_redirects_end(github, transport):
    github.answers["/start"] = (302, {"Location": "/start"}, b"")
    with pytest.raises(UpdateError, match="too often"):
        transport.get(f"{github.address}/start")
    assert len(github.requests) == 6


def test_unknown_certificate_is_refused(github):
    transport = UpdateTransport(replace(github.source(None), authority=None), connect)
    with pytest.raises(UntrustedUpdateError, match="could not be verified"):
        transport.get(f"{github.address}/")
    assert github.requests == []


def test_certificate_for_another_name_is_refused(github):
    source = replace(github.source(None), hosts=frozenset({"127.0.0.1"}))
    with pytest.raises(UntrustedUpdateError, match="could not be verified"):
        UpdateTransport(source, connect).get(f"https://127.0.0.1:{github.port}/")


def test_missing_connection(github):
    def refuse(*_):
        raise ConnectionRefusedError

    transport = UpdateTransport(github.source(None), refuse)
    with pytest.raises(UpdateConnectionError, match="could not be reached"):
        transport.get(f"{github.address}/")


def test_silent_server_does_not_block_forever(github, monkeypatch):
    monkeypatch.setattr("hermit.network.update_transport._TIMEOUT", 0.3)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        port = silent.getsockname()[1]
        transport = UpdateTransport(github.source(None), connect)
        started = time.monotonic()
        with pytest.raises(UpdateConnectionError):
            transport.get(f"https://localhost:{port}/")
        assert time.monotonic() - started < 5


def test_cancelling_ends_a_waiting_request(github, transport):
    github.files["v1.0.0"] = {"a.zip": b"x" * 200_000}
    github.delay = 0.3
    url = github.source(None).download_url("v1.0.0", "a.zip")
    threading.Timer(0.5, transport.cancel).start()
    started = time.monotonic()
    with pytest.raises(UpdateCancelledError), transport.get(url) as response:
        response.read(1_000_000)
    assert time.monotonic() - started < 2
    with pytest.raises(UpdateCancelledError):
        transport.get(url)
    transport.resume()
    github.delay = 0
    with transport.get(url) as response:
        assert len(response.read(1_000_000)) == 200_000


# --- The list of releases -------------------------------------------------------------------------


@pytest.fixture
def releases(tmp_path, github, transport):
    return ReleaseList(github.source(None), transport, tmp_path / "releases.json", lambda: 1000.0)


def test_list_of_releases(github, releases):
    github.files |= {"v0.4.0-alpha.1": {"a.zip": b"12345"}, "v0.4.0": {}, "v0.5.0": {}}
    github.drafts = {"v0.5.0"}
    listed = {entry.tag: entry for entry in releases.read()}
    assert set(listed) == {"v0.4.0", "v0.4.0-alpha.1", "update-metadata"}
    entry = listed["v0.4.0-alpha.1"]
    assert entry.is_prerelease and not listed["v0.4.0"].is_prerelease
    assert entry.published_at == "2026-12-28T12:00:00Z"
    assert entry.has("a.zip", 5) and not entry.has("a.zip", 6) and not entry.has("b.zip", 5)


def test_unchanged_list_is_not_transferred_again(github, releases):
    github.files["v0.4.0"] = {"a.zip": b"12345"}
    first = releases.read()
    assert "If-None-Match" not in github.requests[-1][1]
    assert releases.read() == first
    assert github.requests[-1][1]["If-None-Match"].startswith('"')
    github.files["v0.4.1"] = {}
    assert len(releases.read()) == len(first) + 1


def test_damaged_memory_of_the_list_does_not_matter(github, releases, tmp_path):
    for content in ("{", '{"etag": "x"}', '{"etag": "x", "releases": [{"tag": 1}]}', "[]"):
        (tmp_path / "releases.json").write_text(content, "utf-8")
        assert [entry.tag for entry in releases.read()] == ["update-metadata"]


def test_long_list_has_pages(github, releases):
    github.page_size = 2
    github.files |= {f"v0.4.{number}": {} for number in range(6)}
    assert len(releases.read()) == 7
    assert len(releases.read()) == 7  # Not taken from an answer about the first page only.


@pytest.mark.parametrize(
    ("status", "headers", "until"),
    [
        (403, {"X-RateLimit-Reset": "1900"}, 1900),
        (429, {"Retry-After": "120"}, 1120),
        (429, {"Retry-After": "0"}, 1060),
        (403, {}, 4600),
        (403, {"X-RateLimit-Reset": "nonsense"}, 4600),
        (403, {"X-RateLimit-Reset": "99999999999"}, 1000 + 24 * 3600),
    ],
)
def test_limit_of_github_is_respected(github, releases, status, headers, until):
    github.answers["/repos"] = (status, headers, b"{}")
    with pytest.raises(RateLimitError) as caught:
        releases.read()
    assert caught.value.until == until


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (404, b"{}", NOT_FOUND),
        (500, b"", UNREADABLE),
        (304, b"", UNREADABLE),  # Nobody has asked for that.
        (200, b"not json", UNREADABLE),
        (200, b'{"message": "an object"}', UNREADABLE),
    ],
)
def test_strange_answers_are_errors(github, releases, status, body, message):
    github.answers["/repos"] = (status, {}, body)
    with pytest.raises(UpdateError) as caught:
        releases.read()
    assert caught.value.user_message == message


def test_incomplete_entries_are_left_out(github, releases):
    good = {
        "tag_name": "v1.0.0", "name": None, "draft": False, "prerelease": False,
        "published_at": "2026-01-01", "body": None,
        "assets": [{"name": "a", "size": 1, "state": "starter"}, {"name": "b", "size": 2}],
    }  # fmt: skip
    entries = [good, {}, None, 5, good | {"assets": None}, good | {"published_at": None}]
    github.answers["/repos"] = (200, {}, json.dumps(entries).encode())
    (entry,) = releases.read()
    assert (entry.name, [asset.name for asset in entry.assets]) == ("v1.0.0", ["b"])


# --- The signed list ------------------------------------------------------------------------------


def test_signed_versions_are_read(github, developer, client, tmp_path):
    archive = tmp_path / "update.zip"
    archive.write_bytes(developer.publish(V1, notes="# New\n- better"))
    developer.publish("0.4.0-alpha.10")
    developer.publish(V2)
    github.upload(developer)
    releases = client.update()
    assert [release.version for release in releases] == ["0.4.0-alpha.10", V2, V1]
    first = releases[-1]
    assert (first.channel, first.notes) == (Channel.ALPHA, "# New\n- better")
    assert first.size == archive.stat().st_size
    client.verify(first, archive)


def test_copy_is_verified_without_a_connection(github, developer, client):
    developer.publish(V1)
    github.upload(developer)
    expected = client.update()
    github.requests.clear()
    assert client.load() == expected
    assert github.requests == []


@pytest.mark.parametrize("name", ["timestamp.json", "2.snapshot.json", "2.targets.json"])
def test_changed_metadata_is_refused(github, developer, client, name):
    developer.publish(V1)
    github.upload(developer)
    files = github.files["update-metadata"]
    changed = files[name].replace(b'"expires": "202', b'"expires": "203')
    assert changed != files[name]
    files[name] = changed
    with pytest.raises(UntrustedUpdateError) as caught:
        client.update()
    assert caught.value.user_message == UNTRUSTED


@pytest.mark.parametrize("name", ["timestamp.json", "2.snapshot.json", "2.targets.json"])
def test_metadata_without_signature_is_refused(github, developer, client, name):
    developer.publish(V1)
    github.upload(developer)
    values = json.loads(github.files["update-metadata"][name])
    values["signatures"] = []
    github.files["update-metadata"][name] = json.dumps(values).encode()
    with pytest.raises(UntrustedUpdateError):
        client.update()


def test_somebody_else_cannot_sign(github, developer, client, tmp_path):
    """An attacker controls the whole account on GitHub, but does not have the keys."""
    attacker = Developer(tmp_path / "attacker")
    attacker.publish("9.0.0")
    github.upload(attacker, "9.0.0")
    with pytest.raises(UntrustedUpdateError):
        client.update()
    # Not even with a new list of keys that nobody has announced with a trusted key.
    github.files["update-metadata"]["2.root.json"] = github.files["update-metadata"]["1.root.json"]
    with pytest.raises(UntrustedUpdateError):
        client.update()
    github.upload(developer)
    assert client.versions() == []


def test_older_list_is_refused(github, developer, client):
    developer.publish(V1)
    github.upload(developer)
    old = dict(github.files["update-metadata"])
    developer.publish(V2)
    github.upload(developer)
    assert client.versions() == [V2, V1]
    github.files["update-metadata"] = old  # Everything in it is signed correctly.
    with pytest.raises(UntrustedUpdateError):
        client.update()
    assert [release.version for release in client.load()] == [V2, V1]


def test_expired_list_is_no_statement_about_new_versions(github, developer, client):
    developer.time -= timedelta(days=61)
    developer.publish(V1)
    github.upload(developer)
    with pytest.raises(UpdateError) as caught:
        client.update()
    assert caught.value.user_message == EXPIRED
    assert not isinstance(caught.value, UntrustedUpdateError)
    # The timestamp key is enough to say that it is still the newest list.
    developer.time += timedelta(days=61)
    developer.repository.refresh(developer.timestamp)
    github.upload(developer)
    assert client.versions() == [V1]


def test_change_of_all_keys(github, developer, client, tmp_path):
    github.upload(developer)
    assert client.versions() == []
    old_release, old_root = developer.release, developer.root
    developer.release, developer.timestamp, developer.root = (
        signer_for(new_key()) for _ in range(3)
    )
    keys = [developer.root.public_key, developer.backup.public_key]
    developer.repository.change_keys(
        old_root, keys, developer.release, developer.timestamp, developer.root
    )
    developer.publish(V1)
    github.upload(developer)
    assert client.versions() == [V1]
    # A new installation begins with the first root file and follows the same way.
    fresh = Client(tmp_path / "fresh", github, developer.trusted_root, client._transport)
    assert fresh.versions() == [V1]
    with pytest.raises(RepositoryProblem):
        developer.repository.add(
            developer.archives / f"Hermit-v{V1}-Windows-x64.zip", V1, 1, "1.0.0", "", old_release
        )


def test_timestamp_key_cannot_sign_a_version(developer):
    with pytest.raises(RepositoryProblem, match="may not sign targets"):
        developer.release = developer.timestamp
        developer.publish(V1)


def test_unknown_descriptions_are_left_out(github, developer, client):
    """A future version may describe its files in another way, or for another system."""
    developer.publish(V1)
    changes = (
        ("0.5.0", {"schema_version": 2}),
        ("0.5.1", {"platform": "linux"}),
        ("0.5.2", {"architecture": "arm64"}),
        ("0.5.3", {"version": "0.5.3-gamma.1"}),
        ("0.5.4", {"version": "0.5.5"}),
        ("0.5.6", {"installed_size": "big"}),
        ("0.5.7", {"minimum_updater_version": None}),
    )
    for version, _ in changes:
        developer.publish(version)
    targets = developer.repository.targets.signed
    for version, change in changes:
        target = targets.targets[f"Hermit-v{version}-Windows-x64.zip"]
        target.unrecognized_fields["custom"] |= change
    developer.repository._replace_targets(targets, developer.release)
    github.upload(developer)
    assert client.versions() == [V1]


def test_missing_metadata_is_no_attack(github, client):
    with pytest.raises(UpdateError, match="not found on GitHub") as caught:
        client.update()
    assert not isinstance(caught.value, UntrustedUpdateError)


# --- Download -------------------------------------------------------------------------------------


@pytest.fixture
def release(github, developer, client):
    developer.publish(V1, package_of(V1) + b"\0" * 300_000)
    github.upload(developer, V1)
    return client.update()[0]


@pytest.fixture
def url(github, release):
    return github.source(None).download_url(f"v{V1}", release.artifact)


def test_download_reports_real_progress(github, transport, client, release, url, tmp_path):
    seen: list[Progress] = []
    github.delay = 0.02
    file = Download(tmp_path / "downloads", release).run(transport, url, seen.append)
    client.verify(release, file)
    assert (seen[0].done, seen[-1].done) == (0, release.size)
    assert [p.done for p in seen] == sorted(p.done for p in seen)
    assert all(p.total == release.size for p in seen)


def test_interrupted_download_is_continued(github, transport, client, release, url, tmp_path):
    github.cuts = [100_000]
    download = Download(tmp_path / "downloads", release)
    with pytest.raises(UpdateConnectionError):
        download.run(transport, url, lambda _: None)
    stored = download.partial.stat().st_size
    assert 0 < stored <= 100_000 and not download.file.exists()
    # The program was closed in the meantime.
    seen: list[Progress] = []
    client.verify(
        release, Download(tmp_path / "downloads", release).run(transport, url, seen.append)
    )
    assert seen[0].done == stored
    assert github.requests[-1][1]["Range"] == f"bytes={stored}-"


def test_server_that_cannot_continue_starts_again(
    github, transport, client, release, url, tmp_path
):
    github.cuts = [100_000]
    github.supports_ranges = False
    download = Download(tmp_path / "downloads", release)
    with pytest.raises(UpdateConnectionError):
        download.run(transport, url, lambda _: None)
    client.verify(release, download.run(transport, url, lambda _: None))


def test_part_of_another_archive_is_never_used(github, transport, release, url, tmp_path):
    other = replace(release, sha256="0" * 64)
    assert Download(tmp_path, other).partial != Download(tmp_path, release).partial


def test_replaced_archive_is_noticed(github, transport, client, release, url, tmp_path):
    name = release.artifact
    data = github.files[f"v{V1}"][name]
    github.files[f"v{V1}"][name] = data[:-1] + b"\1"
    file = Download(tmp_path / "downloads", release).run(transport, url, lambda _: None)
    with pytest.raises(UntrustedUpdateError):
        client.verify(release, file)
    for wrong in (data + b"\0", data[:-1]):  # Another size is noticed before the end.
        github.files[f"v{V1}"][name] = wrong
        download = Download(tmp_path / f"other-{len(wrong)}", release)
        with pytest.raises(UpdateError, match="not available"):
            download.run(transport, url, lambda _: None)
        assert not download.file.exists()


def test_missing_archive(github, transport, release, url, tmp_path):
    github.files[f"v{V1}"].clear()
    with pytest.raises(UpdateError) as caught:
        Download(tmp_path / "downloads", release).run(transport, url, lambda _: None)
    assert caught.value.user_message == NOT_AVAILABLE


def test_full_disk_is_noticed_before(github, transport, release, url, tmp_path, monkeypatch):
    usage = type("Usage", (), {"free": 1000})
    monkeypatch.setattr("hermit.updates.download.shutil.disk_usage", lambda _: usage)
    github.requests.clear()
    with pytest.raises(UpdateError) as caught:
        Download(tmp_path / "downloads", release).run(transport, url, lambda _: None)
    assert caught.value.user_message == NO_SPACE
    assert github.requests == []


def test_remaining_time():
    assert Progress(10, 100).remaining is None
    assert Progress(10, 100, 30.0).remaining == 3.0
