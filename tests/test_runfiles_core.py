"""The resolver core (#156): root, run id, file table, paired read, atomic write."""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import runfiles
from runfiles_fixtures import foreign, install, new_run, plant

RUN_ID = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")
FIXED = datetime(2026, 12, 6, 14, 15, 3, tzinfo=UTC)


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


def cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, runfiles.__file__, *map(str, args)], capture_output=True, text=True, cwd=cwd, check=False
    )


def files_in(directory: Path) -> set[str]:
    return {p.name for p in directory.iterdir()}


def test_run_id_has_the_format_and_sorts_in_start_order(target, monkeypatch):
    times = iter([FIXED, FIXED.replace(second=9)])
    monkeypatch.setattr(runfiles, "_now", lambda: next(times))
    first = new_run(target)
    second = new_run(target)
    assert RUN_ID.match(first.run_id) and RUN_ID.match(second.run_id)
    names = [p.name for p in (first.root / "runs").iterdir()]
    assert sorted(names) == [first.run_id, second.run_id]


def test_open_creates_the_root_0700_and_a_manifest(target, monkeypatch):
    monkeypatch.chdir(target.parent)
    run = runfiles.open_run("repo", skill="discover:stack")
    assert (run.root.stat().st_mode & 0o777) == 0o700
    manifest = json.loads((run.directory / f"run.{run.run_id}.json").read_text(encoding="utf-8"))
    assert set(manifest) == {"layout", "run_id", "target", "ref", "started_at", "opened_by"}
    assert manifest["layout"] == runfiles.LAYOUT
    assert manifest["run_id"] == run.run_id
    assert manifest["target"] == str(target.resolve()) and os.path.isabs(manifest["target"])
    assert manifest["ref"] is None and manifest["opened_by"] == "discover:stack"
    assert run.scan_root == run.target == target.resolve()


def test_open_draws_again_on_a_collision(target, monkeypatch):
    monkeypatch.setattr(runfiles, "_now", lambda: FIXED)
    draws = iter(["aaaaaa", "aaaaaa", "bbbbbb"])
    monkeypatch.setattr(secrets, "token_hex", lambda n: next(draws))
    first, second = new_run(target), new_run(target)
    assert (first.run_id, second.run_id) == ("20261206T141503Z-aaaaaa", "20261206T141503Z-bbbbbb")
    assert len(list((first.root / "runs").iterdir())) == 2


def _root_is_a_symlink(root: Path, target: Path):
    elsewhere = root.parent / "elsewhere"
    elsewhere.mkdir()
    root.symlink_to(elsewhere)
    return elsewhere, "symlink"


def _root_is_a_file(root: Path, target: Path):
    root.write_text("not a directory", encoding="utf-8")
    return None, "not a directory"


def _root_is_another_users(root: Path, target: Path, monkeypatch=None):
    root.mkdir(mode=0o700)
    return root, "owned by uid"


def _root_is_inside_the_target(root: Path, target: Path):
    return None, "inside the target"


@pytest.mark.parametrize("case", ["symlink", "file", "other-uid", "inside-target"])
def test_root_is_refused(case, target, monkeypatch, estack_tmp):
    root = runfiles.default_root()
    watch = None
    if case == "symlink":
        watch, reason = _root_is_a_symlink(root, target)
    elif case == "file":
        watch, reason = _root_is_a_file(root, target)
    elif case == "other-uid":
        watch, reason = _root_is_another_users(root, target)
        real_stat = os.stat

        def fake_stat(path, *args, **kwargs):
            result = real_stat(path, *args, **kwargs)
            if Path(path) == root:
                return SimpleNamespace(st_mode=result.st_mode, st_uid=result.st_uid + 1)
            return result

        monkeypatch.setattr(os, "stat", fake_stat)
    else:
        inside = target / "tmp"
        inside.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(inside))
        root = runfiles.default_root()
        watch, reason = inside, "inside the target"
    with pytest.raises(runfiles.RunFilesError, match=re.escape(str(root))) as info:
        new_run(target)
    assert reason in str(info.value)
    if watch is not None and watch.is_dir():
        assert list(watch.iterdir()) == []


def test_default_root_is_read_on_every_call(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "one"))
    one = runfiles.default_root()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "two"))
    two = runfiles.default_root()
    assert one != two and one.name == two.name == f"estack-{os.getuid()}"


def test_nothing_but_tmpdir_moves_the_root(target, tmp_path, monkeypatch, estack_tmp):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("ESTACK_ROOT", str(elsewhere))
    monkeypatch.setenv("ESTACK_TMP", str(elsewhere))
    done = cli("open", target, "--skill", "discover:stack")
    assert done.returncode == 0, done.stderr
    directory = os.path.realpath(json.loads(done.stdout)["directory"])
    assert directory.startswith(os.path.realpath(estack_tmp) + os.sep)
    assert list(elsewhere.iterdir()) == []
    refused = cli("open", target, "--skill", "discover:stack", "--root", elsewhere)
    assert refused.returncode == 2
    assert "error" in json.loads(refused.stderr)


def test_default_target_is_the_git_top_level(tmp_path, monkeypatch):
    repo = tmp_path / "work" / "repo"
    (repo / "sub" / "dir").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert runfiles.resolve_target(None, repo / "sub" / "dir") == repo.resolve()
    loose = tmp_path / "loose"
    loose.mkdir()
    assert runfiles.resolve_target(None, loose) == loose.resolve()
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert runfiles.resolve_target(None, repo / "sub") == (repo / "sub").resolve()


def test_resolve_target_rejects_a_missing_directory(tmp_path):
    with pytest.raises(runfiles.RunFilesError, match="not a directory"):
        runfiles.resolve_target("nowhere", tmp_path)


@pytest.mark.parametrize("key", ["notes.json", "../synthesis.json", "synthesis", ""])
def test_a_path_exists_only_for_a_table_row(key, target):
    run = new_run(target)
    before = files_in(run.directory)
    for verb in ("path", "draft", "seal"):
        done = cli(verb, target, "--run", run.run_id, key)
        assert done.returncode == 2, (verb, done.stderr)
        message = json.loads(done.stderr)["error"]
        assert "synthesis.json" in message and "permitted keys" in message
    assert files_in(run.directory) == before


def test_draft_claim_is_exclusive(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "stack.json")
    assert draft.name == f"stack.{run.run_id}.draft.json" and draft.is_file()
    with pytest.raises(runfiles.RunFilesError, match=rf"{run.run_id}.*start a new run"):
        runfiles.claim_draft(run, "stack.json")
    assert [p.name for p in run.directory.glob("stack.*")] == [draft.name]


@pytest.mark.parametrize("content", ["{", '{"a": 1}', '{"run_id": "20200101T000000Z-000000"}', None])
def test_seal_checks_parse_and_this_runs_id(content, target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "profile.json")
    final = runfiles.sealed_path(run, "profile.json")
    text = json.dumps({"run_id": run.run_id}) if content is None else content
    draft.write_text(text, encoding="utf-8")
    if content is None:
        assert runfiles.seal(run, "profile.json") == final
        assert final.is_file() and not draft.exists()
        return
    with pytest.raises(runfiles.RunFilesError, match=re.escape(draft.name)):
        runfiles.seal(run, "profile.json")
    assert draft.exists() and not final.exists()


def test_seal_with_text_writes_exactly_that_text_even_if_the_draft_changed(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "profile.json")
    validated = json.dumps({"run_id": run.run_id, "which": "validated"})
    draft.write_text(validated, encoding="utf-8")
    text = runfiles.read_draft(run, "profile.json")
    draft.write_text(json.dumps({"run_id": run.run_id, "which": "swapped"}), encoding="utf-8")
    final = runfiles.seal(run, "profile.json", text=text)
    assert final.read_text(encoding="utf-8") == validated
    assert not draft.exists()
    assert stat.S_IMODE(final.stat().st_mode) == 0o400
    draft.write_text(text, encoding="utf-8")  # a crash after storing leaves the draft beside the final
    assert runfiles.seal(run, "profile.json", text=text) == final
    assert final.read_text(encoding="utf-8") == validated
    assert not draft.exists()


@pytest.mark.parametrize("bad", ["{", '{"a": 1}', '{"run_id": "20200101T000000Z-000000"}'])
def test_seal_with_text_that_fails_the_document_check_writes_nothing(bad, target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "profile.json")
    draft.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match=re.escape(draft.name)):
        runfiles.seal(run, "profile.json", text=bad)
    assert draft.exists() and not runfiles.sealed_path(run, "profile.json").exists()
    assert not [p for p in run.directory.iterdir() if p.name.startswith(".tmp-")]


def test_seal_needs_a_draft(target):
    run = new_run(target)
    with pytest.raises(runfiles.RunFilesError, match="no draft"):
        runfiles.seal(run, "profile.json")


@pytest.mark.parametrize(
    "key, validator, command",
    [
        ("synthesis.json", "validate.py", "validate.py synthesis --run {} synthesis.json"),
        ("stack.json", "validate.py", "validate.py stack --run {} stack.json"),
        ("topology.json", "validate.py", "validate.py topology --run {} topology.json"),
        ("docs.json", "validate.py", "validate.py docs --run {} docs.json"),
        ("conventions.json", "validate_contract.py", "validate_contract.py --run {} conventions.json"),
        ("critique.json", "validate_contract.py", "validate_contract.py --run {} critique.json"),
        ("state.json", "validate_contract.py", "validate_contract.py --run {} state.json"),
        ("scenarios.json", "validate_contract.py", "validate_contract.py --run {} scenarios.json"),
        ("resilience.json", "resilience_check.py", "resilience_check.py --run {}"),
    ],
)
def test_cli_seal_refuses_a_validator_row_and_names_the_command(target, key, validator, command):
    run = new_run(target)
    draft = runfiles.claim_draft(run, key)
    draft.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    done = cli("seal", target, "--run", run.run_id, key)
    assert done.returncode == 2
    assert command.format(run.run_id) in json.loads(done.stderr)["error"]
    assert draft.exists()
    assert runfiles.seal(run, key, validated_by=validator).is_file()


def test_a_rendering_is_replaced_in_place(target):
    run = new_run(target)
    runfiles.write_text(run, "run-report.html", "<p>one</p>")
    path = runfiles.write_text(run, "run-report.html", "<p>two</p>")
    assert path.read_text(encoding="utf-8") == "<p>two</p>"


def test_write_json_stamps_the_id_and_leaves_no_temporary_file(target, monkeypatch):
    run = new_run(target)
    path = runfiles.write_json(run, "stack.json", {"a": 1, "run_id": "ignored"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1, "run_id": run.run_id}
    before = files_in(run.directory)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(runfiles.RunFilesError, match=r"not stored.*disk full.*then retry"):
        runfiles.write_json(run, "stack.json", {"a": 2}, force=True)
    assert runfiles.read_json(run, "stack.json") == {"a": 1, "run_id": run.run_id}  # nothing was stored
    assert files_in(run.directory) == before - {path.name}  # ``join`` writes the copy again


def test_second_write_needs_force(target):
    run = new_run(target)
    runfiles.write_json(run, "stack.json", {"a": 1})
    with pytest.raises(runfiles.RunFilesError, match=rf"{run.run_id}.*already exists.*start a new run"):
        runfiles.write_json(run, "stack.json", {"a": 2})
    assert runfiles.read_json(run, "stack.json")["a"] == 1
    runfiles.write_json(run, "stack.json", {"a": 2}, force=True)
    assert runfiles.read_json(run, "stack.json")["a"] == 2


def test_read_rejects_another_runs_file(target):
    a, b = new_run(target), new_run(target)
    install(b, "synthesis.json", {"x": 1})
    foreign(a, b, "synthesis.json")
    with pytest.raises(runfiles.RunFilesError) as info:
        runfiles.read_json(a, "synthesis.json")
    assert a.run_id in str(info.value) and b.run_id in str(info.value)


def test_read_rejects_a_file_without_run_id(target):
    run = new_run(target)
    path = runfiles.sealed_path(run, "synthesis.json")
    plant(run, "synthesis.json", '{"x": 1}')
    with pytest.raises(runfiles.RunFilesError, match=re.escape(path.name)):
        runfiles.read_json(run, "synthesis.json")


def test_read_of_a_file_nested_too_deep_is_a_resolver_error(target):
    run = new_run(target)
    path = runfiles.sealed_path(run, "synthesis.json")
    plant(run, "synthesis.json", "[" * 100000 + "]" * 100000)
    with pytest.raises(runfiles.RunFilesError, match=re.escape(path.name)):
        runfiles.read_json(run, "synthesis.json")


def test_read_of_an_unsealed_file_names_the_file(target):
    run = new_run(target)
    with pytest.raises(runfiles.RunFilesError, match=rf"synthesis\.{run.run_id}\.json is not sealed"):
        runfiles.read_json(run, "synthesis.json")
    runfiles.claim_draft(run, "synthesis.json")
    with pytest.raises(runfiles.RunFilesError, match="not sealed"):
        runfiles.read_json(run, "synthesis.json")


def test_a_tool_file_is_paired_by_name_alone(target):
    run = new_run(target)
    runfiles.sealed_path(run, "syft.json").write_text('{"artifacts": []}', encoding="utf-8")
    assert runfiles.read_json(run, "syft.json") == {"artifacts": []}
    written = runfiles.write_json(run, "arazzo.vacuum.json", {"nodes": []})
    assert json.loads(written.read_text(encoding="utf-8")) == {"nodes": []}


def test_json_contracts_do_not_go_through_the_text_functions(target):
    run = new_run(target)
    with pytest.raises(runfiles.RunFilesError, match="write_json"):
        runfiles.write_text(run, "stack.json", "{}")
    with pytest.raises(runfiles.RunFilesError, match="read_json"):
        runfiles.read_text(run, "stack.json")
    with pytest.raises(runfiles.RunFilesError, match="write_text"):
        runfiles.write_json(run, "run-report.html", {})


def test_plugin_record_is_written_once_per_plugin(target, tmp_path):
    plugin = tmp_path / "fakeplug"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / "scripts").mkdir()
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"name": "fakeplug"}', encoding="utf-8")
    script = plugin / "scripts" / "tool.py"
    script.write_text("", encoding="utf-8")
    run = new_run(target)
    assert list(run.directory.glob("plugin.*")) == []
    runfiles.load_run(run.run_id, script=script)
    record = run.directory / f"plugin.fakeplug.{run.run_id}.json"
    first = record.read_text(encoding="utf-8")
    runfiles.load_run(run.run_id, script=script)
    runfiles.load_run(run.run_id, script=None)
    assert [p.name for p in run.directory.glob("plugin.*")] == [record.name]
    assert record.read_text(encoding="utf-8") == first
    body = json.loads(first)
    assert body["run_id"] == run.run_id and body["plugin"] == "fakeplug"
    assert body["contracts_dir"] == str((plugin / "references" / "contracts").resolve())
    reloaded = runfiles.load_run(run.run_id, script=script)
    assert runfiles.schema_path(reloaded, "stack.json") is None  # no schema file there
    contracts = plugin / "references" / "contracts"
    contracts.mkdir(parents=True)
    (contracts / "discovery.schema.json").write_text("{}", encoding="utf-8")
    assert runfiles.schema_path(reloaded, "stack.json") is None  # stack.json's owner is discover, not fakeplug
    assert runfiles.schema_path(reloaded, "depscan.json") is None  # a row without a schema


def test_plugin_of_is_none_without_a_manifest(tmp_path):
    (tmp_path / "scripts").mkdir()
    assert runfiles.plugin_of(tmp_path / "scripts" / "x.py") is None
    assert runfiles.plugin_of(None) is None


def test_key_of_splits_the_name_from_the_run_id():
    assert runfiles.key_of("synthesis.20261206T141503Z-3fa9c1.json") == ("synthesis.json", "20261206T141503Z-3fa9c1")
    assert runfiles.key_of("synthesis.json") == ("synthesis.json", None)
    assert runfiles.key_of("arazzo.vacuum.20261206T141503Z-3fa9c1.json")[0] == "arazzo.vacuum.json"
    draft = "synthesis.20261206T141503Z-3fa9c1.draft.json"
    assert runfiles.key_of(draft) == (draft, None)


def test_load_run_refuses_a_manifest_that_is_not_this_layout(target):
    run = new_run(target)
    manifest = run.directory / f"run.{run.run_id}.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    for broken in ({**body, "layout": 99}, {**body, "run_id": "20200101T000000Z-000000"}, "{"):
        manifest.write_text(broken if isinstance(broken, str) else json.dumps(broken), encoding="utf-8")
        with pytest.raises(runfiles.RunFilesError, match="update the plugin or start a new run"):
            runfiles.load_run(run.run_id)
    manifest.unlink()
    with pytest.raises(runfiles.RunFilesError, match="no manifest"):
        runfiles.load_run(run.run_id)


def test_open_records_a_ref_as_name_and_commit(target):
    git = ["git", "-C", str(target), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    (target / "f.txt").write_text("x", encoding="utf-8")
    subprocess.run([*git, "add", "f.txt"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "seed"], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    run = runfiles.open_run(target, skill="discover:stack", ref="main")
    assert run.ref == {"name": "main", "commit": commit}
    assert run.scan_root == run.root / "snapshots" / commit
    for bad in ("--upload-pack=x", "no-such-ref"):
        with pytest.raises(runfiles.RunFilesError, match="ref"):
            runfiles.open_run(target, skill="discover:stack", ref=bad)


def test_cli_verbs_round_trip_and_check_the_target(target, tmp_path):
    opened = cli("open", target, "--skill", "discover:stack")
    info = json.loads(opened.stdout)
    assert set(info) == {"run_id", "directory", "target", "ref", "scan_root"} and info["ref"] is None
    run_id = info["run_id"]
    unsealed = cli("path", target, "--run", run_id, "profile.json")
    assert unsealed.returncode == 2 and "not sealed" in json.loads(unsealed.stderr)["error"]
    drafted = cli("draft", target, "--run", run_id, "profile.json")
    draft = Path(drafted.stdout.strip())
    assert drafted.returncode == 0 and draft.name == f"profile.{run_id}.draft.json"
    assert cli("draft", target, "--run", run_id, "profile.json").returncode == 2
    draft.write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
    sealed = cli("seal", target, "--run", run_id, "profile.json")
    assert sealed.returncode == 0, sealed.stderr
    assert cli("path", target, "--run", run_id, "profile.json").stdout.strip() == sealed.stdout.strip()
    other = tmp_path / "other"
    other.mkdir()
    wrong = cli("path", other, "--run", run_id, "profile.json")
    assert wrong.returncode == 2 and "belongs to target" in json.loads(wrong.stderr)["error"]
    work = cli("scratch", target, "--run", run_id, "--skill", "discover:stack")
    assert work.returncode == 0 and Path(work.stdout.strip()).is_dir()


def test_skill_names_are_checked(target):
    for bad in ("stack", "Discover:stack", "../x:y", "a:b:c", ""):
        with pytest.raises(runfiles.RunFilesError, match="<plugin>:<skill>"):
            runfiles.open_run(target, skill=bad)
    run = new_run(target)
    for bad in ("../x", "a.b", "", "discover:stack", "Docs"):
        with pytest.raises(runfiles.RunFilesError, match="bare skill name"):
            runfiles.scratch(run, bad)
    path = runfiles.scratch(run, "docs")
    assert path == run.directory / "work" / "docs" and path.is_dir()
    assert (path.parent.stat().st_mode & 0o777) == 0o700 and (path.stat().st_mode & 0o777) == 0o700


def test_project_rows_live_under_local_in_the_target(target):
    run = new_run(target)
    plan = runfiles.write_json(run, "chaos-plan.json", {"steps": []})
    assert plan == target.resolve() / ".local" / "chaos" / f"chaos-plan.{run.run_id}.json"
    assert runfiles.read_json(run, "chaos-plan.json")["run_id"] == run.run_id
    db = runfiles.sealed_path(run, "cats-results.db")
    assert db.parent == target.resolve() / ".local" / "cats" / "results"


def test_cli_errors_are_one_json_object_exit_2(target):
    run = new_run(target)
    done = cli("path", target, "--run", run.run_id, "bad.json")
    assert done.returncode == 2
    assert done.stdout == ""
    assert list(json.loads(done.stderr)) == ["error"]
    assert cli().returncode == 2


def test_a_filesystem_error_is_one_json_error_exit_2(target):
    run = new_run(target)
    (target / ".local").write_text("not a directory", encoding="utf-8")
    done = cli("draft", target, "--run", run.run_id, "chaos-plan.json")
    assert done.returncode == 2 and done.stdout == ""
    message = json.loads(done.stderr)["error"]
    assert ".local" in message and "file system error" in message


@pytest.mark.skipif(os.getuid() == 0, reason="root can write to a mode 0500 directory")
def test_an_unwritable_root_is_one_json_error_exit_2(target):
    root = runfiles.default_root()
    root.mkdir(mode=0o700)
    root.chmod(0o500)
    try:
        done = cli("open", target, "--skill", "discover:stack")
    finally:
        root.chmod(0o700)
    assert done.returncode == 2
    assert str(root.name) in json.loads(done.stderr)["error"]


@pytest.mark.parametrize("which", ["root", "runs"])
def test_a_root_or_runs_directory_others_can_reach_is_refused(which, target):
    run = new_run(target)
    path = run.root if which == "root" else run.root / "runs"
    path.chmod(0o755)
    for call in (lambda: new_run(target), lambda: runfiles.load_run(run.run_id)):
        with pytest.raises(runfiles.RunFilesError, match=rf"{re.escape(str(path))}.*chmod 700 {re.escape(str(path))}"):
            call()
    path.chmod(0o770)
    with pytest.raises(runfiles.RunFilesError, match="chmod 700"):
        new_run(target)
    path.chmod(0o700)
    assert new_run(target).run_id


def test_nan_is_not_written(target):
    run = new_run(target)
    for bad in (float("nan"), float("inf")):
        with pytest.raises(runfiles.RunFilesError, match="cannot be written as JSON"):
            runfiles.write_json(run, "stack.json", {"x": bad})
    assert not runfiles.sealed_path(run, "stack.json").exists()


def test_parent_directories_are_created_0700(target):
    run = new_run(target)
    claimed = runfiles.claim_draft(run, "chaos-plan.json")
    for directory in (claimed.parent, claimed.parent.parent):
        assert (directory.stat().st_mode & 0o777) == 0o700


def test_a_failed_open_leaves_an_empty_run_directory(target, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(runfiles, "_write_atomic", fail)
    with pytest.raises(OSError, match="disk full"):
        new_run(target)
    leftovers = list((runfiles.default_root() / "runs").iterdir())
    assert len(leftovers) == 1 and list(leftovers[0].iterdir()) == []


def test_a_killed_writer_cleans_up_the_part_file(target, monkeypatch):
    run = new_run(target)

    def die(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "chmod", die)
    with pytest.raises(KeyboardInterrupt):
        runfiles.write_json(run, "stack.json", {"a": 1})
    monkeypatch.undo()
    assert not runfiles.sealed_path(run, "stack.json").exists()
    assert not [p for p in run.directory.iterdir() if p.name.startswith(".tmp-")]


def test_read_regular_text_reads_a_file_and_refuses_a_fifo_without_blocking(tmp_path):
    import signal

    plain = tmp_path / "plain.json"
    plain.write_text("hello", encoding="utf-8")
    assert runfiles.read_regular_text(plain) == "hello"
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)

    def _timeout(*_):
        raise TimeoutError("read blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        with pytest.raises(runfiles.NotRegularFile, match="not a regular file"):
            runfiles.read_regular_text(fifo)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_tool_format_file_may_be_a_json_array_and_a_contract_may_not(target):
    run = new_run(target, skill="test-api-workflows:arazzo")
    draft = runfiles.claim_draft(run, "arazzo.vacuum.json")
    draft.write_text('[{"code": "x"}]', encoding="utf-8")
    sealed = runfiles.seal(run, "arazzo.vacuum.json")
    assert json.loads(runfiles.read_text(run, "arazzo.vacuum.json")) == [{"code": "x"}]
    assert sealed.name == f"arazzo.vacuum.{run.run_id}.json"
    other = new_run(target)
    runfiles.claim_draft(other, "profile.json").write_text("[]", encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not a JSON object"):
        runfiles.seal(other, "profile.json")


@pytest.mark.parametrize("text", ["5", "null", '"x"', "true"])
def test_a_tool_format_file_that_is_a_scalar_is_refused(target, text):
    run = new_run(target, skill="test-api-workflows:arazzo")
    runfiles.claim_draft(run, "arazzo.vacuum.json").write_text(text, encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not a JSON object or array"):
        runfiles.seal(run, "arazzo.vacuum.json")


# ---------- no hard links; script-sealed rows ----------


def _no_hard_links(monkeypatch, code=errno.EPERM):
    def refuse(source, destination, **kwargs):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(os, "link", refuse)


@pytest.mark.parametrize("code", [errno.EPERM, errno.ENOTSUP, errno.EXDEV])
def test_a_write_without_hard_links_still_creates_exclusively(target, monkeypatch, code):
    run = new_run(target)
    _no_hard_links(monkeypatch, code)
    path = runfiles.write_json(run, "syft.json", {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8"))["a"] == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(runfiles.RunFilesError, match="already exists"):
        runfiles.write_json(run, "syft.json", {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8"))["a"] == 1
    assert not [p for p in run.directory.iterdir() if p.name.startswith(".tmp-")]


def test_a_seal_without_hard_links_still_refuses_an_existing_final(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    draft = runfiles.claim_draft(run, "syft.json")
    draft.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    sealed = runfiles.seal(run, "syft.json")
    assert sealed.is_file() and not draft.exists()
    runfiles.sealed_path(run, "syft.json").unlink()
    again = runfiles.claim_draft(run, "syft.json")
    again.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    runfiles.sealed_path(run, "syft.json").write_text("{}", encoding="utf-8")  # a final appears first
    with pytest.raises(runfiles.RunFilesError, match="already sealed"):
        runfiles.seal(run, "syft.json")
    assert runfiles.sealed_path(run, "syft.json").read_text(encoding="utf-8") == "{}"


def test_a_failed_copy_without_hard_links_leaves_no_partial_final(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)

    def die(fd):
        raise OSError(errno.EIO, "disk")

    monkeypatch.setattr(os, "fsync", die)
    with pytest.raises(OSError, match="disk"):
        runfiles.write_json(run, "syft.json", {"a": 1})
    assert not runfiles.sealed_path(run, "syft.json").exists()


def test_a_reader_never_sees_the_final_name_before_the_copy_completes(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    final = runfiles.sealed_path(run, "syft.json")
    in_fsync, release = threading.Event(), threading.Event()
    real_fsync = os.fsync

    def slow_fsync(fd):
        in_fsync.set()
        release.wait(timeout=10)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", slow_fsync)
    seen_early, errors = [], []

    def write():
        try:
            runfiles.write_json(run, "syft.json", {"a": 1})
        except BaseException as exc:  # reported below
            errors.append(exc)

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        assert in_fsync.wait(timeout=10)
        for _ in range(50):
            seen_early.append(final.exists())
    finally:
        release.set()
        writer.join(timeout=10)
    assert not writer.is_alive() and not errors
    assert not any(seen_early)
    assert final.exists()
    assert json.loads(final.read_text(encoding="utf-8"))["a"] == 1


def test_a_copy_killed_midway_leaves_no_final_and_no_temporary_file(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)

    def die(fd):
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", die)
    with pytest.raises(KeyboardInterrupt):
        runfiles.write_json(run, "syft.json", {"a": 1})
    assert not runfiles.sealed_path(run, "syft.json").exists()
    assert not [p for p in run.directory.iterdir() if p.name.startswith((".tmp-", ".claim-"))]


CLAIMED = r"claimed by another writer or left by a killed one: "


def test_a_leftover_claim_without_a_final_refuses_every_write_and_is_named(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    final = runfiles.sealed_path(run, "syft.json")
    claim = final.parent / f".claim-{final.name}"
    claim.write_bytes(b"")
    for _ in range(2):  # a refused writer leaves the claim, so the next write is refused too
        with pytest.raises(runfiles.RunFilesError, match=CLAIMED + re.escape(str(claim))) as caught:
            runfiles.write_json(run, "syft.json", {"a": 1})
        assert "already exists" not in str(caught.value)
        assert claim.exists()
        assert not final.exists()


def test_a_leftover_claim_is_named_by_seal_not_called_already_sealed(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    final = runfiles.sealed_path(run, "syft.json")
    claim = final.parent / f".claim-{final.name}"
    draft = runfiles.claim_draft(run, "syft.json")
    draft.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    claim.write_bytes(b"")
    text = runfiles.read_draft(run, "syft.json")
    for attempt in (lambda: runfiles.seal(run, "syft.json"), lambda: runfiles.seal(run, "syft.json", text=text)):
        with pytest.raises(runfiles.RunFilesError, match=CLAIMED + re.escape(str(claim))) as caught:
            attempt()
        assert "already sealed" not in str(caught.value)
        assert claim.exists() and draft.exists() and not final.exists()


def test_a_leftover_claim_still_gives_way_to_force_and_leaves_the_claim(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    final = runfiles.sealed_path(run, "syft.json")
    claim = final.parent / f".claim-{final.name}"
    claim.write_bytes(b"")
    runfiles.write_json(run, "syft.json", {"a": 1}, force=True)
    assert final.is_file() and claim.exists()


def test_a_claim_with_a_final_beside_it_is_still_reported_as_existing(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    runfiles.write_json(run, "syft.json", {"a": 1})
    final = runfiles.sealed_path(run, "syft.json")
    (final.parent / f".claim-{final.name}").write_bytes(b"")  # the other writer is between rename and unlink
    with pytest.raises(runfiles.RunFilesError, match="already exists"):
        runfiles.write_json(run, "syft.json", {"a": 2})


def test_a_leftover_plugin_record_claim_is_not_swallowed(target, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "discover" / "scripts" / "runfiles.py"
    run = new_run(target)
    _no_hard_links(monkeypatch)
    record = run.directory / f"plugin.discover.{run.run_id}.json"
    claim = record.parent / f".claim-{record.name}"
    claim.write_bytes(b"")
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    with pytest.raises(
        runfiles.RunFilesError, match=r"was still claimed after 5 waits \(0\.1 s\).*" + re.escape(str(claim))
    ):
        runfiles.join_run(target, run.run_id, script=script)
    assert not record.exists()


def test_the_fallback_copy_reads_its_source_only_as_a_regular_file(tmp_path, monkeypatch):
    _no_hard_links(monkeypatch)
    real = tmp_path / "real"
    real.write_text("secret", encoding="utf-8")
    link = tmp_path / "source"
    link.symlink_to(real)
    destination = tmp_path / "final"
    with pytest.raises(runfiles.NotRegularFile):
        runfiles._link_exclusive(link, destination)
    assert not destination.exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith((".tmp-", ".claim-"))]


def test_two_writers_of_one_key_without_hard_links_get_exactly_one_success(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch)
    barrier = threading.Barrier(2, timeout=10)
    outcomes = []

    def write(value):
        try:
            barrier.wait()
            runfiles.write_json(run, "stack.json", {"a": value})
            outcomes.append("ok")
        except runfiles.RunFilesError:
            outcomes.append("refused")
        except BaseException as exc:  # recorded so the assertion names it
            outcomes.append(repr(exc))

    threads = [threading.Thread(target=write, args=(i,), daemon=True) for i in (1, 2)]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join(timeout=10)
    finally:
        barrier.abort()
    assert sorted(outcomes) == ["ok", "refused"]
    assert json.loads(runfiles.sealed_path(run, "stack.json").read_text(encoding="utf-8"))["a"] in (1, 2)
    assert not [p.name for p in run.directory.iterdir() if p.name.startswith((".tmp-", ".claim-"))]


def test_another_link_error_is_not_swallowed(target, monkeypatch):
    run = new_run(target)
    _no_hard_links(monkeypatch, errno.EACCES)
    with pytest.raises(PermissionError):
        runfiles.write_json(run, "syft.json", {"a": 1})


def test_cli_seal_refuses_a_script_row(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "depscan.json")
    draft.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    done = cli("seal", target, "--run", run.run_id, "depscan.json")
    assert done.returncode == 2
    assert "script" in json.loads(done.stderr)["error"] and "depscan.json" in json.loads(done.stderr)["error"]
    assert draft.exists() and not runfiles.sealed_path(run, "depscan.json").exists()


# ---------- seal: what is sealed is what was checked (#158) ----------


def test_seal_without_text_seals_the_text_it_checked_not_a_swapped_draft(target, monkeypatch):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "profile.json")
    checked = json.dumps({"run_id": run.run_id, "which": "checked"})
    draft.write_text(checked, encoding="utf-8")
    real_read = runfiles.read_draft

    def read_then_swap(run_, key):
        text = real_read(run_, key)
        draft.write_text(json.dumps({"run_id": run.run_id, "which": "swapped"}), encoding="utf-8")
        return text

    monkeypatch.setattr(runfiles, "read_draft", read_then_swap)
    final = runfiles.seal(run, "profile.json")
    assert json.loads(final.read_text(encoding="utf-8"))["which"] == "checked"
    assert not draft.exists()
    assert stat.S_IMODE(final.stat().st_mode) == 0o400


def test_seal_without_text_seals_a_json_rendering_in_place(target):
    run = new_run(target)
    runfiles.write_json(run, "summaries.json", {"run_id": run.run_id, "a": 1})
    draft = runfiles.claim_draft(run, "summaries.json")
    draft.write_text(json.dumps({"run_id": run.run_id, "a": 2}), encoding="utf-8")
    final = runfiles.seal(run, "summaries.json", validated_by="project_report.py")
    assert json.loads(final.read_text(encoding="utf-8"))["a"] == 2 and not draft.exists()


def test_seal_writes_a_crlf_draft_as_lf(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "profile.json")
    draft.write_bytes(b'{\r\n"run_id": "' + run.run_id.encode() + b'"\r\n}')
    final = runfiles.seal(run, "profile.json")
    assert b"\r" not in final.read_bytes()
    assert "CRLF" in (runfiles.seal.__doc__ or "")


@pytest.mark.parametrize("with_text", [True, False])
def test_seal_refuses_a_symlink_draft_and_leaves_both_files(target, tmp_path, with_text):
    run = new_run(target)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"run_id": run.run_id}), encoding="utf-8")
    draft = runfiles.draft_path(run, "profile.json")
    draft.symlink_to(outside)
    kwargs = {"text": outside.read_text(encoding="utf-8")} if with_text else {}
    with pytest.raises(runfiles.RunFilesError, match=rf"{re.escape(draft.name)} is not a regular file"):
        runfiles.seal(run, "profile.json", **kwargs)
    assert draft.is_symlink() and outside.is_file()
    assert not runfiles.sealed_path(run, "profile.json").exists()


def test_seal_with_text_refuses_a_row_that_is_not_json(target):
    run = new_run(target)
    draft = runfiles.claim_draft(run, "dependencies.md")
    draft.write_text("# deps\n", encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match=r"dependencies\.md is not a JSON file; seal it without text"):
        runfiles.seal(run, "dependencies.md", text="# deps\n")
    assert draft.exists() and not runfiles.sealed_path(run, "dependencies.md").exists()


# ---------- join_run kinds and the manifest layout (#158) ----------


@pytest.mark.parametrize("kinds", ["contract", b"contract"])
def test_join_run_refuses_kinds_given_as_a_bare_string(target, kinds):
    with pytest.raises(TypeError, match="sequence of kind names"):
        runfiles.join_run(target, "latest", kinds=kinds)


@pytest.mark.parametrize("layout", [True, float(runfiles.LAYOUT), str(runfiles.LAYOUT), [runfiles.LAYOUT]])
def test_a_layout_that_is_not_the_integer_one_is_another_layout(target, layout):
    run = new_run(target)
    manifest = run.directory / f"run.{run.run_id}.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**body, "layout": layout}), encoding="utf-8")
    assert runfiles._manifest_of(run.directory)[0] == "foreign"
    with pytest.raises(runfiles.RunFilesError, match="another layout"):
        runfiles.load_run(run.run_id)
