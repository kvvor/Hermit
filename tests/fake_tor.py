"""A test double of the Tor process: real sockets and the real protocols, but no Tor network.

It accepts the same command line as Tor. SOCKS connections are answered according to the file
``targets.json`` beside its configuration: {"name:port": port on this computer, or an error code}.
Every request is written to ``requests.txt``. A file ``hang`` makes it stop to answer. Each line of
``ends.txt`` lets one start fail: the process prints it and ends, before it opens any port.
"""

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

SERVER_KEY = b"Tor safe cookie authentication server-to-controller hash"
CLIENT_KEY = b"Tor safe cookie authentication controller-to-server hash"
ONION = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid"


class FakeTor:
    def __init__(self, configuration: str) -> None:
        def option(name: str) -> Path:
            value = re.search(rf'^{name} "(.*)"$', configuration, re.MULTILINE).group(1)
            return Path(value.replace("\\\\", "\\"))

        self.port_file = option("ControlPortWriteToFile")
        self.runtime = self.port_file.parent
        self.cookie = secrets.token_bytes(32)
        option("CookieAuthFile").write_bytes(self.cookie)
        self.socks = socket.create_server(("127.0.0.1", 0))
        self.control = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self.accept_socks, daemon=True).start()

    @property
    def hangs(self) -> bool:
        return (self.runtime / "hang").exists()

    def run(self) -> None:
        """Serve one control connection, like the owner of a Tor process has it."""
        port = self.control.getsockname()[1]
        self.port_file.write_text(f"PORT=127.0.0.1:{port}\n", "ascii")
        connection, _ = self.control.accept()
        stream = connection.makefile("rb")
        nonces = b""

        def reply(*lines: str) -> None:
            connection.sendall("".join(f"{line}\r\n" for line in lines).encode())

        for raw in stream:
            while self.hangs:
                time.sleep(0.05)
            words = raw.decode().split()
            match words[0]:
                case "AUTHCHALLENGE":
                    nonces = bytes.fromhex(words[2]) + secrets.token_bytes(32)
                    proof = hmac.new(SERVER_KEY, self.cookie + nonces, hashlib.sha256).hexdigest()
                    reply(f"250 AUTHCHALLENGE SERVERHASH={proof} SERVERNONCE={nonces[32:].hex()}")
                case "AUTHENTICATE":
                    proof = hmac.new(CLIENT_KEY, self.cookie + nonces, hashlib.sha256).hexdigest()
                    if words[1] != proof:
                        reply("515 Authentication failed")
                        return
                    reply("250 OK")
                case "GETINFO":
                    reply(f"250-{words[1]}={self.info(words[1])}", "250 OK")
                case "ADD_ONION":
                    lines = [f"250-ServiceID={ONION}"]
                    if words[1].startswith("NEW:"):
                        lines.append("250-PrivateKey=ED25519-V3:" + "A" * 86 + "==")
                    reply(*lines, "250 OK")
                    if not (self.runtime / "unpublished").exists():
                        reply(f"650 HS_DESC UPLOADED {ONION} UNKNOWN $AAAA")
                case "SIGNAL" if words[1] == "SHUTDOWN":
                    reply("250 OK")
                    return
                case _:
                    reply("250 OK")

    def info(self, key: str) -> str:
        return {
            "status/bootstrap-phase": 'NOTICE BOOTSTRAP PROGRESS=100 TAG=done SUMMARY="Done"',
            "status/circuit-established": "1",
            "network-liveness": "up",
            "version": "0.0.0-fake",
            "net/listeners/socks": f'"127.0.0.1:{self.socks.getsockname()[1]}"',
        }[key]

    def accept_socks(self) -> None:
        while True:
            client, _ = self.socks.accept()
            threading.Thread(target=self.serve_socks, args=(client,), daemon=True).start()

    def serve_socks(self, client: socket.socket) -> None:
        stream = client.makefile("rb")
        _, count = stream.read(2)
        assert 2 in stream.read(count)
        client.sendall(b"\x05\x02")
        _, length = stream.read(2)
        user = stream.read(length)
        password = stream.read(stream.read(1)[0])
        client.sendall(b"\x01\x00")
        _, command, _, kind = stream.read(4)
        assert command == 1
        host = stream.read(stream.read(1)[0]).decode() if kind == 3 else f"number-{kind}"
        port = int.from_bytes(stream.read(2), "big")
        with open(self.runtime / "requests.txt", "a", encoding="utf-8") as file:
            file.write(f"{host}:{port} {user.decode()}:{password.decode()}\n")
        while self.hangs:
            time.sleep(0.05)
        targets = json.loads((self.runtime / "targets.json").read_text("utf-8"))
        target = targets.get(f"{host}:{port}", {"error": 4})
        if isinstance(target, dict):
            client.sendall(bytes([5, target["error"], 0, 1, 0, 0, 0, 0, 0, 0]))
            client.close()
            return
        server = socket.create_connection(("127.0.0.1", target))
        client.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        threading.Thread(target=forward, args=(client, server), daemon=True).start()
        forward(server, client)


def forward(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    for connection in (source, target):
        with contextlib.suppress(OSError):
            connection.shutdown(socket.SHUT_RDWR)


def end_early(ends: Path) -> None:
    if ends.exists() and (lines := ends.read_text("utf-8").splitlines()):
        ends.write_text("\n".join(lines[1:]), "utf-8")
        print(lines[0], flush=True)  # noqa: T201 - Tor does the same.
        sys.exit(1)


if __name__ == "__main__":
    torrc = Path(sys.argv[sys.argv.index("-f") + 1])
    end_early(torrc.with_name("ends.txt"))
    FakeTor(torrc.read_text("utf-8")).run()
