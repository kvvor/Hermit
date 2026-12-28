"""Small JSON files that are replaced at once, so that nobody ever reads half of one."""

import json
import os
from pathlib import Path


def write_json(path: Path, values: object) -> None:
    temporary = path.with_name(f"{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(values, file, indent=1)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)
