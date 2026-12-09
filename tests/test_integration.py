"""One live pass of factory issues against the test repository.

A normal pytest skips this module.
The pre-push hook sets SOFTWARE_FACTORY_INTEGRATION=1 and runs it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

REPO = "https://github.com/quoc-jordan-an/test-repo-for-factory"
SLUG = "quoc-jordan-an/test-repo-for-factory"
ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    os.environ.get("SOFTWARE_FACTORY_INTEGRATION") != "1",
    reason="the pre-push hook runs this live pass",
)


def test_a_ready_issue_prints_its_uuid_from_the_pull_request_branch(tmp_path: Path):
    if not os.environ.get("XAI_API_KEY"):
        pytest.fail("XAI_API_KEY is missing. The pre-push hook loads .env.")
    existing = _ready_issue_numbers()
    if existing:
        listed = ", ".join(f"#{number}" for number in existing)
        pytest.fail(f"the test repository already has ready-for-agent issues: {listed}")

    token = str(uuid.uuid4())
    number = _create_issue(token)
    _wait_until_listed(number)

    process = subprocess.run(
        [sys.executable, "-m", "software_factory", "issues", "--repo", REPO],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )
    output = f"{process.stdout}\n{process.stderr}"
    assert process.returncode == 0, output

    issue = json.loads(_gh("issue", "view", str(number), "--repo", SLUG, "--json", "state,comments"))
    assert issue["state"] == "CLOSED", output
    branch = _branch(issue["comments"])
    pull_requests = json.loads(
        _gh(
            "pr",
            "list",
            "--repo",
            SLUG,
            "--head",
            branch,
            "--state",
            "open",
            "--json",
            "number",
        )
    )
    assert pull_requests, output

    checkout = tmp_path / "repo"
    clone = subprocess.run(
        [
            "git",
            "clone",
            "--branch",
            branch,
            "--single-branch",
            "--depth",
            "1",
            f"{REPO}.git",
            str(checkout),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert clone.returncode == 0, clone.stderr or clone.stdout
    printed = subprocess.run(
        [sys.executable, "token.py"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    assert printed.returncode == 0, printed.stderr or printed.stdout
    assert printed.stdout.strip() == token


def _ready_issue_numbers() -> list[int]:
    payload = json.loads(
        _gh(
            "issue",
            "list",
            "--repo",
            SLUG,
            "--state",
            "open",
            "--label",
            "ready-for-agent",
            "--limit",
            "50",
            "--json",
            "number",
        )
    )
    return [int(item["number"]) for item in payload]


def _create_issue(token: str) -> int:
    url = _gh(
        "issue",
        "create",
        "--repo",
        SLUG,
        "--title",
        f"Print {token} from token.py",
        "--label",
        "ready-for-agent",
        "--body",
        (
            f"Rewrite token.py so that `python token.py` prints exactly {token} and no other output.\n"
            "Do not change hello.py or test_hello.py.\n"
        ),
    )
    return int(url.strip().rstrip("/").split("/")[-1])


def _wait_until_listed(number: int) -> None:
    deadline = time.monotonic() + 30
    while number not in _ready_issue_numbers():
        if time.monotonic() >= deadline:
            pytest.fail(f"issue #{number} was not listed as ready-for-agent")
        time.sleep(1)


def _branch(comments: list) -> str:
    for comment in comments:
        body = str(comment.get("body") or "")
        for line in body.splitlines():
            if line.startswith("Branch: "):
                return line.removeprefix("Branch: ").strip()
    pytest.fail("the closed issue has no branch comment")


def _gh(*args: str) -> str:
    process = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if process.returncode != 0:
        detail = (process.stderr or process.stdout or "gh failed").strip()
        raise AssertionError(detail)
    return process.stdout
