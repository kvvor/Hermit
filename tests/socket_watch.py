"""Watches which connections real programs open, for ``tools/packaged_github_test.ps1``.

    python tests/socket_watch.py

Reads the tables of Windows about 100 times per second, so that a short attempt is seen as well.
Every line of the input is a command, and gets one line as the answer:

    watch NAME PROCESS_ID    from now on
    report                   {name: [[protocol, local address, remote address], ...]}, and the looks
    quit

Only sockets that other computers could see or reach are reported. It shows what a program has
opened, and nothing about the content.
"""

import ctypes
import ipaddress
import json
import struct
import sys
import threading
import time
from ctypes import wintypes

_TCP, _UDP = ctypes.windll.iphlpapi.GetExtendedTcpTable, ctypes.windll.iphlpapi.GetExtendedUdpTable
_IPV4, _IPV6 = 2, 23
_TCP_ALL, _UDP_ALL = 5, 1
#: Function, its kind of table, size of a row, and the places of address and port in it.
_TABLES = (
    ("TCP", _TCP, _IPV4, _TCP_ALL, 24, (4, 8), (12, 16), 20),
    ("TCP", _TCP, _IPV6, _TCP_ALL, 56, (0, 20), (24, 44), 52),
    ("UDP", _UDP, _IPV4, _UDP_ALL, 12, (0, 4), None, 8),
    ("UDP", _UDP, _IPV6, _UDP_ALL, 28, (0, 20), None, 24),
)


def _rows(function, family: int, kind: int, size: int) -> list[bytes]:
    needed = wintypes.DWORD(0)
    while True:
        buffer = ctypes.create_string_buffer(needed.value + 4096)
        needed = wintypes.DWORD(len(buffer))
        result = function(buffer, ctypes.byref(needed), False, family, kind, 0)
        if result == 0:
            break
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise OSError(result, "the table of connections cannot be read")
    (count,) = struct.unpack_from("<I", buffer.raw)
    return [buffer.raw[4 + i * size : 4 + (i + 1) * size] for i in range(count)]


def sockets(process_ids: set[int]) -> list[tuple[int, str, str, str]]:
    """Process, protocol, local and remote address of every socket of these programs."""
    found = []
    for protocol, function, family, kind, size, local, remote, owner in _TABLES:
        length = 4 if family == _IPV4 else 16
        for row in _rows(function, family, kind, size):
            (process_id,) = struct.unpack_from("<I", row, owner)
            if process_id in process_ids:
                ends = [_endpoint(row, place, length) if place else "" for place in (local, remote)]
                found.append((process_id, protocol, *ends))
    return found


def _endpoint(row: bytes, place: tuple[int, int], length: int) -> str:
    address = ipaddress.ip_address(row[place[0] : place[0] + length])
    (port,) = struct.unpack_from(">H", row, place[1])
    return f"{address}|{port}"


def is_outside(local: str, remote: str) -> bool:
    own, other = (
        ipaddress.ip_address(end.split("|")[0]) if end else None for end in (local, remote)
    )
    return not own.is_loopback or not (other is None or other.is_loopback or other.is_unspecified)


class Watch(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.names: dict[int, str] = {}
        self.seen: dict[str, set[tuple[str, str, str]]] = {}
        self.looks = 0
        self.problem: str | None = None

    def run(self) -> None:
        try:
            while True:
                names = dict(self.names)
                for process_id, protocol, local, remote in sockets(set(names)):
                    if is_outside(local, remote):
                        self.seen[names[process_id]].add((protocol, local, remote))
                self.looks += 1
                time.sleep(0.008)
        except Exception as exc:  # noqa: BLE001 - without this, silence would look like "no leak"
            self.problem = repr(exc)


def main() -> None:
    watch = Watch()
    watch.start()
    print("ready", flush=True)
    for line in sys.stdin:
        command, *arguments = line.split()
        if command == "quit":
            return
        if command == "watch":
            name, process_id = arguments
            watch.seen.setdefault(name, set())
            watch.names = watch.names | {int(process_id): name}
            print("ok", flush=True)
        else:
            answer = {name: sorted(seen.copy()) for name, seen in watch.seen.items()}
            report = {"seen": answer, "looks": watch.looks, "problem": watch.problem}
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
