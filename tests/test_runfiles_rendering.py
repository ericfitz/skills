"""A rendering is regenerated in place by drafting and sealing it again; a contract is not (#156, spec section 3)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import runfiles
from runfiles_fixtures import complete, new_run


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


def cli(*args, cwd):
    return subprocess.run(
        [sys.executable, runfiles.__file__, *map(str, args)], capture_output=True, text=True, cwd=cwd, check=False
    )


@pytest.mark.parametrize("key", ["dependencies.md", "journeys.md"])
def test_a_cli_sealed_rendering_is_drafted_and_sealed_twice(target, key):
    run = new_run(target)
    for round_number in (1, 2):
        drafted = cli("draft", "--run", run.run_id, key, cwd=target)
        assert drafted.returncode == 0, drafted.stderr
        path = drafted.stdout.strip()
        Path(path).write_text(f"# round {round_number}\n", encoding="utf-8")
        sealed = cli("seal", "--run", run.run_id, key, cwd=target)
        assert sealed.returncode == 0, sealed.stderr
        assert runfiles.sealed_path(run, key).read_text(encoding="utf-8") == f"# round {round_number}\n"
        assert not runfiles.draft_path(run, key).exists()


def test_summaries_are_drafted_and_sealed_twice(target):
    run = new_run(target)
    for round_number in (1, 2):
        draft = runfiles.claim_draft(run, "summaries.json")
        written = complete("summaries.json", {"headline": str(round_number)})
        draft.write_text(json.dumps({**written, "run_id": run.run_id}), encoding="utf-8")
        runfiles.seal(run, "summaries.json", validated_by="project_report.py")
        assert json.loads(runfiles.sealed_path(run, "summaries.json").read_text())["headline"] == str(round_number)


def test_a_second_claim_while_the_first_draft_exists_is_still_refused(target):
    run = new_run(target)
    runfiles.claim_draft(run, "dependencies.md")
    with pytest.raises(runfiles.RunFilesError, match="already claimed"):
        runfiles.claim_draft(run, "dependencies.md")


@pytest.mark.parametrize("key", ["stack.json", "profile.json"])
def test_a_contract_or_index_whose_final_exists_is_not_drafted_again(target, key):
    run = new_run(target)
    runfiles.write_json(run, key, complete(key))
    done = cli("draft", "--run", run.run_id, key, cwd=target)
    assert done.returncode == 2
    assert "already sealed" in json.loads(done.stderr)["error"]
    assert not runfiles.draft_path(run, key).exists()
