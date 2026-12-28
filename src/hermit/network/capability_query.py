"""Asks the program of another user which parts of the Hermit protocol it supports.

The question is a normal Reticulum request on an encrypted link to the LXMF address. Programs that
do not know it ignore it, so other LXMF programs show nothing to their users.
"""

import logging
import threading
from collections.abc import Callable

import RNS

log = logging.getLogger(__name__)

REQUEST_PATH = "/hermit/capabilities"
MAX_ANSWER_BYTES = 1024

#: Reticulum may wait much longer for a link if the route was lost in the meantime.
_LINK_TIMEOUT = 30.0
_ANSWER_TIMEOUT = 8.0
#: Requests are not repeated by Reticulum. A lost one must not look like missing support.
_ATTEMPTS = 2


class CapabilityQuery:
    """One question. ``on_answer`` is called exactly once with (reached, answer).

    Reticulum believes for minutes that a link is open although the connection below it was
    replaced. So silence on an existing link proves nothing. The question is repeated on a new
    one, which only exists if the other side has confirmed it. ``on_link`` is called with this
    link and the silent one that it replaces.
    """

    def __init__(
        self,
        identity: RNS.Identity,
        destination: RNS.Destination,
        existing_link: RNS.Link | None,
        on_link: Callable[[RNS.Link, RNS.Link | None], None],
        on_answer: Callable[[bool, object], None],
    ) -> None:
        self._identity = identity
        self._destination = destination
        self._existing = existing_link
        self._on_link = on_link
        self._on_answer = on_answer
        self._lock = threading.Lock()
        self._finished = False
        self._attempts = 0
        self._link: RNS.Link | None = None
        self._timer = threading.Timer(_LINK_TIMEOUT, self._give_up)
        self._timer.daemon = True
        if existing_link is not None:
            self._ask(existing_link)
        else:
            self._open()

    def _open(self) -> None:
        self._timer.start()
        self._link = RNS.Link(self._destination, self._established, self._closed)

    def _established(self, link: RNS.Link) -> None:
        self._timer.cancel()
        self._on_link(link, self._existing)
        # The other side answers only if it knows who asks.
        link.identify(self._identity)
        link.backchannel_identified = True  # As LXMF marks its own links.
        self._ask(link)

    def _ask(self, link: RNS.Link) -> None:
        if link is not self._existing:
            self._attempts += 1
        sent = link.request(
            REQUEST_PATH,
            None,
            response_callback=lambda receipt: self._finish(True, receipt.response),
            failed_callback=lambda _receipt: self._unanswered(link),
            timeout=(link.rtt or 0.0) * 6 + _ANSWER_TIMEOUT,
            max_response_size=MAX_ANSWER_BYTES,
        )
        if sent is not False:
            return
        if link is self._existing:
            self._open()
        else:
            self._finish(False, None)

    def _unanswered(self, link: RNS.Link) -> None:
        if link is self._existing:
            self._open()
        elif link.status != RNS.Link.ACTIVE:
            self._finish(False, None)
        elif self._attempts < _ATTEMPTS:
            self._ask(link)
        else:
            self._finish(True, None)

    def _closed(self, _link: RNS.Link) -> None:
        self._finish(False, None)

    def _give_up(self) -> None:
        self._finish(False, None)
        if self._link is not None:
            self._link.teardown()

    def _finish(self, reached: bool, answer: object) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
        self._timer.cancel()
        self._on_answer(reached, answer)
