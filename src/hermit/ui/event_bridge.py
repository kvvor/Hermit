"""Hands application events over to the Qt thread."""

from PySide6.QtCore import QObject, Signal

from hermit.core.events import Event, EventBus


class EventBridge(QObject):
    """Re-emits every event of the bus as a signal.

    Events arrive on network and worker threads. Receivers must connect with
    ``Qt.ConnectionType.QueuedConnection``. It moves the call to the thread of the receiver
    and also keeps events in order that were published on the Qt thread itself.
    """

    received = Signal(object)

    def __init__(self, bus: EventBus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._unsubscribe = bus.subscribe(self._forward)

    def close(self) -> None:
        self._unsubscribe()

    def _forward(self, event: Event) -> None:
        self.received.emit(event)
