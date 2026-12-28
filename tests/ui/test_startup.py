"""The start animation: its pictures, its window, and how it works together with the start."""

import sqlite3
import subprocess
import sys
import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QCheckBox

from fakes import OfflineApplication
from hermit import resources
from hermit.config.paths import AppPaths
from hermit.config.settings import Preferences
from hermit.config.start_preferences import read_preferences
from hermit.core.errors import ProfileInUseError, StorageError
from hermit.core.profile_service import ProfileService
from hermit.restart import restart_command
from hermit.ui import strings
from hermit.ui.animations import startup_animation as timeline
from hermit.ui.animations.startup_animation import StartupAnimation
from hermit.ui.settings_dialog import APPEARANCE
from hermit.ui.splash_screen import SplashScreen
from hermit.ui.startup import Startup

SIZE = QSize(640, 420)
BLACK = 16  # The light in the background is darker than this.

# --- Pictures ---------------------------------------------------------------------------------


class Pictures:
    """Paints moments of the animation without grain, so that they can be compared."""

    def __init__(self, ratio: float = 1.0) -> None:
        self.animation = StartupAnimation(SIZE, ratio, grain=False)
        self.width, self.height = self.animation.area.width(), self.animation.area.height()

    def at(self, ms: float) -> bytes:
        image = QImage(self.animation.area.size(), QImage.Format.Format_RGB32)
        painter = QPainter(image)
        self.animation.paint(painter, ms)
        painter.end()
        return bytes(image.constBits())

    def brightness(self, picture: bytes, x: int, y: int) -> int:
        offset = 4 * (y * self.width + x)
        return max(picture[offset : offset + 3])

    def columns(self, picture: bytes, rows: range, limit: int = BLACK) -> list[int]:
        """The columns in which something is visible in one of the rows."""
        return [
            x
            for x in range(self.width)
            if any(self.brightness(picture, x, y) > limit for y in rows)
        ]


@pytest.fixture(scope="module")
def pictures(qapp):
    return Pictures()


def test_animation_starts_black_and_shows_no_logo_in_the_first_phase(pictures):
    assert max(pictures.at(0)[0::4] + pictures.at(0)[1::4]) == 0
    assert pictures.columns(pictures.at(300), range(0, 420, 3)) == []


@pytest.mark.parametrize("ratio", [1.0, 1.25, 1.5, 2.0])
def test_final_picture_is_the_original_logo(qapp, ratio):
    pictures = Pictures(ratio)
    animation = pictures.animation
    result = QImage(
        pictures.at(timeline.INTRO_MS), pictures.width, pictures.height, QImage.Format.Format_RGB32
    )
    original = QImage(str(resources.SPLASH / "logo.png")).convertToFormat(
        QImage.Format.Format_ARGB32_Premultiplied
    )
    size = animation._size
    assert abs(size.width() / size.height() - original.width() / original.height()) < 0.01
    expected = original.scaled(
        size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    ).convertToFormat(QImage.Format.Format_RGB32)
    shown = result.copy(QRect(animation._left, animation._top, size.width(), size.height()))
    differences = [
        abs(a - b)
        for a, b in zip(bytes(shown.constBits()), bytes(expected.constBits()), strict=True)
    ]
    # Only the faint light behind the logo is added.
    assert max(differences) <= BLACK
    visible = [
        difference
        for difference, value in zip(differences, bytes(expected.constBits()), strict=True)
        if value > 60 and value != 255
    ]
    assert max(visible) <= 3


def test_bundled_section_is_an_unchanged_part_of_the_original(qapp):
    artwork = resources.DIRECTORY.parents[2] / "logo_Hermit.png"
    if not artwork.exists():
        pytest.skip("The original artwork is not part of this copy")
    section = QImage(str(resources.SPLASH / "logo.png")).convertToFormat(QImage.Format.Format_RGB32)
    original = QImage(str(artwork)).convertToFormat(QImage.Format.Format_RGB32)
    assert original.copy(QRect(122, 264, section.width(), section.height())) == section


def test_logo_fills_about_half_of_the_width(pictures):
    columns = pictures.columns(pictures.at(timeline.INTRO_MS), range(60, 310), limit=40)
    assert 0.45 <= (columns[-1] - columns[0]) / pictures.width <= 0.55


def test_figures_approach_from_both_sides_and_stay_mirrored(pictures):
    hoods = range(66, 95)
    distances = []
    for ms in (560, 640, 800):
        columns = pictures.columns(pictures.at(ms), hoods, limit=30)
        assert abs(columns[0] + columns[-1] - (pictures.width - 1)) <= 2
        distances.append(columns[-1] - columns[0])
    assert distances[0] > distances[1] >= distances[2]


def test_ribbons_are_hidden_until_the_figures_have_arrived(pictures):
    rows = range(170, 217)
    middle = set(range(275, 365))
    assert not middle & set(pictures.columns(pictures.at(800), rows))
    halfway = middle & set(pictures.columns(pictures.at(1150), rows, limit=30))
    assert halfway
    assert not halfway & set(range(310, 330))  # The ends have not met yet.
    assert middle <= set(pictures.columns(pictures.at(1400), rows, limit=30))


def test_faces_stay_black(pictures):
    """The face of each hermit, a little inside of its outline."""
    left = pictures.animation._left
    scale = pictures.animation._size.width() / 1010
    for ms in (650, 800, 1300, 1420, 1450, 1850, 2300):
        picture = pictures.at(ms)
        for x, y in ((470, 430), (485, 410), (784, 430), (769, 410)):
            column = round(left + (x - 122) * scale)
            row = round(pictures.animation._top + (y - 264) * scale)
            assert pictures.brightness(picture, column, row) <= 2


def test_signal_stays_on_the_ribbon_and_travels_from_left_to_right(pictures):
    animation = pictures.animation
    ribbon = animation._over
    resting, centers = pictures.at(timeline.STILL[0]), []
    for ms in (1770, 1850, 1930):
        picture, changed = pictures.at(ms), []
        for offset in range(0, len(picture), 4):
            if max(abs(picture[offset + c] - resting[offset + c]) for c in range(3)) > 4:
                y, x = divmod(offset // 4, pictures.width)
                point = x - animation._left, y - animation._top
                assert ribbon.pixelColor(*point).alpha() > 0
                changed.append(x)
        centers.append(sum(changed) / len(changed))
    assert centers == sorted(centers)
    assert centers[0] < pictures.width / 2 < centers[-1]


def test_picture_rests_where_the_window_may_be_created(pictures):
    first, last = timeline.STILL
    assert pictures.at(first) == pictures.at((first + last) / 2) == pictures.at(last)
    assert pictures.at(timeline.INTRO_MS) == pictures.at(timeline.INTRO_MS + 500)


def test_title_is_centered_below_the_logo(pictures):
    columns = pictures.columns(pictures.at(timeline.INTRO_MS), range(325, 370), limit=60)
    assert abs((columns[0] + columns[-1]) / 2 - (pictures.width - 1) / 2) <= 1
    assert pictures.columns(pictures.at(timeline.TITLE[0]), range(325, 370), limit=60) == []


# --- Preferences ------------------------------------------------------------------------------


def test_start_preferences_are_read_from_a_closed_and_from_an_open_profile(tmp_path, qapp):
    paths = AppPaths(tmp_path / "Профиль #1 %20")
    assert read_preferences(paths) == Preferences()
    app = OfflineApplication(paths)
    app.open()
    app.update_preferences(startup_animation=False, grain_enabled=False)
    expected = Preferences(startup_animation=False, grain_enabled=False)
    assert read_preferences(paths) == expected
    app.close()
    assert read_preferences(paths) == expected


def test_stored_value_of_the_removed_option_has_no_effect(paths, begin, qtbot):
    """Hermit 0.1.0 stored reduce_motion, which replaced the animation with a short fade."""
    with sqlite3.connect(paths.database_file) as raw:
        raw.execute("INSERT INTO settings (key, value) VALUES ('reduce_motion', '1')")
    raw.close()
    preferences = read_preferences(paths)
    assert preferences == Preferences()
    startup = begin(paths, preferences)
    qtbot.waitUntil(lambda: startup.splash._timeline.currentTime() > 300, timeout=3000)
    assert not startup.splash.is_finished
    with qtbot.waitSignal(startup.completed, timeout=6000):
        pass
    assert_started_once(startup)


def test_appearance_page_has_exactly_two_options(window):
    window.open_settings()
    page = window.settings_dialog.pages.widget(APPEARANCE)
    texts = [checkbox.text() for checkbox in page.findChildren(QCheckBox)]
    assert texts == ["Film grain texture", "Show startup Hermit animation"]


def test_damaged_database_does_not_stop_the_animation(tmp_path):
    paths = AppPaths(tmp_path)
    paths.create_directories()
    for file in (paths.database_file, paths.registry_file):
        file.write_bytes(b"this is not a database" * 100)
        before = file.read_bytes()
        assert read_preferences(paths) == Preferences()
        assert file.read_bytes() == before


def test_reticulum_is_not_loaded_before_the_animation():
    code = "import sys, hermit.main; sys.exit('RNS' in sys.modules or 'LXMF' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


# --- Window -----------------------------------------------------------------------------------


@pytest.fixture
def splash(qtbot):
    window = SplashScreen(grain=False)
    window.play()
    qtbot.waitUntil(lambda: window.is_animating)
    yield window
    window.dismiss()


def test_splash_has_no_frame_and_is_centered(splash):
    assert splash.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert splash.size() == SIZE
    distance = splash.geometry().center() - splash.screen().availableGeometry().center()
    assert distance.manhattanLength() <= 2


@pytest.mark.parametrize("key", [Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_animation_can_be_skipped_with_the_keyboard(splash, qtbot, key):
    with qtbot.waitSignal(splash.finished, timeout=500):
        qtbot.keyClick(splash, key)
    qtbot.waitUntil(lambda: not splash.is_animating, timeout=1000)


def test_animation_can_be_skipped_with_the_mouse(splash, qtbot):
    with qtbot.waitSignal(splash.finished, timeout=500):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton)


def test_other_keys_and_closing_do_not_end_the_program(splash, qtbot):
    qtbot.keyClick(splash, Qt.Key.Key_A)
    assert not splash.is_finished
    splash.close()  # Alt+F4 only skips, because the application is still starting.
    assert splash.is_finished
    assert splash.isVisible()


def test_nothing_runs_while_the_complete_logo_waits(splash, qtbot):
    splash.skip()
    qtbot.waitUntil(lambda: not splash.is_animating and splash._show_status, timeout=3000)
    pictures = []
    paint = splash.paintEvent
    splash.paintEvent = lambda event: (pictures.append(1), paint(event))
    qtbot.wait(150)
    assert pictures == []
    assert not splash._status_timer.isActive()


def test_blocking_work_does_not_skip_a_part_of_the_animation(splash, qtbot):
    qtbot.waitUntil(lambda: splash.is_still, timeout=4000)
    splash.run_while_still(lambda: threading.Event().wait(0.4))
    assert splash._timeline.currentTime() <= timeline.STILL[1] + 20
    assert splash.is_animating


# --- Start of the application -----------------------------------------------------------------


class OfflineStartup(Startup):
    """Uses the real start with a fake network."""

    def __init__(self, paths, preferences, before_open=lambda: None):
        super().__init__(paths, preferences)
        self.before_open = before_open
        self.applications = []

    def _create_application(self, kind):
        self.before_open()
        app = OfflineApplication(self._paths)
        app.starts = 0
        start = app.start

        def counted(*arguments):
            app.starts += 1
            start(*arguments)

        app.start = counted
        self.applications.append(app)
        return app


@pytest.fixture
def paths(tmp_path, qapp):
    paths = AppPaths.resolve(tmp_path / "profile")
    app = OfflineApplication(paths)
    app.open()
    app.create_profile("Me")
    app.close()
    return paths


@pytest.fixture
def begin(qtbot):
    running = []

    def begin(paths, preferences=None, **options):
        startup = OfflineStartup(paths, preferences or Preferences(), **options)
        startup.windows = []
        startup.window_created.connect(startup.windows.append)
        running.append(startup)
        startup.begin()
        return startup

    yield begin
    for startup in running:
        if startup.splash is not None:
            startup.splash.dismiss()
        if startup.window is not None:
            startup.window.close()
        startup.close()


def assert_started_once(startup):
    assert len(startup.windows) == len(startup.applications) == 1
    assert startup.applications[0].starts == 1
    assert startup.window.isVisible()
    assert startup.window.windowOpacity() == 1.0
    assert startup.splash is None
    windows = [w for w in QApplication.topLevelWidgets() if w.isVisible()]
    assert not any(isinstance(window, SplashScreen) for window in windows)


def test_complete_animation_leads_to_the_main_window(paths, begin, qtbot):
    # How long the disk needs to load the libraries for the first time is not measured here.
    import hermit.application
    import hermit.ui.main_window  # noqa: F401

    startup = begin(paths)
    # The profile is open and all services run long before the animation ends.
    qtbot.waitUntil(lambda: startup._is_open, timeout=1500)
    assert startup.applications[0].is_started
    with qtbot.waitSignal(startup.completed, timeout=6000):
        pass
    assert_started_once(startup)
    assert startup.window.workspace is not None


def test_first_launch_shows_the_onboarding_and_creates_no_identity(tmp_path, begin, qtbot):
    paths = AppPaths.resolve(tmp_path / "new")
    startup = begin(paths)
    with qtbot.waitSignal(startup.completed, timeout=6000):
        pass
    assert startup.window.onboarding is not None
    assert startup.applications[0].starts == 0
    assert not paths.identity_file.exists()
    startup.window.onboarding.name_input.setText("Me")
    startup.window.onboarding.create_button.click()
    startup.window.onboarding.continue_button.click()
    assert_started_once(startup)


def test_skipping_does_not_interrupt_a_slow_start(paths, begin, qtbot):
    gate = threading.Event()
    startup = begin(paths, before_open=lambda: gate.wait(10))
    qtbot.waitUntil(lambda: startup.splash.is_animating)
    startup.splash.skip()
    qtbot.wait(400)
    assert startup.window is None
    assert startup.splash.isVisible()  # The complete logo stays until the profile is open.
    gate.set()
    with qtbot.waitSignal(startup.completed, timeout=4000):
        pass
    assert_started_once(startup)


def test_animation_keeps_moving_while_the_start_is_slow(paths, begin, qtbot):
    gate = threading.Event()
    startup = begin(paths, before_open=lambda: gate.wait(10))
    splash = startup.splash
    qtbot.waitUntil(lambda: splash._timeline.currentTime() > 600, timeout=3000)
    before = splash._timeline.currentTime()
    qtbot.wait(200)
    assert splash._timeline.currentTime() > before
    gate.set()


def test_disabled_animation_opens_the_window_directly(paths, begin, qtbot):
    startup = begin(paths, Preferences(startup_animation=False))
    assert startup.splash is None
    with qtbot.waitSignal(startup.completed, timeout=3000):
        pass
    assert_started_once(startup)


@pytest.mark.parametrize("animated", [True, False])
@pytest.mark.parametrize(
    ("error", "text"),
    [(StorageError("The disk is full."), "The disk is full."), (RuntimeError("bug"), "log file")],
)
def test_start_error_ends_the_animation_and_is_reported(paths, begin, qtbot, animated, error, text):
    def fail():
        raise error

    startup = OfflineStartup(paths, Preferences(startup_animation=animated), fail)
    with qtbot.waitSignal(startup.failed, timeout=3000) as failed:
        startup.begin()
    assert text in failed.args[0]
    assert startup.splash is None
    assert startup.window is None
    startup.close()


@pytest.mark.parametrize(
    ("profile", "error", "has_choice"),
    [
        ("public", StorageError("broken"), False),
        ("ab" * 16, StorageError("broken"), True),
        ("ab" * 16, RuntimeError("bug"), True),
        ("ab" * 16, ProfileInUseError("already open"), False),
    ],
)
def test_public_profile_is_only_offered_if_another_one_failed(
    paths, qtbot, profile, error, has_choice
):
    def fail():
        raise error

    preferences = Preferences(active_profile=profile, startup_animation=False)
    startup = OfflineStartup(paths, preferences, fail)
    with qtbot.waitSignal(startup.failed, timeout=3000) as failed:
        startup.begin()
    assert failed.args[1] is has_choice
    startup.close()


@pytest.mark.parametrize("animated", [True, False])
def test_failure_of_the_main_window_ends_the_animation(paths, begin, qtbot, animated, monkeypatch):
    def fail(*_arguments):
        raise RuntimeError("bug")

    monkeypatch.setattr("hermit.ui.main_window.MainWindow.__init__", fail)
    startup = OfflineStartup(paths, Preferences(startup_animation=animated))
    with qtbot.waitSignal(startup.failed, timeout=6000) as failed:
        startup.begin()
    assert "log file" in failed.args[0]
    assert startup.splash is None
    qtbot.wait(100)
    assert startup.window is None
    startup.close()


def test_closing_during_the_start_waits_for_the_profile(paths, begin, qtbot):
    startup = begin(paths)
    startup.close()
    app = startup.applications[0]
    assert not app.is_started
    reopened = OfflineApplication(paths)  # The lock is free again.
    reopened.open()
    reopened.close()
    qtbot.wait(50)
    assert startup.window is None


def test_option_in_the_settings_is_saved(window, app):
    window.open_settings()
    checkbox = window.settings_dialog.animation_checkbox
    assert checkbox.isChecked()
    checkbox.click()
    assert not read_preferences(app.paths).startup_animation
    checkbox.click()
    assert read_preferences(app.paths).startup_animation


# --- Another network ----------------------------------------------------------------------------


@pytest.fixture
def main_program(monkeypatch, tmp_path):
    """Runs ``main`` without a second QApplication and without starting a process."""
    from hermit import main as program

    started = []
    monkeypatch.setattr(program, "start_again", started.append)
    monkeypatch.setattr(program, "QApplication", _ExistingApplication)
    monkeypatch.setattr(program, "Startup", _FailingStartup)
    monkeypatch.setattr(program, "install_exception_hooks", lambda: None)
    monkeypatch.setattr(program, "keep_interface_responsive", lambda: None)
    data_dir = tmp_path / "data"
    paths = AppPaths(data_dir)
    paths.create_directories()
    profiles = ProfileService(paths)
    profiles.select(profiles.create_local_only("Me").id)
    profiles.close()
    return lambda: (program.main(["--data-dir", str(data_dir)]), started, paths)


class _ExistingApplication:
    """Passes everything on to the application of the test, which cannot be created twice."""

    def __new__(cls, *_arguments):
        return QApplication.instance()

    exit = staticmethod(QApplication.exit)
    setQuitOnLastWindowClosed = staticmethod(QApplication.setQuitOnLastWindowClosed)


class _FailingStartup(OfflineStartup):
    def __init__(self, paths, preferences, *, debug=False):
        def fail():
            raise StorageError("The data are missing.")

        super().__init__(paths, replace(preferences, startup_animation=False), fail)


@pytest.mark.parametrize("accepted", [True, False])
def test_public_profile_is_opened_only_after_a_question(main_program, monkeypatch, accepted):
    asked = []

    def ask(title, text, question, action):
        asked.append((text, action))
        return accepted

    monkeypatch.setattr("hermit.ui.dialogs.ask_after_error", ask)
    code, started, paths = main_program()
    assert asked == [("The data are missing.", strings.OPEN_PUBLIC_PROFILE)]
    assert code == (0 if accepted else 1)
    assert len(started) == (1 if accepted else 0)
    assert (read_preferences(paths).active_profile == "public") is accepted


def test_restart_uses_the_same_program_and_options(monkeypatch):
    arguments = ["--data-dir", "C:/Users/Some One/data"]
    assert restart_command(arguments) == [sys.executable, "-m", "hermit", *arguments]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert restart_command(arguments) == [sys.executable, *arguments]
