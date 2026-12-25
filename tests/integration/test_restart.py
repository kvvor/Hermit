"""Switching the network in the complete program, with real Reticulum."""

import pytest
from nodes import HERE, Agent, Program

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core.profile_service import ProfileService
from hermit.models.network_profile import ConnectionType, NetworkMode

pytestmark = pytest.mark.network


def test_switching_the_network_closes_the_profile_before_the_new_start(private):
    data_dir = private.join("b")
    paths = AppPaths(data_dir)
    profiles = ProfileService(paths)
    profile = profiles.selected
    profiles.select("public")
    profiles.close()
    app = HermitApplication(paths)
    app.open()
    app.create_profile("Me")
    app.update_settings(lan_enabled=False)
    app.close()

    for target in (profile.id, "public"):
        session = Program(HERE / "restart_session.py", data_dir, target)
        (result,) = session.finish(timeout=60)
        assert session.returncode == 0
        assert result == {"arguments": ["--data-dir", str(data_dir)], "unlocked": True}
        profiles = ProfileService(paths)
        assert profiles.selected.id == target
        profiles.close()


def test_private_local_network_is_protected_and_has_nothing_else(tmp_path):
    paths = AppPaths(tmp_path / "data")
    paths.create_directories()
    profiles = ProfileService(paths)
    profile = profiles.create_private(
        name="Home", network_id="home-network", password="correct-horse-battery-staple",
        connection=ConnectionType.LAN, user_name="Me",
    )  # fmt: skip
    profiles.select(profile.id)
    profiles.close()
    agent = Agent(paths.root)
    try:
        status = agent.wait_status(phase="running")
        assert status["mode"] == NetworkMode.PRIVATE and status["membership"] == "unknown"
        assert status["lan"]["enabled"] and status["tcp"]["state"] == "disabled"
        if not status["lan"]["active"]:
            pytest.skip(f"No usable adapter: {status['lan']['problem']}")
        config = paths.for_profile(profile.id).reticulum_dir / "config"
        assert "[[" not in config.read_text("utf-8")
        interfaces = agent.call("test.interfaces")
        assert [entry["kind"] for entry in interfaces] == ["AutoInterface"]
        assert all(entry["protected"] for entry in interfaces)
        agent.close()
    finally:
        agent.kill()
