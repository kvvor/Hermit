"""Files bundled with the application."""

from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
ICONS = DIRECTORY / "icons"
STYLES = DIRECTORY / "styles"
PUBLIC_NODES = DIRECTORY / "network" / "public_nodes.json"
#: Version, source and checksums of the distributed Tor program.
TOR_BUNDLE = DIRECTORY / "tor_bundle.json"
LOGO = DIRECTORY / "brand" / "logo.png"
SPLASH = DIRECTORY / "brand" / "splash"
APP_ICON = DIRECTORY / "brand" / "hermit.ico"
#: The source of updates and the first trusted list of keys.
UPDATE = DIRECTORY / "update"
