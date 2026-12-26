"""Drives the real main window over a real Reticulum connection.

Started as a separate process by test_real_network.py. Prints one JSON object with the results.
"""

import argparse
import json
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.ui import theme
from hermit.ui.appearance import Appearance
from hermit.ui.main_window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("data_dir")
    parser.add_argument("port", type=int)
    parser.add_argument("peer")
    arguments = parser.parse_args()

    qt = QApplication([])
    theme.apply_theme(qt)
    app = HermitApplication(AppPaths.resolve(arguments.data_dir), log_to_file=True)
    app.open()
    app.update_settings(
        lan_enabled=False, tcp_enabled=True, tcp_host="127.0.0.1", tcp_port=arguments.port
    )
    window = MainWindow(app, Appearance())
    window.show()

    # The longest time the window did not react, measured with a timer on its own thread.
    delays, last = [0.0], [time.monotonic()]

    def tick() -> None:
        now = time.monotonic()
        delays.append(now - last[0])
        last[0] = now

    timer = QTimer(interval=10, timeout=tick)
    timer.start()

    def wait_for(condition, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(20)
        return condition()

    result: dict[str, object] = {}
    try:
        status = window.workspace.sidebar.status
        connected = "Public TCP connected"
        result["connected"] = wait_for(lambda: status.headline.text() == connected, 15)
        app.contacts.add("Echo", arguments.peer)
        window.workspace.refresh_conversations()
        window.workspace.open_conversation(arguments.peer)
        chat = window.workspace.chat
        chat.composer.set_text("Привет из окна 🌲\nвторая строка")
        QTest.keyClick(chat.composer.edit, Qt.Key.Key_Return)
        wait_for(lambda: len(chat.history.messages) == 1, 5)
        bubble = chat.history.bubble(chat.history.messages[0].id)
        wait_for(lambda: "Delivered" in bubble.meta.text(), 40)
        result["status"] = bubble.meta.text().split(" · ")[-1]
        wait_for(lambda: len(chat.history.messages) == 2, 40)
        result["texts"] = [message.content for message in chat.history.messages]
        result["route"] = chat.route_label.text()
        result["longest_delay"] = round(max(delays), 3)
    finally:
        window.close()
        started = time.monotonic()
        app.close()
        result["shutdown_seconds"] = round(time.monotonic() - started, 2)
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
