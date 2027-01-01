"""Notices that the host of a private network has disappeared without closing the connection.

A member only sees its own end of the connection. With Tor, that is the Tor program of this
computer, which learns late or never that the other side is gone. Without Tor, a computer that was
switched off says nothing either, and RNS does not let Windows look for such connections. Hermit
would show "connected", and messages would disappear in it.

So a member asks the host if nothing was received for a while, with the request for a link that
``membership.py`` uses as well. Every Hermit that hosts a network answers it. Another program may
not know it, and is only expected to answer if it has done so before.
"""

import logging
import threading
import time

import RNS

from hermit.network.membership import ASPECTS, close_link
from hermit.network.outbound_interface import OutboundInterface

log = logging.getLogger(__name__)

#: Seconds without any data until the host is asked.
QUIET_SECONDS = 60.0
#: Seconds until a question counts as not answered. Tor usually needs one to three.
ANSWER_SECONDS = 20.0
#: So many questions in a row have to be without an answer.
ATTEMPTS = 2


class Heartbeat:
    """Used by one thread, except for the callback of Reticulum."""

    def __init__(self, interface: OutboundInterface, *, must_answer: bool) -> None:
        self._interface = interface
        self._lock = threading.Lock()
        self._must_answer = must_answer
        self._link: RNS.Link | None = None
        self._asked_at = float("-inf")
        self._misses = 0
        self._is_new = True

    def is_lost(self, now: float | None = None) -> bool:
        """Continue the check. ``True`` means that the connection should be replaced."""
        now = time.monotonic() if now is None else now
        if not self._interface.online:
            self._forget_question()
            self._misses, self._is_new = 0, True
            return False
        if self._link is not None:
            if now - self._asked_at < ANSWER_SECONDS:
                return False
            self._forget_question()
            self._misses += 1
        if self._interface.heard_at >= self._asked_at:  # Any data are a sign of life.
            self._misses = 0
        if self._misses >= ATTEMPTS:
            self._misses = 0
            return self._must_answer
        is_quiet = now - self._interface.heard_at >= QUIET_SECONDS
        is_due = self._misses > 0 or now - self._asked_at >= QUIET_SECONDS
        if (is_quiet and is_due) or (self._is_new and not self._must_answer):
            self._is_new = False
            self._ask(now)
        return False

    def _ask(self, now: float) -> None:
        # The identity is another one after a change of the password.
        destination = RNS.Destination(
            self._interface.ifac_identity, RNS.Destination.OUT, RNS.Destination.SINGLE, *ASPECTS
        )
        self._asked_at = now
        link = RNS.Link(destination)
        with self._lock:
            self._link = link
        link.set_link_established_callback(self._on_answer)

    def _on_answer(self, link: RNS.Link) -> None:
        with self._lock:
            self._must_answer = True
            if link is self._link:
                self._link = None
        close_link(link)

    def _forget_question(self) -> None:
        with self._lock:
            link, self._link = self._link, None
        if link is not None:
            close_link(link)
