"""The run database (#211): a run's JSON contracts and indexes as documents in one SQLite file."""

from __future__ import annotations

import json
import sqlite3
import stat
import subprocess
import sys

import pytest
import runfiles
from runfiles_fixtures import install, new_run, plant


def sql(run, statement, *values):
    db = sqlite3.connect(str(runfiles.database_path(run)))
    try:
        with db:
            return db.execute(statement, values).fetchall()
    finally:
        db.close()


def refusal(call, *args, **kwargs) -> str:
    with pytest.raises(runfiles.RunFilesError) as caught:
        call(*args, **kwargs)
    return str(caught.value)


def test_only_run_json_that_is_not_tool_output_is_stored():
    stored = {k for k, row in runfiles.TABLE.items() if runfiles.is_stored(row)}
    assert {
        "depscan.json",
        "ids.json",
        "synthesis.json",
        "profile.json",
        "summaries.json",
        "arazzo.lint.json",
    } <= stored
    assert not stored & {"syft.json", "arazzo.vacuum.json", "chaos-plan.json", "resilience.html", "cats-results.db"}


def test_a_stored_document_is_in_the_database_and_has_a_read_only_copy(tmp_path):
    run = new_run(tmp_path)
    assert not runfiles.database_path(run).exists()
    copy = runfiles.write_json(run, "ids.json", {"a": 1})
    assert stat.S_IMODE(copy.stat().st_mode) == 0o400
    assert stat.S_IMODE(runfiles.database_path(run).stat().st_mode) == 0o600
    copy.unlink()
    assert runfiles.is_sealed(run, "ids.json")
    assert runfiles.read_json(run, "ids.json") == {"a": 1, "run_id": run.run_id}


def test_a_run_that_stores_no_document_has_no_database(tmp_path):
    run = new_run(tmp_path)
    runfiles.write_json(run, "syft.json", {"artifacts": []})
    runfiles.scratch(run, "localization")
    assert not runfiles.is_sealed(run, "ids.json")
    assert not runfiles.database_path(run).exists()


def test_two_processes_storing_at_once_in_a_run_with_no_database_both_succeed(tmp_path):
    run = new_run(tmp_path)
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import runfiles; "
        "runfiles.write_json(runfiles.load_run(sys.argv[2]), sys.argv[3], {'k': sys.argv[3]})"
    )
    scripts = str(runfiles.Path(runfiles.__file__).parent)
    keys = ("stack.json", "topology.json")
    writers = [
        subprocess.Popen([sys.executable, "-c", code, scripts, run.run_id, key], stderr=subprocess.PIPE) for key in keys
    ]
    for writer in writers:
        _, errors = writer.communicate()
        assert writer.returncode == 0, errors
    assert [runfiles.read_json(run, key)["k"] for key in keys] == list(keys)


def test_a_stored_key_is_replaced_only_by_force_and_never_once_something_was_derived_from_it(tmp_path):
    run = new_run(tmp_path)
    runfiles.write_json(run, "topology.json", {"a": 1})
    assert "already exists" in refusal(runfiles.write_json, run, "topology.json", {"a": 2})
    runfiles.write_json(run, "topology.json", {"a": 2}, force=True)
    assert runfiles.read_json(run, "topology.json")["a"] == 2
    runfiles.write_json(run, "ids.json", {})
    assert "ids.json was derived from it" in refusal(runfiles.write_json, run, "topology.json", {"a": 3}, force=True)
    assert runfiles.read_json(run, "topology.json")["a"] == 2


def test_a_chaos_plan_file_freezes_the_stored_profile(tmp_path):
    run = new_run(tmp_path)
    runfiles.write_json(run, "profile.json", {})
    runfiles.write_project_json(run, "chaos-plan.json", {})
    assert "chaos-plan.json" in refusal(runfiles.write_json, run, "profile.json", {}, force=True)


def test_a_database_that_is_a_symlink_is_refused_and_its_target_untouched(tmp_path):
    run = new_run(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_bytes(b"")
    path = runfiles.database_path(run)
    path.parent.mkdir(parents=True)
    path.symlink_to(elsewhere)
    assert str(path) in refusal(runfiles.write_json, run, "ids.json", {})
    assert str(path) in refusal(runfiles.is_sealed, run, "ids.json")
    assert elsewhere.read_bytes() == b""


@pytest.mark.parametrize("field, value", [("run_id", "20200101T000000Z-000000"), ("target", "/somewhere/else")])
def test_a_database_whose_manifest_names_another_run_or_target_is_refused(tmp_path, field, value):
    run = new_run(tmp_path)
    install(run, "ids.json", {})
    manifest = json.loads(sql(run, "SELECT body FROM documents WHERE key = 'run.json'")[0][0])
    plant(run, "run.json", json.dumps({**manifest, field: value}))
    assert "another run or target" in refusal(runfiles.read_json, run, "ids.json")
    assert "another run or target" in refusal(runfiles.write_json, run, "stack.json", {})


def test_another_layout_is_refused_with_a_remedy(tmp_path):
    run = new_run(tmp_path)
    install(run, "ids.json", {})
    sql(run, "PRAGMA user_version = 3")
    assert "update the plugin or start a new run" in refusal(runfiles.read_json, run, "ids.json")


def test_an_empty_database_file_left_by_a_crash_is_filled(tmp_path):
    run = new_run(tmp_path)
    path = runfiles.database_path(run)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert not runfiles.is_sealed(run, "ids.json")
    runfiles.write_json(run, "ids.json", {})
    assert runfiles.is_sealed(run, "ids.json")


def test_a_lock_that_is_not_released_is_one_error_naming_the_file(tmp_path, monkeypatch):
    run = new_run(tmp_path)
    install(run, "ids.json", {})
    monkeypatch.setattr(runfiles, "_LOCK_WAIT", 0.1)
    holder = sqlite3.connect(str(runfiles.database_path(run)), isolation_level=None)
    try:
        holder.execute("BEGIN EXCLUSIVE")
        message = refusal(runfiles.write_json, run, "stack.json", {})
    finally:
        holder.close()
    assert str(runfiles.database_path(run)) in message and "locked" in message


@pytest.mark.parametrize("ignored", [False, True])
def test_creating_a_database_git_does_not_ignore_says_so_once(tmp_path, capsys, ignored):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if ignored:
        (tmp_path / ".gitignore").write_text(".local/\n", encoding="utf-8")
    run = new_run(tmp_path)
    runfiles.write_json(run, "ids.json", {})
    first = capsys.readouterr().err
    runfiles.write_json(run, "stack.json", {})
    assert capsys.readouterr().err == ""
    if ignored:
        assert first == ""
    else:
        assert "not ignored by git" in json.loads(first)["note"]
