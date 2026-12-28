"""Opens the profile in the background while the start animation is visible."""

import logging
import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal, Slot

from hermit.config.paths import AppPaths
from hermit.config.settings import Preferences
from hermit.core.errors import HermitError, ProfileInUseError
from hermit.models.network_profile import PUBLIC_PROFILE_ID
from hermit.ui import strings
from hermit.ui.appearance import Appearance
from hermit.ui.splash_screen import SplashScreen
from hermit.updates.first_start import FirstStart, UpdateInProgressError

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
    #: The start failed. Carries a message for the user, and whether the public profile could be
    #: opened instead. Hermit never does that without a question.
    failed = Signal(str, bool)
    #: This copy of Hermit is being replaced by a new version at the moment.
    is_updating = Signal(str)

    _opened = Signal()
    _open_failed = Signal(str, bool)
    _found_update = Signal(str)

    def __init__(self, paths: AppPaths, preferences: Preferences, *, debug: bool = False) -> None:
        super().__init__()
        self._paths, self._preferences, self._debug = paths, preferences, debug
        self._app: HermitApplication | None = None
        self._is_open = False
        self._is_closing = False
        self._has_failed = False
        #: The user wants to use another network, which needs a new process.
        self.restart_requested = False
        self.window: MainWindow | None = None
        self.splash: SplashScreen | None = None
        self._first_start = FirstStart(None)
        self._thread = threading.Thread(target=self._open, name="hermit-startup", daemon=True)
        queued = Qt.ConnectionType.QueuedConnection
        self._opened.connect(self._on_opened, queued)
        self._open_failed.connect(self._on_failed, queued)
        self._found_update.connect(self._on_found_update, queued)

    def begin(self) -> None:
        if self._preferences.startup_animation:
            self.splash = SplashScreen(grain=self._preferences.grain_enabled)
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
            self._first_start = self._begin_first_start()
            from hermit.application import HermitApplication
            from hermit.ui import main_window  # noqa: F401 - loaded here to save time later

            app = self._create_application(HermitApplication)
            app.open()
            self._app = app
            if not app.needs_profile:
                app.start()
        except UpdateInProgressError as exc:
            self._found_update.emit(exc.user_message)
        except HermitError as exc:
            log.error("Start failed: %s", type(exc).__name__)
            # If another Hermit is running, the other profile cannot be opened either.
            has_choice = self._uses_other_profile and not isinstance(exc, ProfileInUseError)
            self._open_failed.emit(exc.user_message, has_choice)
        except Exception:
            log.exception("Start failed")
            self._open_failed.emit(strings.UNEXPECTED_ERROR, self._uses_other_profile)
        else:
            self._opened.emit()

    @property
    def _uses_other_profile(self) -> bool:
        return self._preferences.active_profile != PUBLIC_PROFILE_ID

    @staticmethod
    def _begin_first_start() -> FirstStart:
        return FirstStart.begin()

    def _create_application(self, kind: "type[HermitApplication]") -> "HermitApplication":
        return kind(
            self._paths,
            debug=self._debug,
            log_to_file=True,
            went_back_at=self._first_start.went_back_at,
        )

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
            message = exc.user_message if known else strings.UNEXPECTED_ERROR
            self._on_failed(message, self._uses_other_profile)
            return
        if self.window is None or self.window.isVisible():
            return
        if splash is None:
            self.window.show()
            self.window.play_start_effect()
            self.window.show_pending_notices()
            self.completed.emit()
        elif splash.is_finished:
            splash.hand_over(self.window)

    def _create_window(self) -> None:
        from hermit.ui.main_window import MainWindow

        assert self._app is not None
        grain = self._app.preferences.grain_enabled
        self.window = MainWindow(self._app, Appearance(grain=grain), self._first_start)
        self.window.restart_requested.connect(self._on_restart_requested)
        self.window_created.emit(self.window)
        # The data are open and converted, the services run, and the window exists. A network
        # connection is not a part of it: that Tor is not available says nothing about Hermit.
        self._first_start.succeeded()

    @Slot()
    def _on_handed_over(self) -> None:
        self.splash = None
        if self.window is not None:
            self.window.show_pending_notices()
        self.completed.emit()

    @Slot()
    def _on_restart_requested(self) -> None:
        self.restart_requested = True

    @Slot(str, bool)
    def _on_failed(self, message: str, has_choice: bool) -> None:
        self._dismiss_splash()
        if self._first_start.is_watched:
            # The helper brings the previous version back, and that one explains it.
            self._first_start.failed(message)
            QCoreApplication.exit(1)
            return
        self.failed.emit(message, has_choice)

    @Slot(str)
    def _on_found_update(self, message: str) -> None:
        self._dismiss_splash()
        self.is_updating.emit(message)

    def _dismiss_splash(self) -> None:
        self._has_failed = True
        if self.splash is not None:
            self.splash.dismiss()
            self.splash = None
