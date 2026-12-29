"""A draft or sealed file that is not UTF-8 is one JSON error and exit 2, never a traceback (#156)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import runfiles
from runfiles_fixtures import new_run

ROOT = Path(__file__).resolve().parents[1]
BAD = b"\xff\xfe not utf-8 \x80"


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


def script(*parts: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT.joinpath(*parts)), *args], capture_output=True, text=True, cwd=cwd, check=False
    )


def one_json_error(done: subprocess.CompletedProcess, *names: str) -> str:
    assert done.returncode == 2, (done.returncode, done.stdout, done.stderr)
    assert "Traceback" not in done.stderr, done.stderr
    message = json.loads(done.stderr)["error"]
    for name in names:
        assert name in message, message
    return message


def draft_with(run, key: str, data: bytes) -> Path:
    path = runfiles.claim_draft(run, key)
    path.write_bytes(data)
    return path


def test_seal_names_a_draft_that_is_not_utf8(target):
    run = new_run(target)
    draft_with(run, "profile.json", BAD)
    done = script("scripts", "runfiles.py", args=["seal", "--run", run.run_id, "profile.json"], cwd=target)
    one_json_error(done, "profile.", "draft")
    assert not runfiles.sealed_path(run, "profile.json").exists()


def test_the_validator_names_a_draft_that_is_not_utf8(target):
    run = new_run(target)
    draft_with(run, "synthesis.json", BAD)
    done = script("discover", "scripts", "validate.py", args=["synthesis", "--run", run.run_id], cwd=target)
    one_json_error(done, "synthesis.", "draft")


def test_the_resilience_check_names_a_draft_that_is_not_utf8(target):
    run = new_run(target)
    draft_with(run, "resilience.json", BAD)
    done = script("discover", "scripts", "resilience_check.py", args=["--run", run.run_id], cwd=target)
    one_json_error(done, "resilience.", "draft")


def test_the_resilience_report_names_a_sealed_contract_that_is_not_utf8(target):
    run = new_run(target)
    final = runfiles.sealed_path(run, "resilience.json")
    final.write_bytes(BAD)
    done = script("discover", "scripts", "resilience_report.py", args=["--run", run.run_id], cwd=target)
    one_json_error(done, "resilience.")


def test_a_draft_fifo_is_refused_not_opened(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "synthesis.json")
    draft.unlink()
    os.mkfifo(draft)
    with pytest.raises(runfiles.RunFilesError, match="not a regular file"):
        runfiles.read_draft(run, "synthesis.json")


def test_read_draft_reports_a_missing_draft_and_returns_the_text(target):
    run = new_run(target)
    with pytest.raises(runfiles.RunFilesError, match="no draft"):
        runfiles.read_draft(run, "synthesis.json")
    draft_with(run, "synthesis.json", b'{"a": 1}')
    assert runfiles.read_draft(run, "synthesis.json") == '{"a": 1}'
