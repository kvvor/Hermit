"""First launch: choose a name, create the identity, show the address."""

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from hermit.core.errors import HermitError
from hermit.models.profile import Profile
from hermit.ui import strings
from hermit.ui.appearance import Appearance
from hermit.ui.components.atmosphere import AtmosphereSurface
from hermit.ui.components.widgets import CopyAddressButton, LogoLabel, label, push_button
from hermit.ui.theme import COLORS
from hermit.utils.validation import MAX_NAME_LENGTH

_CENTER = Qt.AlignmentFlag.AlignHCenter
_WIDTH = 380


class OnboardingView(AtmosphereSurface):
    """Emits ``finished`` after the user has seen the new address."""

    finished = Signal()

    def __init__(self, appearance: Appearance, create_profile: Callable[[str], Profile]) -> None:
        super().__init__(appearance, COLORS.app, light_center=0.32)
        self._create_profile = create_profile
        self.pages = QStackedWidget()
        self.pages.addWidget(self._name_page())
        self.pages.addWidget(self._address_page())
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        layout.addWidget(LogoLabel(168), 0, _CENTER)
        layout.addSpacing(12)
        # Centred with stretches instead of an alignment. With an alignment Qt would measure
        # the wrapped texts at the width of the window and cut off the page.
        self.pages.setFixedWidth(_WIDTH)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.pages)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self.name_input.setFocus()

    def _name_page(self) -> QWidget:
        self.name_input = QLineEdit(placeholderText=strings.CHOOSE_NAME)
        self.name_input.setAccessibleName(strings.CHOOSE_NAME)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.returnPressed.connect(self._create)
        self.create_button = push_button(strings.CREATE_IDENTITY, "primary")
        self.create_button.setEnabled(False)
        self.create_button.clicked.connect(self._create)
        self.error = label(role="error", wrap=True)
        self.error.hide()
        self.name_input.textChanged.connect(self._on_name_changed)

        page, layout = _page()
        layout.addWidget(label(strings.WELCOME, "hero"), 0, _CENTER)
        layout.addSpacing(4)
        layout.addWidget(label(strings.TAGLINE, "secondary"), 0, _CENTER)
        layout.addSpacing(24)
        layout.addWidget(self.name_input)
        layout.addWidget(self.error)
        layout.addSpacing(8)
        layout.addWidget(self.create_button)
        layout.addSpacing(16)
        for text in (strings.IDENTITY_IS_LOCAL, strings.NAME_IS_PUBLIC):
            note = label(text, "small", wrap=True)
            note.setAlignment(_CENTER)
            layout.addWidget(note)
        layout.addStretch(1)
        return page

    def _address_page(self) -> QWidget:
        self.address_label = label(role="address", selectable=True)
        self.address_label.setAlignment(_CENTER)
        self.copy_button = CopyAddressButton()
        self.continue_button = push_button(strings.CONTINUE, "primary")
        self.continue_button.clicked.connect(self.finished)
        hint = label(strings.SHARE_ADDRESS, "small", wrap=True)
        hint.setAlignment(_CENTER)

        page, layout = _page()
        layout.addWidget(label(strings.YOUR_ADDRESS, "title"), 0, _CENTER)
        layout.addSpacing(16)
        layout.addWidget(self.address_label)
        layout.addSpacing(8)
        layout.addWidget(self.copy_button)
        layout.addSpacing(16)
        layout.addWidget(hint)
        layout.addSpacing(16)
        layout.addWidget(self.continue_button)
        layout.addStretch(1)
        return page

    def _on_name_changed(self, text: str) -> None:
        self.create_button.setEnabled(bool(text.strip()))
        self.error.hide()

    def _create(self) -> None:
        if not self.create_button.isEnabled():
            return
        self.create_button.setEnabled(False)  # A second click must not run this again.
        try:
            profile = self._create_profile(self.name_input.text())
        except HermitError as exc:
            self.error.setText(exc.user_message)
            self.error.show()
            self.create_button.setEnabled(True)
            return
        self.address_label.setText(profile.lxmf_address)
        self.copy_button.address = profile.lxmf_address
        self.pages.setCurrentIndex(1)
        self.continue_button.setFocus()
        self.play_effect()


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    return page, layout
