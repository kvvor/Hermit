"""Design tokens. Every colour of the interface is defined here."""

from dataclasses import asdict, dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from hermit import resources


@dataclass(frozen=True, slots=True)
class Colors:
    # Surfaces, from the darkest to the most elevated
    app: str = "#080B09"
    sidebar: str = "#0B100D"
    chat: str = "#090D0B"
    surface: str = "#101A14"
    surface_secondary: str = "#131F18"
    surface_elevated: str = "#18271E"
    # Interaction
    hover: str = "#122219"
    selected: str = "#162D20"
    pressed: str = "#1C3828"
    # Messages
    bubble_out: str = "#173D29"
    bubble_in: str = "#121C16"
    #: Behind a quotation: a little lighter on dark surfaces, a little darker on own messages.
    quote: str = "#17271E"
    quote_out: str = "#112F20"
    quote_hover: str = "#1B3528"
    # Accents
    accent: str = "#65B88A"
    accent_bright: str = "#86D9A8"
    accent_muted: str = "#3E7857"
    accent_secondary: str = "#294D38"
    # Text
    text: str = "#E1EBE4"
    text_secondary: str = "#84988B"
    text_muted: str = "#728679"
    #: Small text on the outgoing bubble, where the secondary colour lacks contrast.
    text_on_bubble_out: str = "#A3BBAC"
    text_on_accent: str = "#080B09"
    # Borders
    border: str = "#203127"
    border_subtle: str = "#18251D"
    border_focus: str = "#538F6A"
    # Status
    connected: str = "#65B88A"
    connecting: str = "#C4A66A"
    disconnected: str = "#84988B"
    error: str = "#CF7777"
    #: The error colour on the outgoing bubble, lighter for the same reason.
    error_on_bubble_out: str = "#E59C9C"


COLORS = Colors()

#: Names of the members of a group. Similar in brightness, so that nobody stands out.
SENDER_TINTS = ("#86D9A8", "#C4A66A", "#8FB8D9", "#CF9F8A", "#B7A3D6", "#9CC7B8")


@dataclass(frozen=True, slots=True)
class SplashColors:
    """The start animation. It is darker than the interface, like the artwork of the logo."""

    background: str = "#000000"
    light: str = "#075632"
    glow: str = "#4DA477"
    signal: str = "#70C894"
    text: str = "#D5E5DC"


SPLASH = SplashColors()

SANS_FAMILIES = ("Inter", "Segoe UI Variable Text", "Segoe UI", "Noto Sans", "sans-serif")
MONO_FAMILIES = ("JetBrains Mono", "IBM Plex Mono", "Consolas", "DejaVu Sans Mono", "monospace")

MESSAGE_FONT_PX = 14
BASE_FONT_PX = 13


def color(value: str, alpha: int = 255) -> QColor:
    result = QColor(value)
    result.setAlpha(alpha)
    return result


def sans(size: int = BASE_FONT_PX, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(list(SANS_FAMILIES))
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def mono(size: int = 12) -> QFont:
    font = QFont()
    font.setFamilies(list(MONO_FAMILIES))
    font.setPixelSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def load_stylesheet() -> str:
    """Return the application style sheet with all ``@token`` placeholders filled in."""
    text = (resources.STYLES / "dark.qss").read_text(encoding="utf-8")
    tokens = asdict(COLORS) | {
        "sans_families": ", ".join(f'"{name}"' for name in SANS_FAMILIES),
        "mono_families": ", ".join(f'"{name}"' for name in MONO_FAMILIES),
        "icons": resources.ICONS.as_posix(),
    }
    # Longer names first, so that @text_muted is not read as @text.
    for name in sorted(tokens, key=len, reverse=True):
        text = text.replace(f"@{name}", tokens[name])
    return text


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # Also makes the title bar dark.
    app.setFont(sans())
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, value in (
        (roles.Window, COLORS.app),
        (roles.WindowText, COLORS.text),
        (roles.Base, COLORS.surface),
        (roles.AlternateBase, COLORS.surface_secondary),
        (roles.Text, COLORS.text),
        (roles.Button, COLORS.surface_secondary),
        (roles.ButtonText, COLORS.text),
        (roles.PlaceholderText, COLORS.text_muted),
        (roles.Highlight, COLORS.accent_muted),
        (roles.HighlightedText, COLORS.text),
        (roles.ToolTipBase, COLORS.surface_elevated),
        (roles.ToolTipText, COLORS.text),
    ):
        palette.setColor(role, QColor(value))
    app.setPalette(palette)
    app.setStyleSheet(load_stylesheet())
