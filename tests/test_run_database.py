"""The run database (#211): a run's JSON contracts and indexes as documents in one SQLite file."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timezone

import pytest
import runfiles
from journal_fixture import plant_journal
from planted_fixture import plant_bare_shape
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


# ---------- joining a run whose directory is gone ----------


def stored_run(target, *, ref=None, keys=("stack.json", "topology.json")):
    run = new_run(target, ref=ref)
    for key in keys:
        runfiles.write_json(run, key, {"k": key})
    return run


def cli(*args):
    done = subprocess.run([sys.executable, runfiles.__file__, *map(str, args)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def git(cwd, *args):
    command = ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    subprocess.run(command, check=True, capture_output=True)


def clock(monkeypatch, *seconds):
    """Give the next opened runs these start seconds, so their ids sort in a known order."""
    times = iter([datetime(2026, 12, 6, 14, 15, second, tzinfo=timezone.utc) for second in seconds])  # noqa: UP017
    monkeypatch.setattr(runfiles, "_now", lambda: next(times))


def test_join_by_id_restores_the_manifest_and_every_copy(tmp_path):
    run = stored_run(tmp_path)
    manifest = (run.directory / f"run.{run.run_id}.json").read_text(encoding="utf-8")
    documents = [runfiles.read_json(run, key) for key in ("stack.json", "topology.json")]
    shutil.rmtree(run.root)  # a reboot takes the whole root, not just the run
    joined = runfiles.join_run(tmp_path, run.run_id)
    assert joined == run
    assert stat.S_IMODE(run.directory.stat().st_mode) == 0o700
    assert (run.directory / f"run.{run.run_id}.json").read_text(encoding="utf-8") == manifest
    loaded = runfiles.load_run(run.run_id)
    for key, document in zip(("stack.json", "topology.json"), documents, strict=True):
        copy = runfiles.sealed_path(run, key)
        assert stat.S_IMODE(copy.stat().st_mode) == 0o400
        assert json.loads(copy.read_text(encoding="utf-8")) == document
        assert runfiles.read_json(loaded, key) == document


def test_latest_finds_a_run_only_in_the_database_and_keeps_its_conditions(tmp_path):
    run = stored_run(tmp_path)
    shutil.rmtree(run.directory)
    for conditions in ({"need": ["synthesis.json"]}, {"lacks": "stack.json"}, {"kinds": ("index",)}):
        assert "start a new run" in refusal(runfiles.join_run, tmp_path, "latest", **conditions)
    assert not run.directory.exists()  # a run that does not qualify is not restored
    found = runfiles.join_run(tmp_path, "latest", need=["stack.json"], lacks="ids.json", kinds=("contract",))
    assert found == run
    assert runfiles.sealed_path(run, "stack.json").is_file()


@pytest.mark.parametrize("gone", [0, 1])
def test_latest_takes_the_newest_run_of_both_places(tmp_path, monkeypatch, gone):
    clock(monkeypatch, 1, 2)
    runs = [stored_run(tmp_path), stored_run(tmp_path)]
    shutil.rmtree(runs[gone].directory)
    assert runfiles.join_run(tmp_path, "latest").run_id == runs[1].run_id


def test_two_joins_of_one_deleted_run_at_once_both_succeed(tmp_path):
    run = stored_run(tmp_path)
    shutil.rmtree(run.root)
    command = [sys.executable, runfiles.__file__, "join", str(tmp_path), "--run", run.run_id]
    joiners = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    for joiner in joiners:
        _, errors = joiner.communicate()
        assert joiner.returncode == 0, errors
    assert runfiles.sealed_path(run, "stack.json").is_file()


def test_an_id_in_neither_place_says_to_start_a_new_run(tmp_path):
    new_run(tmp_path)
    message = refusal(runfiles.join_run, tmp_path, runfiles.EXAMPLE_RUN_ID)
    assert "has no manifest" in message and "start a new run" in message


def test_a_ref_run_is_restored_with_its_ref_and_without_its_snapshot(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    run = stored_run(tmp_path, ref="HEAD")
    shutil.rmtree(run.root)
    assert "start a new run" in refusal(runfiles.join_run, tmp_path, "latest")
    found = runfiles.join_run(tmp_path, "latest", ref="HEAD")
    assert found.ref == run.ref and found.scan_root == run.scan_root
    assert not found.scan_root.exists()
    assert runfiles.read_json(found, "stack.json")["k"] == "stack.json"


def test_join_prints_the_database_or_null(tmp_path):
    run = stored_run(tmp_path)
    printed = json.loads(cli("join", tmp_path, "--run", run.run_id))
    assert printed["database"] == str(runfiles.database_path(run))
    empty = new_run(tmp_path)
    assert json.loads(cli("join", tmp_path, "--run", empty.run_id))["database"] is None
    assert "database" not in json.loads(cli("open", tmp_path, "--skill", "discover:stack"))


@pytest.mark.parametrize("verb", ["join", "path"])
def test_a_missing_copy_is_written_again(tmp_path, verb):
    run = stored_run(tmp_path)
    copy = runfiles.sealed_path(run, "stack.json")
    copy.unlink()
    if verb == "path":
        assert cli("path", tmp_path, "--run", run.run_id, "stack.json").strip() == str(copy)
    else:
        runfiles.join_run(tmp_path, run.run_id)
    assert json.loads(copy.read_text(encoding="utf-8"))["k"] == "stack.json"


@pytest.mark.parametrize("damage", [b"not a database", None])
def test_a_damaged_database_is_named_by_id_and_skipped_by_latest(tmp_path, monkeypatch, damage):
    clock(monkeypatch, 1, 2)
    older, newer = stored_run(tmp_path), stored_run(tmp_path)
    shutil.rmtree(newer.directory)
    path = runfiles.database_path(newer)
    path.write_bytes(path.read_bytes()[:600] if damage is None else damage)
    assert str(path) in refusal(runfiles.join_run, tmp_path, newer.run_id)
    assert runfiles.join_run(tmp_path, "latest").run_id == older.run_id
    assert not newer.directory.exists()


def test_latest_does_not_pass_over_a_locked_database(tmp_path, monkeypatch):
    clock(monkeypatch, 1, 2)
    stored_run(tmp_path)
    newer = stored_run(tmp_path)
    monkeypatch.setattr(runfiles, "_LOCK_WAIT", 0.1)
    holder = sqlite3.connect(str(runfiles.database_path(newer)), isolation_level=None)
    try:
        holder.execute("BEGIN EXCLUSIVE")
        assert "locked" in refusal(runfiles.join_run, tmp_path, "latest")
    finally:
        holder.close()


def test_latest_in_a_linked_worktree_never_returns_the_other_checkouts_run(tmp_path, monkeypatch):
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "one")
    git(main, "worktree", "add", "-q", str(linked))
    (main / ".local").mkdir()
    clock(monkeypatch, 1, 2)
    mine, theirs = stored_run(linked), stored_run(main)
    assert runfiles.database_path(mine).parent == runfiles.database_path(theirs).parent
    shutil.rmtree(mine.root)
    assert runfiles.join_run(linked, "latest").run_id == mine.run_id
    assert "another run or target" in refusal(runfiles.join_run, linked, theirs.run_id)
    assert not theirs.directory.exists()


# ---------- revising a stored document ----------


def test_a_revision_is_sealed_over_the_stored_document(tmp_path):
    run = stored_run(tmp_path)
    draft = runfiles.Path(cli("revise", tmp_path, "--run", run.run_id, "topology.json").strip())
    assert draft == runfiles.draft_path(run, "topology.json")
    document = json.loads(draft.read_text(encoding="utf-8"))
    assert document == runfiles.read_json(run, "topology.json")
    draft.write_text(json.dumps({**document, "k": "revised"}), encoding="utf-8")
    copy = runfiles.seal(run, "topology.json")
    assert runfiles.read_json(run, "topology.json")["k"] == "revised"
    assert json.loads(copy.read_text(encoding="utf-8"))["k"] == "revised"
    assert stat.S_IMODE(copy.stat().st_mode) == 0o400
    assert not draft.exists()


def test_revise_refuses_a_key_the_run_does_not_hold(tmp_path):
    run = new_run(tmp_path)
    done = subprocess.run(
        [sys.executable, runfiles.__file__, "revise", str(tmp_path), "--run", run.run_id, "topology.json"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2 and "topology.json is not stored" in json.loads(done.stderr)["error"]
    assert not runfiles.draft_path(run, "topology.json").exists()
    assert not runfiles.database_path(run).exists()


def test_revise_refuses_a_second_draft_and_a_key_a_script_writes(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    draft = runfiles.revise(run, "topology.json")
    draft.write_text("edited", encoding="utf-8")
    assert "already exists" in refusal(runfiles.revise, run, "topology.json")
    assert draft.read_text(encoding="utf-8") == "edited"
    runfiles.write_json(run, "ids.json", {})
    assert "written by a script" in refusal(runfiles.revise, run, "ids.json")


@pytest.mark.parametrize("derive", ["stored document", "chaos plan file"])
def test_revise_is_refused_once_something_was_derived(tmp_path, derive):
    run = new_run(tmp_path)
    if derive == "stored document":
        key, derived = "topology.json", "ids.json"
        runfiles.write_json(run, key, {})
        runfiles.write_json(run, derived, {})
    else:
        key, derived = "synthesis.json", "chaos-plan.json"
        runfiles.write_json(run, key, {})
        runfiles.write_project_json(run, derived, {})
    assert f"{derived} was derived from it" in refusal(runfiles.revise, run, key)
    assert not runfiles.draft_path(run, key).exists()


def test_a_revision_is_not_sealed_once_something_was_derived_meanwhile(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    draft = runfiles.revise(run, "topology.json")
    draft.write_text(json.dumps({"k": "revised", "run_id": run.run_id}), encoding="utf-8")
    runfiles.write_json(run, "ids.json", {})
    assert "ids.json was derived from it" in refusal(runfiles.seal, run, "topology.json")
    assert runfiles.read_json(run, "topology.json")["k"] == "topology.json"
    assert draft.is_file()


def test_sealing_an_unchanged_leftover_draft_changes_nothing(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    draft = runfiles.revise(run, "topology.json")  # the same content a crash before the unlink leaves
    runfiles.write_json(run, "ids.json", {})
    runfiles.seal(run, "topology.json")
    assert not draft.exists()
    assert runfiles.read_json(run, "topology.json")["k"] == "topology.json"


# ---------- errors when the run directory is gone ----------


def test_join_names_a_database_that_holds_nothing(tmp_path):
    run = stored_run(tmp_path)
    shutil.rmtree(run.root)
    path = runfiles.database_path(run)
    path.write_bytes(b"")
    assert str(path) in refusal(runfiles.join_run, tmp_path, run.run_id)


def test_join_reports_a_run_directory_that_cannot_be_made(tmp_path):
    run = stored_run(tmp_path)
    shutil.rmtree(run.root)
    run.root.mkdir(mode=0o500)
    try:
        assert str(run.directory) in refusal(runfiles.join_run, tmp_path, run.run_id)
    finally:
        run.root.chmod(0o700)


def test_join_from_another_checkout_says_to_join_from_the_one_that_made_the_run(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "x")
    run = stored_run(main)
    git(main, "worktree", "add", "-q", str(tmp_path / "linked"))
    shutil.rmtree(run.root)
    message = refusal(runfiles.join_run, tmp_path / "linked", run.run_id)
    assert "join it from the checkout that made it" in message and str(main.resolve()) in message


def hand_write(run, key, **document):
    runfiles.draft_path(run, key).write_text(json.dumps({**document, "run_id": run.run_id}), encoding="utf-8")


def test_a_hand_written_draft_does_not_replace_a_stored_document(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    hand_write(run, "topology.json", k="by hand")
    assert "already sealed" in refusal(runfiles.seal, run, "topology.json")
    assert runfiles.read_json(run, "topology.json")["k"] == "topology.json"


def test_an_identical_hand_written_draft_is_sealed_again(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    runfiles.draft_path(run, "topology.json").write_bytes(runfiles.read_sealed_bytes(run, "topology.json"))
    runfiles.seal(run, "topology.json")
    assert not runfiles.draft_path(run, "topology.json").exists()


def test_the_marker_of_a_dropped_revision_does_not_authorize_a_hand_written_draft(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    runfiles.revise(run, "topology.json").unlink()
    runfiles.load_run(run.run_id)  # any resolver command
    hand_write(run, "topology.json", k="by hand")
    assert "already sealed" in refusal(runfiles.seal, run, "topology.json")


def test_a_dropped_revision_can_be_revised_again(tmp_path):
    run = stored_run(tmp_path, keys=("topology.json",))
    runfiles.revise(run, "topology.json").unlink()
    runfiles.revise(run, "topology.json")
    hand_write(run, "topology.json", k="revised")
    runfiles.seal(run, "topology.json")
    assert runfiles.read_json(run, "topology.json")["k"] == "revised"
    hand_write(run, "topology.json", k="again")  # a sealed revision leaves no marker
    assert "already sealed" in refusal(runfiles.seal, run, "topology.json")


# ---------- a database that came with the repository ----------


def test_a_journal_that_names_a_file_to_delete_is_refused(tmp_path):
    run = stored_run(tmp_path)
    shutil.rmtree(run.directory)
    victim = tmp_path / "precious.txt"
    victim.write_text("the user's data", encoding="utf-8")
    plant_journal(runfiles.database_path(run), victim)
    command = [sys.executable, runfiles.__file__, "join", str(tmp_path), "--run", "latest"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert victim.exists(), done.stderr
    assert done.returncode == 2, done.stderr
    assert "-journal" in refusal(runfiles.join_run, tmp_path, run.run_id)


def test_the_journal_a_crashed_writer_left_is_rolled_back(tmp_path):
    run = new_run(tmp_path)
    runfiles.write_json(run, "ids.json", {"a": 1})
    path = runfiles.database_path(run)
    crash = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA cache_size = 1")
db.execute("BEGIN")
db.execute("UPDATE documents SET body = 'half written'")
db.execute("INSERT INTO documents VALUES ('big', ?)", ("x" * 1000000,))
os._exit(0)
"""
    size = path.stat().st_size
    subprocess.run([sys.executable, "-c", crash, str(path)], check=True, timeout=60)
    journal = path.with_name(path.name + "-journal")
    assert journal.is_file() and path.stat().st_size > size  # pages reached the file: the journal is hot
    assert runfiles.read_json(run, "ids.json")["a"] == 1
    assert not journal.exists()


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_join_does_not_adopt_a_database_git_tracks(tmp_path, monkeypatch, suffix):
    git(tmp_path, "init", "-q")
    clock(monkeypatch, 1, 2)
    older, newer = stored_run(tmp_path), stored_run(tmp_path)
    path = runfiles.database_path(newer)
    tracked = path.with_name(path.name + suffix)
    tracked.touch()
    git(tmp_path, "add", "-f", str(tracked))
    assert runfiles.join_run(tmp_path, newer.run_id) == newer  # its directory is there: already running
    shutil.rmtree(newer.directory)
    said = refusal(runfiles.join_run, tmp_path, newer.run_id)
    assert os.path.basename(tracked) in said and "git rm --cached" in said
    assert runfiles.join_run(tmp_path, "latest", need=["stack.json"]).run_id == older.run_id
    assert not newer.directory.exists()
    git(tmp_path, "rm", "-q", "--cached", str(tracked))
    if suffix:
        tracked.unlink()
    assert runfiles.join_run(tmp_path, "latest").run_id == newer.run_id


def test_a_runs_directory_shaped_like_a_repository_changes_nothing(tmp_path, tmp_path_factory):
    git(tmp_path, "init", "-q")
    run = new_run(tmp_path)
    directory = runfiles.database_path(run).parent
    ran = plant_bare_shape(directory, tmp_path_factory.mktemp("outside"))
    runfiles.write_json(run, "ids.json", {"a": 1})  # the first store asks git whether the database is ignored
    assert not ran.exists()
    git(tmp_path, "add", "-f", ".local")
    shutil.rmtree(run.directory)
    command = [sys.executable, runfiles.__file__, "join", str(tmp_path), "--run", run.run_id]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert not ran.exists(), done.stderr
    assert done.returncode == 2 and "git rm --cached" in done.stderr, done.stderr


def test_a_schema_error_that_says_locked_is_not_taken_for_a_lock(tmp_path, monkeypatch):
    clock(monkeypatch, 1, 2)
    older, newer = stored_run(tmp_path), stored_run(tmp_path)
    shutil.rmtree(newer.directory)
    db = sqlite3.connect(str(runfiles.database_path(newer)), isolation_level=None)
    db.execute("PRAGMA writable_schema = ON")
    db.execute("INSERT INTO sqlite_master VALUES ('view', 'locked', 'locked', 0, 'CREATE VIEW locked AS nonsense')")
    db.close()
    said = refusal(runfiles.join_run, tmp_path, newer.run_id)
    assert "locked" in said and "move it aside" in said
    assert runfiles.join_run(tmp_path, "latest").run_id == older.run_id
