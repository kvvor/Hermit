"""Fixtures for tests with real Reticulum and LXMF processes."""

import shutil
import time
from pathlib import Path

import pytest
from nodes import (
    PROBE,
    Agent,
    Hub,
    Nodes,
    PlainNode,
    Program,
    check_logs,
    copy_profile,
    free_port,
    use_prepared_identity,
)

from hermit.config.paths import AppPaths, ProfileLock
from hermit.core import invitations
from hermit.core.errors import ProfileInUseError
from hermit.core.profile_service import ProfileService
from hermit.models.network_profile import ConnectionType

#: Every name is one identity with a finished proof of work.
IDENTITIES = ("a", "b", "c", "d")
PASSWORD = "correct-horse-battery-staple"
NETWORK_ID = "test-network"


@pytest.fixture(scope="session")
def prepared(pytestconfig) -> dict[str, Path]:
    cache = Path(pytestconfig.cache.mkdir("hermit-test-profiles"))
    lock = ProfileLock(cache / "lock")
    deadline = time.monotonic() + 1200
    while True:  # Another pytest worker may be preparing the same profiles.
        try:
            lock.acquire()
            break
        except ProfileInUseError:
            assert time.monotonic() < deadline
            time.sleep(0.5)
    try:
        missing = [name for name in IDENTITIES if not (cache / name / "ready").exists()]
        processes = []
        for name in missing:
            shutil.rmtree(cache / name, ignore_errors=True)
            processes.append(
                Program(
                    PROBE,
                    "--data-dir",
                    cache / name,
                    "--name",
                    f"Test {name}",
                    "--no-lan",
                    "--json",
                    "prepare",
                    "--timeout",
                    1100,
                )
            )
        for name, process in zip(missing, processes, strict=True):
            process.finish(timeout=1150)
            assert process.returncode == 0
            (cache / name / "ready").touch()
    finally:
        lock.release()
    return {name: cache / name for name in IDENTITIES}


@pytest.fixture
def hub(tmp_path):
    hub = Hub(tmp_path / "hub")
    yield hub
    hub.stop()


@pytest.fixture
def nodes(prepared, tmp_path, hub):
    """Two fresh copies of the prepared profiles and a hub."""
    for name in ("a", "b"):
        copy_profile(prepared[name], tmp_path / name)
    return Nodes(tmp_path, hub)


class Private:
    """Creates private networks and starts their members."""

    def __init__(self, directory: Path, prepared: dict[str, Path]) -> None:
        self.directory, self.prepared = directory, prepared
        self.port = free_port()
        self._agents: list[Agent] = []
        self._passwords: set[str] = set()

    def join(self, name: str, *, password: str = PASSWORD, port: int | None = None) -> Path:
        """Save access data for the host on this computer, and select the new profile."""
        return self._create(name, password, port or self.port, is_host=False)

    def host(
        self, name: str, *, password: str = PASSWORD, port: int | None = None, **options: object
    ) -> Path:
        return self._create(name, password, port or self.port, is_host=True, **options)

    def join_invited(self, name: str, link: str) -> Path:
        """Create the profile of somebody who has got an invitation, as the interface does."""
        self._passwords.add(link)
        return self._create(name, "", 0, is_host=False, link=link)

    def _create(
        self,
        name: str,
        password: str,
        port: int,
        *,
        is_host: bool,
        link: str | None = None,
        **options: object,
    ) -> Path:
        if password:
            self._passwords.add(password)
        data_dir = self.directory / name
        paths = AppPaths(data_dir)
        paths.create_directories()
        profiles = ProfileService(paths)
        values = {
            "name": "Friends", "network_id": NETWORK_ID, "password": password,
            "user_name": name, "host": "127.0.0.1", "port": port,
        }  # fmt: skip
        if link is not None:
            profile = profiles.join_with_invitation(invitations.decode(link), name)
        elif is_host:
            options = {"connection": ConnectionType.TCP_HOST} | options
            if options["connection"] is ConnectionType.ONION_HOST:
                values |= {"host": "", "port": 4242}
            profile = profiles.create_private(**(values | options), hosting_enabled=True)
        else:
            profile = profiles.join_private(**values, connection=ConnectionType.TCP_CLIENT)
        if not AppPaths(data_dir).for_profile(profile.id).root.joinpath("used").exists():
            use_prepared_identity(self.prepared[name], profiles.paths_of(profile))
            AppPaths(data_dir).for_profile(profile.id).root.joinpath("used").touch()
        profiles.select(profile.id)
        profiles.close()
        return data_dir

    @staticmethod
    def new_port() -> int:
        return free_port()

    def selected(self, name: str) -> str:
        """Id of the profile that is opened at the next start."""
        profiles = ProfileService(AppPaths(self.directory / name))
        try:
            return profiles.selected.id
        finally:
            profiles.close()

    def select(self, name: str, profile_id: str) -> None:
        profiles = ProfileService(AppPaths(self.directory / name))
        profiles.select(profile_id)
        profiles.close()

    def start(self, name: str, *options: object) -> Agent:
        agent = Agent(self.directory / name, *options)
        self._agents.append(agent)
        return agent

    def stop_all(self) -> None:
        for agent in self._agents:
            agent.kill()
        if self._agents:
            check_logs(self._agents, PASSWORD, *self._passwords)


@pytest.fixture
def private(tmp_path, prepared):
    private = Private(tmp_path, prepared)
    yield private
    private.stop_all()


@pytest.fixture
def public(tmp_path, prepared, hub):
    """Starts prepared public profiles that are connected to one hub."""
    agents = []

    def start(name: str, *options: object) -> Agent:
        if not (tmp_path / name).exists():
            copy_profile(prepared[name], tmp_path / name)
        agents.append(Agent(tmp_path / name, "--tcp", hub.port, *options))
        return agents[-1]

    yield start
    for agent in agents:
        agent.kill()
    if agents:
        check_logs(agents)


@pytest.fixture
def plain_lxmf_node(tmp_path, prepared, hub):
    """Starts another LXMF program that writes to the given address."""
    nodes = []

    def start(recipient: str) -> PlainNode:
        nodes.append(PlainNode(prepared["c"], tmp_path / "plain", hub.port, recipient))
        return nodes[-1]

    yield start
    for node in nodes:
        node.kill()
