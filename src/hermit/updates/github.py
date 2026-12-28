"""The list of releases on GitHub (https://docs.github.com/en/rest/releases/releases).

It only says what can be downloaded. Everything that matters for security comes from the signed
metadata. A release that is only on this list is never offered.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from hermit.core.errors import UpdateError
from hermit.network.update_transport import UpdateTransport
from hermit.updates.source import UpdateSource

log = logging.getLogger(__name__)

_PAGE = 50
_MAX_PAGES = 5
_MAX_BYTES = 4_000_000
_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')
_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}

UNREADABLE = "Hermit does not understand the answer of GitHub."
NOT_FOUND = "The releases of Hermit were not found on GitHub."


class RateLimitError(UpdateError):
    """GitHub does not answer any more questions from this address for some time."""

    def __init__(self, until: float) -> None:
        super().__init__("GitHub receives too many requests from this address at the moment.")
        #: When it can be asked again, as Unix time.
        self.until = until


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    size: int


@dataclass(frozen=True, slots=True)
class ListedRelease:
    tag: str
    name: str
    published_at: str
    is_prerelease: bool
    assets: tuple[Asset, ...]

    def has(self, name: str, size: int) -> bool:
        return Asset(name, size) in self.assets


class ReleaseList:
    """Reads the list, and remembers it as long as GitHub says that nothing has changed."""

    def __init__(
        self,
        source: UpdateSource,
        transport: UpdateTransport,
        cache: Path,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._source, self._transport, self._cache, self._now = source, transport, cache, now

    def read(self) -> list[ListedRelease]:
        """All published releases. Raises ``UpdateError``."""
        tag, known = self._load()
        url: str | None = f"{self._source.releases_url}?per_page={_PAGE}"
        releases: list[ListedRelease] = []
        new_tag = None
        for number in range(_MAX_PAGES):
            conditional = {"If-None-Match": tag} if number == 0 and tag else {}
            with self._transport.get(url, _HEADERS | conditional) as response:
                if response.status == 304 and conditional:
                    return known
                self._check(response.status, response.headers)
                releases += _parse(response.read(_MAX_BYTES))
                if number == 0:
                    new_tag = response.headers.get("ETag")
                following = _NEXT.search(response.headers.get("Link") or "")
            if following is None:
                if number == 0 and new_tag:
                    # The tag only describes the first page, so longer lists are not kept.
                    self._save(new_tag, releases)
                break
            url = following.group(1)
        return releases

    def _check(self, status: int, headers) -> None:
        if status == 200:
            return
        log.info("GitHub has answered with status %d", status)
        if status in (403, 429):
            raise RateLimitError(self._end_of_pause(headers))
        raise UpdateError(NOT_FOUND if status == 404 else UNREADABLE)

    def _end_of_pause(self, headers) -> float:
        now = self._now()
        try:
            if headers.get("Retry-After"):
                until = now + float(headers["Retry-After"])
            else:
                until = float(headers["X-RateLimit-Reset"])
        except (KeyError, TypeError, ValueError):
            until = now + 3600
        return min(max(until, now + 60), now + 24 * 3600)

    def _load(self) -> tuple[str | None, list[ListedRelease]]:
        try:
            stored = json.loads(self._cache.read_text("utf-8"))
            releases = [
                ListedRelease(
                    **{**entry, "assets": tuple(Asset(**asset) for asset in entry["assets"])}
                )
                for entry in stored["releases"]
            ]
            return stored["etag"], releases
        except (OSError, ValueError, KeyError, TypeError):
            return None, []

    def _save(self, tag: str, releases: list[ListedRelease]) -> None:
        text = json.dumps({"etag": tag, "releases": [asdict(entry) for entry in releases]})
        try:
            self._cache.write_text(text, "utf-8")
        except OSError as exc:
            log.info("The list of releases was not kept: %s", exc.strerror)


def _parse(data: bytes) -> list[ListedRelease]:
    """Entries that are drafts or not complete are left out."""
    try:
        entries = json.loads(data)
    except ValueError as exc:
        raise UpdateError(UNREADABLE) from exc
    if not isinstance(entries, list):
        raise UpdateError(UNREADABLE)
    releases = []
    for entry in entries:
        try:
            if entry["draft"] or not entry["published_at"]:
                continue
            assets = tuple(
                Asset(str(asset["name"]), int(asset["size"]))
                for asset in entry["assets"]
                if asset.get("state", "uploaded") == "uploaded"
            )
            releases.append(
                ListedRelease(
                    str(entry["tag_name"]),
                    str(entry["name"] or entry["tag_name"]),
                    str(entry["published_at"]),
                    bool(entry["prerelease"]),
                    assets,
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            log.info("An unreadable release was left out")
    return releases
