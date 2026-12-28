"""Versions of Hermit and the channels they belong to.

Versions follow https://semver.org. The library ``semver`` compares them, so ``alpha.10`` is newer
than ``alpha.2``, and a stable version is newer than its release candidates.
"""

import re

from semver import Version

from hermit.models.update import Channel

#: The only labels that Hermit uses. Everything else belongs to a format of the future.
_LABEL = re.compile(r"(alpha|beta|rc)\.(0|[1-9]\d{0,5})")
_CHANNELS = {"alpha": Channel.ALPHA, "beta": Channel.BETA, "rc": Channel.BETA}
#: Channels from the most careful to the most curious one. Each one contains those before it.
_ORDER = (Channel.STABLE, Channel.BETA, Channel.ALPHA)


def parse_version(text: object) -> Version | None:
    """Read ``0.4.0-beta.1`` or ``v0.4.0-beta.1``. Everything unknown is ``None``."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        version = Version.parse(text.removeprefix("v"))
    except ValueError:
        return None
    if version.build is not None or max(version.major, version.minor, version.patch) > 99_999:
        return None
    if version.prerelease is not None and not _LABEL.fullmatch(version.prerelease):
        return None
    return version


def channel_of(version: Version) -> Channel:
    """The most careful channel in which this version is offered."""
    if version.prerelease is None:
        return Channel.STABLE
    return _CHANNELS[version.prerelease.partition(".")[0]]


def is_offered_in(version: Version, channel: Channel) -> bool:
    return _ORDER.index(channel_of(version)) <= _ORDER.index(channel)


def is_update(version: Version, installed: Version, channel: Channel) -> bool:
    """Whether to offer this version. An older one never is, whatever the channel."""
    return version > installed and is_offered_in(version, channel)
