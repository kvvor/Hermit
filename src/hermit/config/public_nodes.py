"""The bundled list of public Reticulum nodes.

The list only helps to fill in the TCP connection. Hermit never contacts a node by itself, and
every other address can be typed. Entries are third-party servers, not servers of Hermit.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from hermit import resources
from hermit.core.errors import ValidationError
from hermit.utils.text import MAX_NAME_LENGTH, clean_single_line
from hermit.utils.validation import validate_host, validate_port

log = logging.getLogger(__name__)

SUPPORTED_VERSION = 1
SUPPORTED_INTERFACE = "TCPClientInterface"


@dataclass(frozen=True, slots=True)
class PublicNode:
    id: str
    name: str
    host: str
    port: int
    operator: str
    #: Page of the operator that offers the node for public use.
    source: str


def load_public_nodes(file: Path = resources.PUBLIC_NODES) -> list[PublicNode]:
    """Return all valid entries. A damaged or missing file only leads to a shorter list."""
    try:
        document = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("The list of public nodes cannot be read: %s", type(exc).__name__)
        return []
    if not isinstance(document, dict) or document.get("version") != SUPPORTED_VERSION:
        log.warning("The list of public nodes has an unknown format")
        return []
    entries = document.get("nodes")
    nodes: list[PublicNode] = []
    for position, entry in enumerate(entries if isinstance(entries, list) else []):
        try:
            node = _parse(entry)
        except ValidationError as exc:
            log.warning("Public node %d is not valid: %s", position + 1, exc.user_message)
            continue
        if any(node.id == n.id or (node.host, node.port) == (n.host, n.port) for n in nodes):
            log.warning("Public node %d is listed twice", position + 1)
            continue
        nodes.append(node)
    return nodes


def _parse(entry: object) -> PublicNode:
    if not isinstance(entry, dict):
        raise ValidationError("The entry is no object.")
    texts = {}
    for name in ("id", "name", "host", "interface", "operator", "source"):
        value = entry.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f"The field “{name}” is missing.")
        texts[name] = value.strip()
    if texts.pop("interface") != SUPPORTED_INTERFACE:
        raise ValidationError("The interface type is not supported.")
    port = entry.get("port")
    if isinstance(port, bool) or not isinstance(port, int):
        raise ValidationError("The TCP port must be a number.")
    if urlsplit(texts["source"]).scheme != "https":
        raise ValidationError("The source is no web page.")
    texts["name"] = clean_single_line(texts["name"], MAX_NAME_LENGTH)
    texts["operator"] = clean_single_line(texts["operator"], MAX_NAME_LENGTH)
    texts["host"] = validate_host(texts["host"]).lower()
    return PublicNode(port=validate_port(port), **texts)
