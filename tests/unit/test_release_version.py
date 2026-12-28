import pytest

from hermit import DISPLAY_VERSION, __version__
from hermit.config.settings import Preferences
from hermit.core.release_version import channel_of, is_offered_in, is_update, parse_version
from hermit.models.update import Channel

ALPHA, BETA, STABLE = Channel.ALPHA, Channel.BETA, Channel.STABLE


@pytest.mark.parametrize(
    ("installed", "available", "expected"),
    [
        ("0.3.0-alpha.1", "0.3.1-alpha.1", True),
        ("0.3.1-alpha.1", "0.3.1-alpha.2", True),
        ("0.3.1-alpha.2", "0.3.1-alpha.10", True),
        ("0.3.1-alpha.1", "0.3.1-beta.1", True),
        ("0.3.1-beta.1", "0.3.1-rc.1", True),
        ("0.3.1-rc.2", "0.3.1", True),
        ("0.3.1-beta.1", "0.3.1", True),
        ("0.3.1", "0.3.1", False),
        ("0.4.0", "0.3.1", False),
        ("0.3.1", "0.3.1-rc.9", False),
        ("0.9.0", "0.10.0", True),
        ("1.0.0", "1.0.1", True),
    ],
)
def test_order_of_versions(installed, available, expected):
    result = is_update(parse_version(f"v{available}"), parse_version(installed), ALPHA)
    assert result is expected


@pytest.mark.parametrize(
    "text",
    [
        "", "v", "1", "1.0", "1.0.0.0", "01.0.0", "0.3.1alpha1", "0.3.1-alpha", "0.3.1-alpha.01",
        "0.3.1-gamma.1", "0.3.1-alpha.1.2", "0.3.1+build", "0.3.1-alpha.1+x", "update-metadata",
        "vv0.3.1", " 0.3.1", "0.3.1\n", "9999999.0.0", "0.3.1-alpha.1" + "1" * 40, None, 3,
        ["1.0.0"], "0.3.1-ALPHA.1", "٠.٣.١",
    ],
)  # fmt: skip
def test_unknown_formats_are_not_versions(text):
    assert parse_version(text) is None


def test_channels():
    offered = {
        text: [c for c in (STABLE, BETA, ALPHA) if is_offered_in(parse_version(text), c)]
        for text in ("0.4.0-alpha.1", "0.4.0-beta.1", "0.4.0-rc.1", "0.4.0")
    }
    assert offered == {
        "0.4.0-alpha.1": [ALPHA],
        "0.4.0-beta.1": [BETA, ALPHA],
        "0.4.0-rc.1": [BETA, ALPHA],
        "0.4.0": [STABLE, BETA, ALPHA],
    }


def test_another_channel_never_leads_to_an_older_version():
    installed = parse_version("0.5.0-alpha.1")
    assert not is_update(parse_version("0.4.0"), installed, STABLE)
    assert not is_update(parse_version("0.5.0-alpha.2"), installed, STABLE)
    assert is_update(parse_version("0.5.0"), installed, STABLE)


def test_version_of_this_program_is_valid_and_fits_to_the_default_channel():
    """Reminder: before the first stable version, decide which channel new users get."""
    version = parse_version(__version__)
    assert version is not None and str(version) == __version__ == DISPLAY_VERSION
    assert Preferences().update_channel is channel_of(version)
