"""Files bundled with the application."""

from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
ICONS = DIRECTORY / "icons"
STYLES = DIRECTORY / "styles"
PUBLIC_NODES = DIRECTORY / "network" / "public_nodes.json"
LOGO = DIRECTORY / "brand" / "logo.png"
SPLASH = DIRECTORY / "brand" / "splash"
APP_ICON = DIRECTORY / "brand" / "hermit.ico"
