"""The window that shows the start animation."""

from collections.abc import Callable

from PySide6.QtCore import QElapsedTimer, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QCursor,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QScreen,
)
from PySide6.QtWidgets import QWidget

from hermit.ui import strings, theme
from hermit.ui.animations import startup_animation as timeline
from hermit.ui.animations.startup_animation import StartupAnimation, smooth
from hermit.ui.theme import COLORS

SIZE = QSize(640, 420)
#: The window itself fades in at the beginning, because a black area should not just pop up.
_WINDOW_FADE_IN_MS = 160
#: Used with reduced motion and after skipping, instead of the sequence.
_SHORT_FADE_MS = 220
#: After this time without a result the user is told that Hermit is still starting.
_STATUS_AFTER_MS = 900


class SplashScreen(QWidget):
    """Plays once and then waits, without any running timer, until the main window is ready.

    The owner calls :meth:`play`, and at the end :meth:`hand_over` or :meth:`dismiss`. It decides
    about everything else. This window knows nothing about the state of the application.
    """

    #: Nothing moves right now. Short work on the Qt thread is not noticed.
    still = Signal()
    #: The sequence has ended or was skipped. The main window may appear.
    finished = Signal()
    #: The main window is completely visible and this window is gone.
    handed_over = Signal()

    def __init__(self, *, grain: bool = True, reduce_motion: bool = False) -> None:
        super().__init__(None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(strings.STARTING)
        self.setAccessibleName(strings.STARTING)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._place(QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen())
        self._grain = grain
        self._picture: StartupAnimation | None = None

        self._timeline = QVariantAnimation(self, startValue=0.0, endValue=float(timeline.INTRO_MS))
        self._timeline.setDuration(timeline.INTRO_MS)
        self._timeline.valueChanged.connect(self._on_time)
        self._timeline.finished.connect(self._finish)
        self._was_still = False
        #: Opacity of the final picture above the current one, for the short fade.
        self._short = QVariantAnimation(self, startValue=0.0, endValue=1.0)
        self._short.setDuration(_SHORT_FADE_MS)
        self._short.valueChanged.connect(self.update)
        self._uses_short_fade = reduce_motion
        self._is_finished = False
        self._handing_over = False
        self._show_status = False
        self._status_timer = QTimer(self, singleShot=True, interval=_STATUS_AFTER_MS)
        self._status_timer.timeout.connect(self._on_status_due)
        self._started = False

    # --- Control ----------------------------------------------------------------------------------

    def play(self) -> None:
        """Show the window. The time starts to run with the first picture."""
        self._prepare()
        self.setWindowOpacity(0.0)  # Nothing is visible before the first picture is painted.
        self.show()
        self.activateWindow()

    def skip(self) -> None:
        """Go to the end. The application continues to start as before."""
        if self._is_finished or not self._started:
            return
        self._timeline.stop()
        self.setWindowOpacity(1.0)
        self._finish()

    @property
    def is_finished(self) -> bool:
        return self._is_finished

    @property
    def is_still(self) -> bool:
        """True while the picture does not move."""
        first, last = timeline.STILL
        return self._is_finished or first <= self._timeline.currentTime() < last

    @property
    def is_animating(self) -> bool:
        running = QVariantAnimation.State.Running
        return running in (self._timeline.state(), self._short.state())

    def run_while_still(self, work: Callable[[], None]) -> None:
        """Run short work on the Qt thread. The sequence continues where it would be by now."""
        playing = self._timeline.state() == QVariantAnimation.State.Running
        clock = QElapsedTimer()
        clock.start()
        if playing:
            self._timeline.pause()
        work()
        if playing:
            # On a slow computer the picture simply rests longer, so no part is missing.
            now = self._timeline.currentTime() + clock.elapsed()
            self._timeline.setCurrentTime(min(now, timeline.STILL[1]))
            self._timeline.resume()

    def hand_over(self, window: QWidget) -> None:
        """Fade to ``window``. It is painted invisibly first, so nothing flashes."""
        if self._handing_over:
            return
        self._handing_over = True
        self._status_timer.stop()
        window.setWindowOpacity(0.0)
        window.show()
        self._center(window)
        if self.windowHandle() is not None:
            # Stay above the new window without staying above other programs.
            self.windowHandle().setTransientParent(window.windowHandle())
        window.raise_()
        window.activateWindow()
        self._target = window
        self._fade = QVariantAnimation(self, startValue=0.0, endValue=1.0)
        self._fade.setDuration(timeline.FADE_OUT_MS)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._on_handed_over)
        QTimer.singleShot(0, self._fade.start)  # After the first paint of the new window.

    def dismiss(self) -> None:
        """Close at once, because an error has to be shown."""
        self._timeline.stop()
        self._short.stop()
        self._status_timer.stop()
        self._handing_over = True
        self.close()

    # --- Internal ---------------------------------------------------------------------------------

    def _place(self, screen: QScreen) -> None:
        area = screen.availableGeometry()
        size = SIZE
        if size.width() > area.width() * 0.9 or size.height() > area.height() * 0.9:
            size = SIZE.scaled(area.size() * 0.9, Qt.AspectRatioMode.KeepAspectRatio)
        self.setFixedSize(size)
        self.setScreen(screen)
        self.move(
            area.x() + (area.width() - size.width()) // 2,
            area.y() + (area.height() - size.height()) // 2,
        )

    def _center(self, window: QWidget) -> None:
        area = self.screen().availableGeometry()
        frame = window.frameGeometry()
        frame.moveCenter(self.frameGeometry().center())
        # On a small screen the title bar has to stay reachable.
        window.move(max(area.x(), frame.x()), max(area.y(), frame.y()))

    def _prepare(self) -> StartupAnimation:
        """Create the layers for the scale of the screen. They are kept for all pictures."""
        ratio = self.devicePixelRatioF()
        if self._picture is None or self._picture.ratio != ratio:
            self._picture = StartupAnimation(self.size(), ratio, grain=self._grain)
        return self._picture

    def _on_time(self, _value: float) -> None:
        ms = self._timeline.currentTime()
        if ms <= _WINDOW_FADE_IN_MS + 50:
            self.setWindowOpacity(smooth(ms / _WINDOW_FADE_IN_MS))
        if not self._was_still and self.is_still:
            self._was_still = True
            self.still.emit()
        self.update()

    def _finish(self) -> None:
        if self._is_finished:
            return
        self._is_finished = True
        self._status_timer.start()
        self.still.emit()
        self.finished.emit()
        if not self._uses_short_fade and self._timeline.currentTime() < timeline.INTRO_MS:
            self._short.start()  # Skipped. The main window may need some more time.
        self.update()

    def _on_status_due(self) -> None:
        self._show_status = True
        self.update()

    def _on_fade(self, value: float) -> None:
        # The new window becomes solid behind this one, so the desktop never shines through.
        self._target.setWindowOpacity(smooth(value / 0.55))
        self.setWindowOpacity(1 - smooth((value - 0.4) / 0.6))

    def _on_handed_over(self) -> None:
        self._target.setWindowOpacity(1.0)
        self.close()
        self.handed_over.emit()

    # --- Events -----------------------------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        picture = self._prepare()
        painter = QPainter(self)
        painter.save()
        painter.scale(1 / picture.ratio, 1 / picture.ratio)  # The picture uses device pixels.
        if self._uses_short_fade:
            painter.fillRect(picture.area, QColor(theme.SPLASH.background))
        else:
            picture.paint(painter, self._timeline.currentTime())
        if self._short.state() != QVariantAnimation.State.Stopped or self._short.currentTime():
            painter.setOpacity(smooth(float(self._short.currentValue())))
            painter.drawPixmap(0, 0, picture.complete_picture())
        painter.restore()
        if self._show_status:
            painter.setFont(theme.sans(12))
            painter.setPen(QColor(COLORS.text_secondary))
            area = self.rect().adjusted(0, round(self.height() * 0.89), 0, 0)
            painter.drawText(area, Qt.AlignmentFlag.AlignHCenter, strings.STILL_STARTING)
        painter.end()
        if not self._started:
            self._started = True
            QTimer.singleShot(0, self._start_time)

    def _start_time(self) -> None:
        if self._uses_short_fade:
            self.setWindowOpacity(1.0)
            self._short.finished.connect(self._finish)
            self._short.start()
        else:
            self._timeline.start()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.skip()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.skip()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._handing_over:
            super().closeEvent(event)
        else:  # Alt+F4. The application is still starting, so this only ends the animation.
            event.ignore()
            self.skip()
