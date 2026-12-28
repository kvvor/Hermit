"""Downloads one archive, and continues after an interruption."""

import logging
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from hermit.core.errors import UpdateCancelledError, UpdateError
from hermit.models.update import Progress, SignedRelease
from hermit.network.update_transport import CANCELLED, Response, UpdateTransport

log = logging.getLogger(__name__)

_RANGE = re.compile(r"bytes (\d+)-\d+/(\d+|\*)")
#: Seconds between two reports, and over which the speed is measured.
_REPORT_SECONDS = 0.2
_SPEED_SECONDS = 5.0
#: Free space that has to remain on the disk.
_RESERVE = 50_000_000

NO_SPACE = "There is not enough free space on the disk for this update."
NOT_AVAILABLE = "The update is not available on GitHub at the moment."
NOT_STORED = "Hermit could not store the update on the disk."


class Download:
    """The archive of one signed release.

    The name of the unfinished file contains the signed hash. So a part of one archive can never
    be continued with another one, and a file that was replaced on the server is noticed.
    """

    def __init__(self, directory: Path, release: SignedRelease) -> None:
        self._directory, self._release = directory, release
        self.file = directory / f"{release.sha256[:32]}.zip"
        self.partial = self.file.with_suffix(".part")

    @property
    def received(self) -> int:
        """Bytes of the unfinished file."""
        return self.partial.stat().st_size if self.partial.exists() else 0

    def run(
        self,
        transport: UpdateTransport,
        url: str,
        on_progress: Callable[[Progress], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> Path:
        """Return the complete file. Its content still has to be verified."""
        total = self._release.size
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            if self.file.exists():
                return self.file
            done = self.received
            if done > total:
                self.partial.unlink()
                done = 0
            if shutil.disk_usage(self._directory).free < total - done + _RESERVE:
                raise UpdateError(NO_SPACE)
            if done < total:
                self._receive(transport, url, done, on_progress, clock)
            self.partial.replace(self.file)
        except UpdateError:
            raise
        except OSError as exc:
            log.error("The update could not be stored: %s", exc.strerror)
            raise UpdateError(NOT_STORED) from exc
        return self.file

    def discard(self) -> None:
        """Remove what this download has stored."""
        for file in (self.file, self.partial):
            file.unlink(missing_ok=True)

    def _receive(
        self,
        transport: UpdateTransport,
        url: str,
        done: int,
        on_progress: Callable[[Progress], None],
        clock: Callable[[], float],
    ) -> None:
        total = self._release.size
        headers = {"Range": f"bytes={done}-"} if done else {}
        with transport.get(url, headers) as response:
            if response.status == 206 and self._continues(response, done):
                mode = "ab"
            elif response.status == 200:
                mode, done = "wb", 0  # The server sends everything again.
            else:
                log.info("The archive was not received (status %d)", response.status)
                raise UpdateError(NOT_AVAILABLE)
            meter = _Meter(clock, done)
            reported = float("-inf")
            on_progress(Progress(done, total))
            with self.partial.open(mode) as file:
                for chunk in response.chunks():
                    done += len(chunk)
                    if done > total:
                        raise UpdateError(NOT_AVAILABLE)
                    file.write(chunk)
                    if clock() - reported >= _REPORT_SECONDS:
                        reported = clock()
                        on_progress(Progress(done, total, meter.speed(done)))
                    if transport.is_cancelled:
                        raise UpdateCancelledError(CANCELLED)
        if done != total:
            raise UpdateError(NOT_AVAILABLE)
        on_progress(Progress(done, total, meter.speed(done)))

    def _continues(self, response: Response, done: int) -> bool:
        match = _RANGE.fullmatch(response.headers.get("Content-Range") or "")
        return (
            match is not None
            and int(match.group(1)) == done
            and match.group(2) in ("*", str(self._release.size))
        )


class _Meter:
    """The speed during the last seconds."""

    def __init__(self, clock: Callable[[], float], done: int) -> None:
        self._clock = clock
        self._points = [(clock(), done)]

    def speed(self, done: int) -> float | None:
        now = self._clock()
        self._points.append((now, done))
        while len(self._points) > 2 and now - self._points[1][0] > _SPEED_SECONDS:
            del self._points[0]
        seconds = now - self._points[0][0]
        return (done - self._points[0][1]) / seconds if seconds >= 1 else None
