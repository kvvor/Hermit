"""The workflows of GitHub cannot run here. These are the rules that must never be broken."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / ".github"
FILES = sorted(ROOT.rglob("*.yml"))
TEXTS = {file.name: file.read_text("utf-8") for file in FILES}


def test_every_workflow_is_known():
    assert set(TEXTS) == {
        "tests.yml", "build-windows.yml", "release.yml", "renew-metadata.yml", "action.yml",
    }  # fmt: skip


@pytest.mark.parametrize("name", TEXTS)
def test_programs_of_others_cannot_change(name):
    for used in re.findall(r"uses: (\S+)", TEXTS[name]):
        assert used.startswith("./") or re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", used), used


@pytest.mark.parametrize("name", TEXTS)
def test_secrets_stay_away_from_pull_requests(name):
    text = TEXTS[name]
    assert "pull_request_target" not in text and "workflow_run" not in text
    if "pull_request:" in text:
        assert "secrets." not in text and "secrets:" not in text
        assert "contents: write" not in text and "environment:" not in text


def jobs(name: str) -> dict[str, str]:
    parts = re.split(r"(?m)^  ([\w-]+):\n", TEXTS[name].partition("\njobs:\n")[2])
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_key_is_only_visible_for_one_step_that_cannot_publish():
    for name in ("release.yml", "renew-metadata.yml"):
        for job in jobs(name).values():
            steps = re.split(r"(?m)^      - ", job)
            with_secret = [step for step in steps if "secrets." in step]
            if not with_secret:
                continue
            (step,) = with_secret
            assert "environment: release-" in steps[0]
            assert "sign_release.py" in step and "GH_TOKEN" not in step and "uses:" not in step
    assert "contents: write" not in jobs("release.yml")["sign"]


def test_nothing_is_published_without_somebody_who_starts_it():
    release = jobs("release.yml")
    public = [name for name, job in release.items() if "--draft=false" in job]
    assert public == ["publish"]
    assert "if: github.event_name == 'workflow_dispatch'" in release["publish"]
    assert "environment: release-publishing" in release["publish"]
    assert "--draft --verify-tag" in release["draft"]
    # Verified first, and the timestamp is the last file that existing copies see.
    job = release["publish"]
    order = [
        "sign_release.py check",
        "--draft=false",
        "$files.FullName",
        "timestamp.json --clobber",
    ]
    assert [job.index(part) for part in order] == sorted(job.index(part) for part in order)


def test_every_release_is_built_and_checked_in_the_same_way():
    """What the build for Windows has shown before a tag is also true for the release."""
    assert "uses: ./.github/workflows/build-windows.yml" in jobs("release.yml")["build"]
    build = TEXTS["build-windows.yml"]
    assert re.findall(r"build_windows\.ps1(.*)", build) == [" -Release"]  # Skips nothing.
    script = (ROOT.parent / "tools" / "build_windows.ps1").read_text("utf-8")
    order = ["$releaseTool check $result", "$releaseTool pack $result", "smoke_test.py"]
    assert [script.index(part) for part in order] == sorted(script.index(part) for part in order)
    for name in ("build-windows.yml", "release.yml", "action.yml"):
        assert "continue-on-error" not in TEXTS[name]


def test_tests_come_before_the_build_and_the_signature():
    release = jobs("release.yml")
    assert "needs: check" in release["tests"]
    assert "needs: [check, tests]" in release["build"]
    assert "needs: build" in release["sign"] and "needs: sign" in release["draft"]
    assert "--require-hashes" in TEXTS["action.yml"]
