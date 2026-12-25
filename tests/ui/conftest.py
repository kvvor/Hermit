"""The complete window with real services, a real database and a fake network."""

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QDialog, QMainWindow, QWidget

from fakes import OfflineApplication
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.ui import theme
from hermit.ui.appearance import Appearance
from hermit.ui.main_window import MainWindow
from hermit.ui.splash_screen import SplashScreen


@pytest.fixture(scope="session")
def qapp(qapp):
    theme.apply_theme(qapp)
    return qapp


class _WindowWatcher(QObject):
    """Records widgets that appear as separate windows although they should not."""

    def __init__(self) -> None:
        super().__init__()
        self.unexpected: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and watched.windowType() is not Qt.WindowType.Popup  # Drop-down lists and menus.
            and not isinstance(watched, QMainWindow | QDialog | SplashScreen)
        ):
            self.unexpected.append(f"{type(watched).__name__} {watched.objectName()}")
        return False


@pytest.fixture(autouse=True)
def no_stray_windows(qapp):
    """A child widget that is shown before it has a parent flashes up and takes the focus."""
    watcher = _WindowWatcher()
    qapp.installEventFilter(watcher)
    yield
    qapp.removeEventFilter(watcher)
    assert watcher.unexpected == []


@pytest.fixture
def new_app(tmp_path, qapp):
    """An application without a profile, as on the first launch."""
    app = OfflineApplication(AppPaths.resolve(tmp_path / "profile"))
    app.open()
    yield app
    app.close()


@pytest.fixture
def app(new_app):
    new_app.create_profile("Me")
    return new_app


@pytest.fixture
def show(qtbot):
    # As in the real application, a window stays alive after it was closed.
    windows = []

    def show(app: HermitApplication) -> MainWindow:
        window = MainWindow(app, Appearance())
        windows.append(window)
        qtbot.addWidget(window)
        window.show()
        window.activateWindow()
        qtbot.waitUntil(window.isActiveWindow)
        return window

    yield show
    windows.clear()


@pytest.fixture
def window(app, show):
    return show(app)
