"""Layout helpers and input fields for settings pages and dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from hermit.ui import icons, strings
from hermit.ui.components.widgets import label, line, set_style_property


def new_page(title: str) -> tuple[QWidget, QVBoxLayout]:
    """Return an empty settings page and its layout."""
    page = QWidget(objectName="transparent")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(20, 24, 28, 24)
    layout.setSpacing(6)
    layout.addWidget(label(title, "title"))
    layout.addSpacing(12)
    return page, layout


def scrollable(content: QWidget | None = None) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.viewport().setAutoFillBackground(False)
    if content is not None:
        area.setWidget(content)
    return area


def caption(text: str, buddy: QWidget | None = None) -> QLabel:
    """The small label above a field. It also names the field for screen readers."""
    result = label(text, "field")
    if buddy is not None:
        result.setBuddy(buddy)
        buddy.setAccessibleName(text)
    return result


def row(*widgets: QWidget, stretch_first: bool = False) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for position, widget in enumerate(widgets):
        layout.addWidget(widget, 1 if stretch_first and position == 0 else 0)
    if not stretch_first:
        layout.addStretch(1)
    return layout


def field(text: str, widget: QWidget, *more: QWidget) -> QVBoxLayout:
    """A caption with the field below it, and optionally buttons beside the field."""
    layout = QVBoxLayout()
    layout.setSpacing(4)
    layout.addWidget(caption(text, widget))
    layout.addLayout(row(widget, *more, stretch_first=True))
    return layout


def show_result(note: QLabel, text: str, *, ok: bool) -> None:
    set_style_property(note, "role", "success" if ok else "error")
    note.setText(text)


class Section(QWidget):
    """A group of controls that is shown or hidden as a whole."""

    def __init__(self, title: str = "") -> None:
        super().__init__()
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(6)
        if title:
            self.body.addWidget(label(title, "section"))


def divided(title: str) -> Section:
    """A section with a line above its title."""
    section = Section()
    section.body.addSpacing(8)
    section.body.addWidget(line())
    section.body.addSpacing(4)
    section.body.addWidget(label(title, "section"))
    return section


class Notice(QFrame):
    """A framed text with buttons below it, for something the user should decide."""

    def __init__(self, *buttons: QPushButton) -> None:
        super().__init__(objectName="banner")
        self.text = label(role="small", wrap=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        layout.addWidget(self.text)
        if buttons:
            actions = QHBoxLayout()
            actions.setSpacing(8)
            actions.addStretch(1)
            for button in buttons:
                actions.addWidget(button)
            layout.addLayout(actions)


class ComboBox(QComboBox):
    """A drop-down list that does not change while the page is scrolled with the wheel."""

    def __init__(self) -> None:
        super().__init__()
        view = QListView()  # The default view ignores most of the style sheet.
        self.setView(view)
        self.setMaxVisibleItems(10)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class PasswordInput(QLineEdit):
    """Hides the text until the user wants to see it."""

    def __init__(self, placeholder: str = "") -> None:
        super().__init__(placeholderText=placeholder)
        # Keeps the text out of the clipboard history, spell checkers and the like.
        self.setInputMethodHints(
            Qt.InputMethodHint.ImhHiddenText
            | Qt.InputMethodHint.ImhSensitiveData
            | Qt.InputMethodHint.ImhNoPredictiveText
        )
        self.reveal = self.addAction(icons.icon("eye"), QLineEdit.ActionPosition.TrailingPosition)
        self.reveal.triggered.connect(lambda: self.set_revealed(not self.is_revealed))
        self.set_revealed(False)

    @property
    def is_revealed(self) -> bool:
        return self.echoMode() is QLineEdit.EchoMode.Normal

    def set_revealed(self, revealed: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if revealed else QLineEdit.EchoMode.Password
        self.setEchoMode(mode)
        self.reveal.setIcon(icons.icon("eye-off" if revealed else "eye"))
        text = strings.HIDE_PASSWORD if revealed else strings.SHOW_PASSWORD
        self.reveal.setText(text)
        self.reveal.setToolTip(text)


class ChoiceGroup(QWidget):
    """Radio buttons with an explanation below each of them."""

    def __init__(self, choices: list[tuple[object, str, str]]) -> None:
        super().__init__()
        self.group = QButtonGroup(self)
        self.buttons: dict[object, QRadioButton] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for value, text, explanation in choices:
            button = QRadioButton(text)
            button.setAccessibleDescription(explanation)
            hint = label(explanation, "small", wrap=True)
            hint.setContentsMargins(26, 0, 0, 6)
            hint.setBuddy(button)
            self.buttons[value] = button
            self.group.addButton(button)
            layout.addWidget(button)
            layout.addWidget(hint)

    @property
    def value(self) -> object:
        return next((value for value, b in self.buttons.items() if b.isChecked()), None)

    def select(self, value: object) -> None:
        self.buttons[value].setChecked(True)
