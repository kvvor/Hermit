"""Modal dialogs. All of them are opened with ``open()``, so the event loop keeps running."""

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from hermit.core.errors import HermitError, InvalidAddressError
from hermit.ui import strings
from hermit.ui.components.widgets import label, push_button, set_style_property
from hermit.utils.validation import MAX_NAME_LENGTH, normalize_address


class BaseDialog(QDialog):
    """A modal dialog with a heading. Buttons are added last."""

    def __init__(self, parent: QWidget | None, title: str, width: int = 420) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFixedWidth(width)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(24, 20, 24, 20)
        self.body.setSpacing(6)
        self.heading = label(title, "title", wrap=True)
        self.body.addWidget(self.heading)
        self.body.addSpacing(10)

    def fit_height(self) -> None:
        """Make room for everything.

        Qt calculates the height for the width that the texts would like to have. The width is
        fixed, so texts need more lines than that, and widgets would overlap.
        """
        self.body.activate()
        self.resize(self.width(), self.body.totalHeightForWidth(self.width()))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.body.hasHeightForWidth():
            self.fit_height()

    def add_buttons(self, confirm: QPushButton, *others: QPushButton) -> None:
        self.confirm_button = confirm
        self.cancel_button = push_button(strings.CANCEL)
        self.cancel_button.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        for button in (self.cancel_button, *others, confirm):
            row.addWidget(button)
        self.body.addSpacing(12)
        self.body.addLayout(row)


class ContactDialog(BaseDialog):
    """Adds or renames a contact.

    ``save`` receives the name and the address text. If it raises a :class:`HermitError`, the
    message is shown and the dialog stays open. ``saved`` carries the canonical address.
    """

    saved = Signal(str)

    def __init__(
        self,
        parent: QWidget | None,
        save: Callable[[str, str], object],
        *,
        title: str = strings.ADD_CONTACT,
        confirm: str = strings.ADD,
        name: str = "",
        address: str = "",
    ) -> None:
        super().__init__(parent, title)
        self._save = save
        self.name_input = QLineEdit(name, placeholderText=strings.CONTACT_NAME_HINT)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.address_input = QLineEdit(address, placeholderText=strings.LXMF_ADDRESS_HINT)
        self.address_input.setProperty("role", "mono")
        # An existing address identifies the conversation, so it cannot be edited.
        self.address_input.setReadOnly(bool(address))
        self.error = label(role="error", wrap=True)
        self.error.hide()
        for text, field in (
            (strings.CONTACT_NAME, self.name_input),
            (strings.LXMF_ADDRESS, self.address_input),
        ):
            caption = QLabel(text)
            caption.setProperty("role", "field")
            caption.setBuddy(field)
            field.setAccessibleName(text)
            field.textChanged.connect(self._on_edited)
            field.returnPressed.connect(self._submit)
            self.body.addWidget(caption)
            self.body.addWidget(field)
            self.body.addSpacing(6)
        self.body.addWidget(self.error)
        button = push_button(confirm, "primary")
        button.clicked.connect(self._submit)
        self.add_buttons(button)
        self._on_edited()
        self.name_input.setFocus()
        self.name_input.selectAll()

    def _on_edited(self) -> None:
        self.error.hide()
        set_style_property(self.address_input, "invalid", False)
        self.confirm_button.setEnabled(
            bool(self.name_input.text().strip() and self.address_input.text().strip())
        )

    def _submit(self) -> None:
        if not self.confirm_button.isEnabled():
            return
        try:
            self._save(self.name_input.text(), self.address_input.text())
        except HermitError as exc:
            self.error.setText(exc.user_message)
            self.error.show()
            if isinstance(exc, InvalidAddressError):
                set_style_property(self.address_input, "invalid", True)
                self.address_input.setFocus()
            return
        self.saved.emit(normalize_address(self.address_input.text()))
        self.accept()


class ConfirmDialog(BaseDialog):
    """Asks before something that cannot simply be undone. Cancel has the focus."""

    #: Carries the state of the optional checkbox.
    confirmed = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        text: str,
        confirm: str,
        *,
        option: str = "",
        dangerous: bool = True,
    ) -> None:
        super().__init__(parent, title)
        self.body.addWidget(label(text, "secondary", wrap=True))
        self.option = QCheckBox(option)
        if option:
            self.body.addSpacing(8)
            self.body.addWidget(self.option)
        button = push_button(confirm, "danger" if dangerous else "primary")
        button.clicked.connect(self._confirm)
        self.add_buttons(button)
        self.cancel_button.setFocus()

    def _confirm(self) -> None:
        self.confirmed.emit(self.option.isChecked())
        self.accept()


def show_error(parent: QWidget | None, title: str, text: str) -> None:
    """Show an error and wait. Used before the main window exists and for failed actions."""
    _error_box(parent, title, text).exec()


def ask_after_error(title: str, text: str, question: str, action: str) -> bool:
    """Show an error that has one way out. Return whether the user has chosen it."""
    box = _error_box(None, title, text)
    box.setInformativeText(question)
    close = box.addButton(strings.QUIT, QMessageBox.ButtonRole.RejectRole)
    chosen = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(close)
    box.setEscapeButton(close)
    box.exec()
    return box.clickedButton() is chosen


def show_for_a_moment(title: str, text: str, milliseconds: int) -> None:
    """Show a message that closes by itself."""
    box = _error_box(None, title, text)
    box.setIcon(QMessageBox.Icon.Information)
    QTimer.singleShot(milliseconds, box, box.accept)
    box.exec()


def _error_box(parent: QWidget | None, title: str, text: str) -> QMessageBox:
    box = QMessageBox(QMessageBox.Icon.Critical, title, text, parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return box
