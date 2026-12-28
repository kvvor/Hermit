"""The files of the Tor Project that Hermit distributes."""

import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from hermit import resources
from hermit.core.errors import NetworkError

MISSING = (
    "The Tor program is missing. It is part of Hermit. A virus scanner may have removed it. "
    "Unpack Hermit again, or allow the folder “tor” in your virus scanner."
)
DAMAGED = (
    "The Tor program differs from the one that Hermit was built with, so it is not started. "
    "Unpack Hermit again."
)
NOT_SUPPORTED = "This version of Hermit only contains Tor for Windows."


def load_manifest() -> dict:
    return json.loads(resources.TOR_BUNDLE.read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class TorBundle:
    directory: Path
    manifest: dict

    @classmethod
    def find(cls) -> "TorBundle":
        """The bundle of this version, or the one of ``tools/fetch_tor.py`` while developing."""
        manifest = load_manifest()
        if getattr(sys, "frozen", False):
            # Beside the libraries. An update never changes the files of a running version.
            return cls(Path(sys._MEIPASS) / "tor", manifest)
        root = Path(__file__).resolve().parents[4]
        return cls(root / "vendor" / f"tor-{manifest['version']}", manifest)

    @property
    def executable(self) -> Path:
        return self.directory / "tor.exe"

    @property
    def version(self) -> str:
        return self.manifest["tor"]

    @property
    def is_present(self) -> bool:
        return all((self.directory / name).is_file() for name in self.manifest["files"])

    def verify(self) -> None:
        """Compare every file with its pinned checksum. Raises ``NetworkError``."""
        if sys.platform != "win32":
            raise NetworkError(NOT_SUPPORTED)
        for name, entry in self.manifest["files"].items():
            try:
                data = (self.directory / name).read_bytes()
            except OSError as exc:
                raise NetworkError(MISSING) from exc
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise NetworkError(DAMAGED)
