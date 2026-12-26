"""What is known about the Tor process and about the onion service of this computer.

A running process is not a connection, and a published service is not a reachable one. Every state
here stands for something that was observed.
"""

from dataclasses import dataclass
from enum import StrEnum


class TorState(StrEnum):
    #: The open profile does not use Tor, so no process exists.
    DISABLED = "disabled"
    #: The process was started, but it does not answer yet.
    STARTING = "starting"
    #: Tor connects to its network and loads the list of relays.
    BOOTSTRAPPING = "bootstrapping"
    #: The list is complete, but Tor has not built a working circuit yet.
    CONNECTING = "connecting"
    #: Tor has reported a working circuit, and its SOCKS port accepts connections.
    CONNECTED = "connected"
    #: The process or its control connection has ended. Hermit starts it again after a pause.
    RECONNECTING = "reconnecting"
    #: The process runs, but Tor has lost its network, for example without Internet.
    DISCONNECTED = "disconnected"
    #: Tor makes no progress. There is no Internet connection, or the network blocks Tor.
    BLOCKED = "blocked"
    #: Tor cannot run at all. Hermit only tries again when the user asks for it.
    ERROR = "error"
    STOPPING = "stopping"


@dataclass(frozen=True, slots=True)
class TorStatus:
    state: TorState = TorState.DISABLED
    #: Progress of the connection to the Tor network in percent, as reported by Tor.
    progress: int = 0
    #: What Tor is doing, in its own words.
    step: str = ""
    problem: str | None = None

    @property
    def is_connected(self) -> bool:
        return self.state is TorState.CONNECTED


class OnionState(StrEnum):
    DISABLED = "disabled"
    WAITING_FOR_TOR = "waiting_for_tor"
    STARTING_SERVER = "starting_server"
    CREATING = "creating"
    #: Tor announces the service to its directories, but none has confirmed it yet.
    PUBLISHING = "publishing"
    #: At least one directory has confirmed the service. Members can find it now.
    PUBLISHED = "published"
    #: It was published before. Hermit publishes it again when Tor is back.
    INTERRUPTED = "interrupted"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class OnionStatus:
    state: OnionState = OnionState.DISABLED
    address: str | None = None
    port: int = 0
    #: A connection from this computer through Tor to the own address has succeeded.
    is_reachable: bool = False
    problem: str | None = None
