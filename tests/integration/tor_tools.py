"""Looks at the connections of real processes from outside, with the tools of Windows."""

import csv
import io
import ipaddress
import shutil
import subprocess
import time
from pathlib import Path

#: The list of all relays. It is public, the same for everybody, and signed by the Tor network. Tor
#: checks it again. Nothing in these files belongs to a user, an onion service or a guard.
RELAY_FILES = ("cached-certs", "cached-microdesc-consensus", "cached-microdescs.new")


class RelayList:
    """Keeps the list between tests, as Hermit itself does between two starts.

    Each new profile would otherwise download several megabytes from the Tor network again.
    """

    def __init__(self, cache: Path) -> None:
        self._cache = cache

    def give(self, tor_directory: Path) -> None:
        data = tor_directory / "data"
        if not (data / RELAY_FILES[1]).exists() and (self._cache / RELAY_FILES[1]).exists():
            data.mkdir(parents=True, exist_ok=True)
            for name in RELAY_FILES:
                shutil.copyfile(self._cache / name, data / name)

    def keep(self, tor_directory: Path) -> None:
        """Only called after Tor has ended."""
        files = [tor_directory / "data" / name for name in RELAY_FILES]
        if all(file.exists() for file in files) and files[2].stat().st_size > 3_000_000:
            for file in files:
                shutil.copyfile(file, self._cache / file.name)


def _run(*command: str) -> str:
    result = subprocess.run(command, capture_output=True, check=True)
    return result.stdout.decode("utf-8", "replace")


def children_of(process_id: int, name: str) -> list[int]:
    """Process ids of the direct child processes with this name."""
    script = (
        f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={process_id}' | "
        "Select-Object Name,ProcessId | ConvertTo-Csv -NoTypeInformation"
    )
    rows = csv.DictReader(io.StringIO(_run("powershell", "-NoProfile", "-Command", script)))
    return [int(row["ProcessId"]) for row in rows if row["Name"].lower() == name]


def sockets_of(process_id: int) -> list[tuple[str, str, str]]:
    """All sockets of a process as (protocol, local address, remote address)."""
    sockets = []
    for line in _run("netstat", "-ano").splitlines():
        words = line.split()
        if len(words) >= 4 and words[0] in ("TCP", "UDP") and words[-1] == str(process_id):
            sockets.append((words[0], words[1], words[2]))
    return sockets


def outside_sockets(process_id: int) -> list[tuple[str, str, str]]:
    """Sockets that other computers could see or reach."""
    return [
        entry
        for entry in sockets_of(process_id)
        if not _is_loopback(entry[1]) or not (_is_unset(entry[2]) or _is_loopback(entry[2]))
    ]


def _host(endpoint: str) -> str:
    return endpoint.rpartition(":")[0].strip("[]").partition("%")[0]


def _is_unset(endpoint: str) -> bool:
    return _host(endpoint) in ("*", "0.0.0.0", "::", "")


def _is_loopback(endpoint: str) -> bool:
    try:
        return ipaddress.ip_address(_host(endpoint)).is_loopback
    except ValueError:
        return False


class Watch:
    """Collects everything that a process ever shows during a test, not only its last state."""

    def __init__(self, *process_ids: int) -> None:
        self._process_ids = process_ids
        self.seen: set[tuple[str, str, str]] = set()

    def look(self, seconds: float = 0.0) -> None:
        end = time.monotonic() + seconds
        while True:
            for process_id in self._process_ids:
                self.seen.update(outside_sockets(process_id))
            if time.monotonic() >= end:
                return
            time.sleep(0.3)


def end_process(process_id: int) -> None:
    """End one process without a warning, like a crash."""
    _run("taskkill", "/F", "/PID", str(process_id))


def is_running(process_id: int) -> bool:
    return f'"{process_id}"' in _run("tasklist", "/FI", f"PID eq {process_id}", "/FO", "CSV", "/NH")
