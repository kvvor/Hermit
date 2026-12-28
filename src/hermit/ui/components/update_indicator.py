"""The new version in the sidebar."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QGridLayout, QPushButton

from hermit.models.update import UpdateState, UpdateStatus
from hermit.ui import icons, strings
from hermit.ui.components.forms import Notice
from hermit.ui.components.widgets import ElidedLabel, label, push_button, set_style_property
from hermit.ui.theme import COLORS

_ICONS = {UpdateState.READY: "restart", UpdateState.FAILED: "warning"}
_SIZE = QSize(18, 18)


class UpdateIndicator(QPushButton):
    """A button with two lines. It stays until the update is installed or skipped."""

    def __init__(self) -> None:
        super().__init__(objectName="update")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._icon = label()
        self.headline = ElidedLabel(role="strong")
        self.detail = ElidedLabel(role="small")
        layout = QGridLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(1)
        layout.addWidget(self._icon, 0, 0, 2, 1)
        layout.addWidget(self.headline, 0, 1)
        layout.addWidget(self.detail, 1, 1)
        layout.setColumnStretch(1, 1)
        for part in (self._icon, self.headline, self.detail):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.layout().minimumSize()

    def set_status(self, status: UpdateStatus, *, notify: bool) -> None:
        """``notify`` is the preference of the user. It does not hide what they have started."""
        is_only_known = status.state in (
            UpdateState.IDLE,
            UpdateState.CHECKING,
            UpdateState.AVAILABLE,
        )
        if status.release is None or status.obstacle is not None or (is_only_known and not notify):
            self.hide()
            return
        headline = strings.update_headline(status)
        detail = strings.VERSION.format(version=status.release.version)
        if status.state is UpdateState.DOWNLOADING:
            detail = f"{strings.percent(status.progress)} %"
            if status.waits_for_tor:
                detail = strings.WAITS_FOR_TOR
        self.headline.setText(headline)
        self.detail.setText(detail)
        self.setAccessibleName(f"{headline}. {detail}")
        is_quiet = status.is_postponed and (is_only_known or status.state is UpdateState.READY)
        set_style_property(self, "quiet", is_quiet)
        tint = COLORS.text_secondary if is_quiet else COLORS.accent_bright
        if status.state is UpdateState.FAILED:
            tint = COLORS.connecting
        icon = icons.icon(_ICONS.get(status.state, "update"), 18, tint)
        self._icon.setPixmap(icon.pixmap(_SIZE, self.devicePixelRatioF()))
        self.show()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):  # Only the space bar is built in.
            self.click()
            return
        super().keyPressEvent(event)


class UpdateNotice(Notice):
    """Says once that Hermit contacts GitHub. It does not do that by itself before the answer."""

    def __init__(self) -> None:
        self.settings_button = push_button(strings.UPDATE_SETTINGS, "link")
        self.accept_button = push_button(strings.OK, "link")
        super().__init__(self.settings_button, self.accept_button)
