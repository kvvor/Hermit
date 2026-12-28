"""Where updates come from, and which key they have to be signed with."""

import json
from dataclasses import dataclass
from pathlib import Path

from hermit import resources

#: This release does not contain a version of Hermit, but the signed list of all versions. Its
#: files are replaced for every new version, so that their addresses never change.
METADATA_TAG = "update-metadata"


@dataclass(frozen=True, slots=True)
class UpdateSource:
    """The repository on GitHub. All addresses begin with ``https``."""

    repository: str
    api: str
    web: str
    #: GitHub sends downloads to another host. No other host is ever asked for anything.
    hosts: frozenset[str]
    #: The first trusted list of keys. ``None`` if this build cannot verify any update.
    root: bytes | None = None
    #: An additional authority for the certificate of a server on this computer (tests only).
    authority: Path | None = None

    @classmethod
    def load(cls, directory: Path = resources.UPDATE) -> "UpdateSource":
        values = json.loads((directory / "source.json").read_text("utf-8"))
        root, authority = directory / "root.json", values.get("authority")
        return cls(
            values["repository"],
            values["api"],
            values["web"],
            frozenset(values["hosts"]),
            root.read_bytes() if root.is_file() else None,
            directory / authority if authority else None,
        )

    @property
    def releases_url(self) -> str:
        return f"{self.api}/repos/{self.repository}/releases"

    @property
    def metadata_url(self) -> str:
        return self.download_url(METADATA_TAG, "")

    def download_url(self, tag: str, file: str) -> str:
        return f"{self.web}/{self.repository}/releases/download/{tag}/{file}"
