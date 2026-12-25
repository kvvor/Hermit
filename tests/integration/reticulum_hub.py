"""A plain Reticulum transport node with a TCP server, for tests on the loopback interface.

This is what a user-operated Reticulum endpoint looks like. It contains no Hermit code.
Usage: python reticulum_hub.py CONFIG_DIR PORT
"""

import sys
import time
from pathlib import Path

import RNS

CONFIG = """
[reticulum]
  enable_transport = Yes
  share_instance = No
  panic_on_interface_error = Yes

[interfaces]
  [[Hub]]
    type = TCPServerInterface
    enabled = Yes
    listen_ip = 127.0.0.1
    listen_port = {port}
"""


def main() -> None:
    directory, port = Path(sys.argv[1]), int(sys.argv[2])
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "config").write_text(CONFIG.format(port=port), encoding="utf-8")
    RNS.Reticulum(configdir=str(directory), loglevel=RNS.LOG_ERROR)
    print("ready", flush=True)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
