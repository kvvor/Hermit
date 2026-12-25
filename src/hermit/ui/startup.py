"""Opens the profile in the background while the start animation is visible."""

import logging
import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Signal, Slot

from hermit.config.paths import AppPaths
from hermit.config.start_preferences import StartPreferences
from hermit.core.errors import HermitError
from hermit.ui import strings
from hermit.ui.appearance import Appearance
from hermit.ui.splash_screen import SplashScreen

if TYPE_CHECKING:  # Both load Reticulum, which would delay the animation.
    from hermit.application import HermitApplication
    from hermit.ui.main_window import MainWindow

log = logging.getLogger(__name__)


class Startup(QObject):
    """Brings the profile, the animation and the main window together.

    A background thread loads the libraries, opens the profile and starts the services. Widgets
    are only created on the Qt thread. The window appears when it is ready and the animation has
    ended. It never waits for a network connection.
    """

    #: The main window exists, but is not visible yet.
    window_created = Signal(object)
    #: The main window is completely visible.
    completed = Signal()
    #: The start failed. Carries a message for the user.
    failed = Signal(str)

    _opened = Signal()
    _open_failed = Signal(str)

    def __init__(
        self, paths: AppPaths, preferences: StartPreferences, *, debug: bool = False
    ) -> None:
        super().__init__()
        self._paths, self._preferences, self._debug = paths, preferences, debug
        self._app: HermitApplication | None = None
        self._is_open = False
        self._is_closing = False
        self._has_failed = False
        self.window: MainWindow | None = None
        self.splash: SplashScreen | None = None
        self._thread = threading.Thread(target=self._open, name="hermit-startup", daemon=True)
        queued = Qt.ConnectionType.QueuedConnection
        self._opened.connect(self._on_opened, queued)
        self._open_failed.connect(self._on_failed, queued)

    def begin(self) -> None:
        if self._preferences.startup_animation:
            self.splash = SplashScreen(
                grain=self._preferences.grain_enabled,
                reduce_motion=self._preferences.reduce_motion,
            )
            queued = Qt.ConnectionType.QueuedConnection
            self.splash.still.connect(self._continue, queued)
            self.splash.finished.connect(self._continue, queued)
            self.splash.handed_over.connect(self._on_handed_over)
            self.splash.play()
        self._thread.start()

    def close(self) -> None:
        """Stop everything. The window is already hidden, so nobody waits for the network."""
        self._is_closing = True
        if self._thread.ident is not None:
            self._thread.join()
        if self._app is not None:
            self._app.close()

    # --- Background thread ------------------------------------------------------------------------

    def _open(self) -> None:
        try:
            from hermit.application import HermitApplication
            from hermit.ui import main_window  # noqa: F401 - loaded here to save time later

            app = self._create_application(HermitApplication)
            app.open()
            self._app = app
            if not app.needs_profile:
                app.start()
        except HermitError as exc:
            log.error("Start failed: %s", type(exc).__name__)
            self._open_failed.emit(exc.user_message)
        except Exception:
            log.exception("Start failed")
            self._open_failed.emit(strings.UNEXPECTED_ERROR)
        else:
            self._opened.emit()

    def _create_application(self, kind: "type[HermitApplication]") -> "HermitApplication":
        return kind(self._paths, debug=self._debug, log_to_file=True)

    # --- Qt thread --------------------------------------------------------------------------------

    @Slot()
    def _on_opened(self) -> None:
        self._is_open = True
        self._continue()

    @Slot()
    def _continue(self) -> None:
        """Do what is possible now: create the window, then show it."""
        if not self._is_open or self._is_closing or self._has_failed:
            return
        splash = self.splash
        try:
            if self.window is None:
                if splash is None:
                    self._create_window()
                elif splash.is_still:
                    splash.run_while_still(self._create_window)
        except Exception as exc:  # Otherwise the animation would wait for the window forever.
            log.exception("The main window could not be created")
            known = isinstance(exc, HermitError)
            self._on_failed(exc.user_message if known else strings.UNEXPECTED_ERROR)
            return
        if self.window is None or self.window.isVisible():
            return
        if splash is None:
            self.window.show()
            self.window.play_start_effect()
            self.completed.emit()
        elif splash.is_finished:
            splash.hand_over(self.window)

    def _create_window(self) -> None:
        from hermit.ui.main_window import MainWindow

        assert self._app is not None
        settings = self._app.settings.current
        self.window = MainWindow(
            self._app,
            Appearance(grain=settings.grain_enabled, reduce_motion=settings.reduce_motion),
        )
        self.window_created.emit(self.window)

    @Slot()
    def _on_handed_over(self) -> None:
        self.splash = None
        self.completed.emit()

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self._has_failed = True
        if self.splash is not None:
            self.splash.dismiss()
            self.splash = None
        self.failed.emit(message)
