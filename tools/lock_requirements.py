"""Write requirements-lock.txt with the packages of this environment, for Windows and Python 3.12.

    python tools/lock_requirements.py

Every package gets its exact version and the SHA-256 that PyPI names for its wheel. With
``pip install --require-hashes`` nothing else is installed later, also if PyPI or an account of a
developer was attacked in the meantime. Test the new versions before you commit the file.
"""

import json
import sys
import urllib.request
from importlib.metadata import distributions
from pathlib import Path

from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

TARGET = Path(__file__).resolve().parents[1] / "requirements-lock.txt"
HEADER = """\
# The tested packages for Windows and Python 3.12, written by tools/lock_requirements.py.
# pip install --require-hashes --only-binary :all: -r requirements-lock.txt
# pip install --no-deps --no-build-isolation -e .
"""


def hashes(name: str, version: str) -> list[str]:
    """The checksums of the wheels that this Python can install."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as page:
        files = json.load(page)["urls"]
    usable = set(sys_tags())
    found = [
        file["digests"]["sha256"]
        for file in files
        if file["packagetype"] == "bdist_wheel"
        and usable & parse_wheel_filename(file["filename"])[3]
    ]
    if not found:
        raise SystemExit(f"{name} {version} has no wheel for this Python.")
    return sorted(found)


def main() -> None:
    packages = {
        canonicalize_name(entry.name): entry.version
        for entry in distributions()
        if canonicalize_name(entry.name) not in ("hermit-messenger", "pip")
    }
    lines = [HEADER]
    for name, version in sorted(packages.items()):
        values = "".join(f" \\\n    --hash=sha256:{value}" for value in hashes(name, version))
        lines.append(f"{name}=={version}{values}\n")
    TARGET.write_text("".join(lines), "utf-8", newline="\n")
    print(f"{len(packages)} packages")


if __name__ == "__main__":
    sys.exit(main())
