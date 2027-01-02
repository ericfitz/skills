"""The resolver's joining, ``latest``, freeze rule, retention, snapshots, project data and publishing (#156)."""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import runfiles
from runfiles_fixtures import complete, install, new_run

NEED = "synthesis.json"
OWN = "resilience.json"
DAY = 24 * 60 * 60


@pytest.fixture(autouse=True)
def tick(monkeypatch):
    """Each run starts one second after the last, so ids sort in the order the test opens them."""
    clock = {"now": datetime(2026, 12, 6, 14, 0, 0, tzinfo=UTC)}

    def now():
        clock["now"] += timedelta(seconds=1)
        return clock["now"]

    monkeypatch.setattr(runfiles, "_now", now)


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "first")
    return path.resolve()


def commit(repo: Path) -> str:
    git(repo, "commit", "-q", "--allow-empty", "-m", "next")
    return git(repo, "rev-parse", "HEAD")


def cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, runfiles.__file__, *map(str, args)], capture_output=True, text=True, cwd=cwd, check=False
    )


def error_of(done) -> str:
    assert done.returncode == 2 and done.stdout == "", (done.returncode, done.stdout, done.stderr)
    return json.loads(done.stderr)["error"]


def age(path: Path, seconds: int = 2 * DAY) -> None:
    stamp = time.time() - seconds
    for entry in [*path.rglob("*"), path]:
        os.utime(entry, (stamp, stamp), follow_symlinks=False)


def surviving(target_root: Path) -> set[str]:
    return {p.name for p in (target_root / "runs").iterdir()}


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo")


def manifest_path(run) -> Path:
    return run.directory / f"run.{run.run_id}.json"


# ---------- joining by id ----------


def test_join_by_id_checks_target_and_ref(tmp_path, repo):
    other = make_repo(tmp_path / "other")
    first = git(repo, "rev-parse", "HEAD")
    run = new_run(repo, ref="main")
    wrong_target = error_of(cli("join", other, "--run", run.run_id))
    assert str(repo) in wrong_target and first in wrong_target and str(other) in wrong_target
    moved = commit(repo)
    wrong_ref = error_of(cli("join", repo, "--run", run.run_id, "--ref", "main"))
    assert first in wrong_ref and moved in wrong_ref
    assert runfiles.join_run(repo, run.run_id).run_id == run.run_id
    assert runfiles.join_run(repo, run.run_id).ref["commit"] == first


def test_join_prints_what_open_prints_and_the_database(repo):
    run = new_run(repo)
    done = cli("join", repo, "--run", run.run_id)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "run_id": run.run_id,
        "directory": str(run.directory),
        "target": str(repo),
        "ref": None,
        "scan_root": str(repo),
        "database": None,
    }


def test_join_rejects_an_unknown_need_or_lacks_key(repo):
    new_run(repo)
    assert "not-a-key.json" in error_of(cli("join", repo, "--run", "latest", "--need", "not-a-key.json"))
    assert "x.json" in error_of(cli("join", repo, "--run", "latest", "--lacks", "x.json"))


def test_only_join_takes_latest(repo):
    run = new_run(repo)
    for verb in ("path", "draft", "seal", "publish"):
        done = cli(verb, repo, "--run", "latest", "depscan.json")
        assert "latest" in error_of(done), verb
    assert run.directory.is_dir()


# ---------- latest ----------


def _newer_lacks_need(repo, newer):
    pass


def _newer_holds_a_draft_of_a_need(repo, newer):
    runfiles.claim_draft(newer, NEED)


def _newer_holds_a_sealed_own_file(repo, newer):
    install(newer, NEED, {})
    install(newer, OWN, {})


def _newer_holds_a_draft_of_the_own_file(repo, newer):
    install(newer, NEED, {})
    runfiles.claim_draft(newer, OWN)


@pytest.mark.parametrize(
    "arrange",
    [
        _newer_lacks_need,
        _newer_holds_a_draft_of_a_need,
        _newer_holds_a_sealed_own_file,
        _newer_holds_a_draft_of_the_own_file,
    ],
)
def test_latest_takes_the_newest_run_that_holds_every_need_and_lacks_its_own(repo, arrange):
    older = new_run(repo)
    install(older, NEED, {})
    newer = new_run(repo)
    arrange(repo, newer)
    chosen = runfiles.join_run(repo, "latest", need=[NEED], lacks=OWN)
    assert chosen.run_id == older.run_id


def test_latest_passes_over_a_run_for_another_target(tmp_path, repo):
    other = make_repo(tmp_path / "other")
    older = new_run(repo)
    install(older, NEED, {})
    install(new_run(other), NEED, {})
    assert runfiles.join_run(repo, "latest", need=[NEED]).run_id == older.run_id


def test_latest_passes_over_a_run_for_another_commit(repo):
    older = new_run(repo, ref="main")
    install(older, NEED, {})
    git(repo, "branch", "other")
    git(repo, "checkout", "-q", "other")
    commit(repo)
    git(repo, "checkout", "-q", "main")
    newer = new_run(repo, ref="other")
    install(newer, NEED, {})
    assert runfiles.join_run(repo, "latest", ref="main", need=[NEED]).run_id == older.run_id


def test_latest_with_ref_matches_on_the_commit(repo):
    run = new_run(repo, ref="main")
    install(run, NEED, {})
    assert runfiles.join_run(repo, "latest", ref="main", need=[NEED]).run_id == run.run_id
    commit(repo)  # main moves
    with pytest.raises(runfiles.RunFilesError, match="no run for"):
        runfiles.join_run(repo, "latest", ref="main", need=[NEED])
    with pytest.raises(runfiles.RunFilesError, match="no run for"):
        runfiles.join_run(repo, "latest", need=[NEED])  # a ref run is not a run of the working tree


def test_the_same_commit_under_another_ref_name_joins_the_run(repo):
    run = new_run(repo, ref="main")
    install(run, NEED, {})
    assert runfiles.join_run(repo, "latest", ref="HEAD").run_id == run.run_id


def test_latest_with_none_exits_2_naming_what_is_missing(repo):
    new_run(repo)
    message = error_of(cli("join", repo, "--run", "latest", "--need", NEED, "--need", "depscan.json", "--lacks", OWN))
    assert NEED in message and "depscan.json" in message and OWN in message and "start a new run" in message


def test_latest_with_no_root_at_all_is_the_same_error(repo):
    assert "no run for" in error_of(cli("join", repo, "--run", "latest", "--need", NEED))


def test_a_rendering_owner_is_not_filtered_by_lacks(repo):
    run = new_run(repo)
    runfiles.write_text(run, "run-report.html", "<html></html>")
    assert runfiles.join_run(repo, "latest", lacks="run-report.html").run_id == run.run_id


def _no_manifest(run):
    manifest_path(run).unlink()


def _unparseable(run):
    manifest_path(run).write_text("{", encoding="utf-8")


def _foreign_layout(run):
    manifest_path(run).write_text(json.dumps({"layout": 99, "run_id": run.run_id}), encoding="utf-8")


def _other_run_id(run):
    body = json.loads(manifest_path(run).read_text(encoding="utf-8"))
    body["run_id"] = "20200101T000000Z-aaaaaa"
    manifest_path(run).write_text(json.dumps(body), encoding="utf-8")


@pytest.mark.parametrize("damage", [_no_manifest, _unparseable, _foreign_layout, _other_run_id])
def test_latest_passes_over_a_run_that_is_not_ours(repo, damage):
    older = new_run(repo)
    newer = new_run(repo)
    damage(newer)
    assert runfiles.join_run(repo, "latest").run_id == older.run_id
    assert not list(newer.directory.glob("plugin.*"))  # a run passed over is not written to


def test_naming_a_foreign_layout_is_an_error_with_a_remedy(repo):
    run = new_run(repo)
    _foreign_layout(run)
    message = error_of(cli("join", repo, "--run", run.run_id))
    assert run.run_id in message and "update the plugin or start a new run" in message


def test_a_sealed_file_appearing_between_two_calls_is_seen(repo):
    run = new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match="no run for"):
        runfiles.join_run(repo, "latest", need=[NEED])
    install(run, NEED, {})
    assert runfiles.join_run(repo, "latest", need=[NEED]).run_id == run.run_id


# ---------- freeze rule ----------


def test_script_write_is_refused_once_a_derived_contract_exists(repo):
    run = new_run(repo)
    path = install(run, "depscan.json", {})
    install(run, "resilience.json", {})
    before = path.read_bytes()
    with pytest.raises(runfiles.RunFilesError, match=r"resilience\.json"):
        runfiles.write_json(run, "depscan.json", complete("depscan.json", {"scan_version": "other"}), force=True)
    assert path.read_bytes() == before


def test_the_freeze_names_every_derived_file(repo):
    run = new_run(repo)
    install(run, "depscan.json", {})
    install(run, "synthesis.json", {})
    install(run, "resilience.json", {})
    install(run, "stack.json", {})  # nothing is derived from stack
    with pytest.raises(runfiles.RunFilesError) as caught:
        runfiles.write_json(run, "depscan.json", complete("depscan.json"), force=True)
    assert "resilience.json" in str(caught.value) and "synthesis.json" in str(caught.value)
    runfiles.write_json(run, "stack.json", complete("stack.json", {"primary_language": "go"}), force=True)


def test_renderings_freeze_nothing(repo):
    run = new_run(repo)
    runfiles.write_text(run, "resilience.html", "<html></html>")
    runfiles.write_json(run, "resilience.json", complete("resilience.json", {"target": "first"}))
    runfiles.write_json(run, "resilience.json", complete("resilience.json", {"target": "second"}), force=True)
    # a rendering may always be rewritten, even with a derived contract present
    runfiles.write_json(run, "summaries.json", complete("summaries.json", {"headline": "one"}))
    runfiles.write_json(run, "summaries.json", complete("summaries.json", {"headline": "two"}))


# ---------- retention ----------


def old_runs(target, count):
    runs = [new_run(target) for _ in range(count)]
    for run in runs:
        age(run.directory)
    return runs


def test_open_keeps_the_five_newest_runs_of_its_target(tmp_path, repo):
    other = make_repo(tmp_path / "other")
    mine = old_runs(repo, 7)
    theirs = old_runs(other, 3)
    new = new_run(repo)
    left = surviving(new.root)
    assert left == {r.run_id for r in mine[-4:]} | {r.run_id for r in theirs} | {new.run_id}
    assert new.unpruned == ()


def test_nothing_modified_in_the_last_24_hours_is_pruned(repo):
    runs = [new_run(repo) for _ in range(7)]
    new = new_run(repo)
    assert surviving(new.root) == {r.run_id for r in runs} | {new.run_id}


def test_a_run_touched_inside_24_hours_survives_among_old_ones(repo):
    runs = old_runs(repo, 7)
    age(runs[0].directory, seconds=DAY // 2)
    new = new_run(repo)
    assert runs[0].run_id in surviving(new.root)
    assert runs[1].run_id not in surviving(new.root)


def test_a_directory_without_a_manifest_is_pruned_and_a_foreign_layout_never(repo):
    first = new_run(repo)
    runs = first.root / "runs"
    bare = runs / "20200101T000000Z-aaaaaa"
    bare.mkdir(mode=0o700)
    (bare / "half.json").write_text("{}", encoding="utf-8")
    foreign = runs / "20200101T000001Z-bbbbbb"
    foreign.mkdir(mode=0o700)
    (foreign / "run.20200101T000001Z-bbbbbb.json").write_text(json.dumps({"layout": 99}), encoding="utf-8")
    garbage = runs / "20200101T000002Z-cccccc"
    garbage.mkdir(mode=0o700)
    (garbage / "run.20200101T000002Z-cccccc.json").write_text("{", encoding="utf-8")
    for directory in (bare, foreign, garbage):
        age(directory)
    new_run(repo)
    assert not bare.exists() and not garbage.exists()
    assert foreign.is_dir()


def _planted_run(root: Path, name: str, body: dict) -> Path:
    directory = root / "runs" / name
    directory.mkdir(mode=0o700)
    (directory / f"run.{name}.json").write_text(json.dumps(body), encoding="utf-8")
    return directory


def test_a_manifest_naming_another_run_is_pruned_when_old_and_kept_when_recent(repo):
    first = new_run(repo)
    old = _planted_run(
        first.root, "20200101T000000Z-aaaaaa", {"layout": runfiles.LAYOUT, "run_id": "20200101T000009Z-zzzzzz"}
    )
    recent = _planted_run(
        first.root, "20200101T000001Z-bbbbbb", {"layout": runfiles.LAYOUT, "run_id": "20200101T000009Z-zzzzzz"}
    )
    foreign = _planted_run(first.root, "20200101T000002Z-cccccc", {"layout": 99, "run_id": "20200101T000009Z-zzzzzz"})
    age(old)
    age(foreign)
    age(recent, seconds=3600)
    new = new_run(repo)
    assert not old.exists() and new.unpruned == ()
    assert recent.is_dir() and foreign.is_dir()


def test_a_symlink_named_like_a_run_id_is_not_followed_by_prune(tmp_path, repo):
    first = new_run(repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    os.chmod(outside / "keep.txt", 0o400)
    os.chmod(outside, 0o500)
    link = first.root / "runs" / "20200101T000000Z-aaaaaa"
    link.symlink_to(outside, target_is_directory=True)
    stamp = time.time() - 2 * DAY
    os.utime(link, (stamp, stamp), follow_symlinks=False)
    os.utime(outside / "keep.txt", (stamp, stamp))
    os.utime(outside, (stamp, stamp))  # old enough that only the symlink check keeps prune away
    try:
        new_run(repo)
        assert link.is_symlink()
        assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"
        assert stat.S_IMODE(os.stat(outside / "keep.txt").st_mode) == 0o400
        assert stat.S_IMODE(os.stat(outside).st_mode) == 0o500
    finally:
        os.chmod(outside, 0o700)


def test_a_symlink_inside_a_doomed_run_is_not_followed(tmp_path, repo):
    runs = old_runs(repo, 7)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "keep.txt"
    secret.write_text("keep", encoding="utf-8")
    os.chmod(secret, 0o400)
    os.chmod(outside, 0o500)
    (runs[0].directory / "escape").symlink_to(outside, target_is_directory=True)
    (runs[0].directory / "escape-file").symlink_to(secret)
    age(runs[0].directory)
    try:
        new = new_run(repo)
        assert not runs[0].directory.exists() and new.unpruned == ()
        assert secret.read_text(encoding="utf-8") == "keep"
        assert stat.S_IMODE(os.stat(secret).st_mode) == 0o400
        assert stat.S_IMODE(os.stat(outside).st_mode) == 0o500
    finally:
        os.chmod(outside, 0o700)


def _prune_worker(root, target, barrier, results):
    try:
        barrier.wait(timeout=30)
        results.put(runfiles.prune(Path(root), Path(target)))
    except BaseException as exc:  # reported to the parent, which fails the test
        results.put(f"{type(exc).__name__}: {exc}")


def populate(run, count=200):
    """``count`` files under the run's scratch, in a few directories, so a prune of it takes many steps."""
    for number in range(count):
        folder = run.directory / "work" / "x" / f"d{number % 5}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"f{number}").write_text("x", encoding="utf-8")


def test_two_processes_pruning_one_root_at_once_both_succeed(repo):
    runs = [new_run(repo) for _ in range(8)]
    for run in runs:
        populate(run)
        age(run.directory)
    root = runs[0].root
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2, timeout=30)
    results = context.Queue()
    procs = [context.Process(target=_prune_worker, args=(str(root), str(repo), barrier, results)) for _ in range(2)]
    try:
        for proc in procs:
            proc.start()
        got = [results.get(timeout=60) for _ in procs]
        for proc in procs:
            proc.join(timeout=30)
    finally:
        for proc in procs:
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=10)
    assert got == [[], []]
    assert surviving(root) == {r.run_id for r in runs[-5:]}


def test_a_directory_without_a_manifest_that_is_recent_is_kept(repo):
    first = new_run(repo)
    bare = first.root / "runs" / "20200101T000000Z-aaaaaa"
    bare.mkdir(mode=0o700)
    new_run(repo)
    assert bare.is_dir()


def test_a_prune_failure_never_fails_open(repo, monkeypatch, capsys):
    old_runs(repo, 7)
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError("busy")))
    new = new_run(repo)
    assert new.run_id and len(new.unpruned) == 3 and all("busy" in entry for entry in new.unpruned)
    assert runfiles.main(["open", str(repo), "--skill", "discover:stack"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert len(info["unpruned"]) >= 3


def _vanishing_rmtree(monkeypatch, times):
    """``shutil.rmtree`` that fails ``times`` times as an older Python does when another prune deletes under it."""
    real, calls = shutil.rmtree, []

    def rmtree(path, *args, **kwargs):
        calls.append(path)
        if len(calls) <= times:
            real(path)  # the other pruner got part of the way; the directory is gone only at its end
            os.mkdir(path)
            raise FileNotFoundError(2, "No such file or directory", "f72")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    return calls


def test_a_prune_that_loses_a_race_to_another_retries_and_reports_nothing(repo, monkeypatch):
    runs = old_runs(repo, 3)
    calls = _vanishing_rmtree(monkeypatch, 4)
    failed: list[str] = []
    assert runfiles._remove(runs[-1].directory, failed) is True
    assert failed == [] and not runs[-1].directory.exists()
    assert len(calls) == 5


def test_a_prune_that_keeps_losing_the_race_gives_up_and_names_the_path(repo, monkeypatch):
    runs = old_runs(repo, 3)
    calls = _vanishing_rmtree(monkeypatch, 99)
    failed: list[str] = []
    assert runfiles._remove(runs[-1].directory, failed) is False
    assert len(calls) == 5 and len(failed) == 1 and str(runs[-1].directory) in failed[0]


def test_a_run_another_prune_already_deleted_is_not_a_failure(repo, monkeypatch):
    old_runs(repo, 7)
    real = shutil.rmtree

    def raced(path, *args, **kwargs):
        real(path)
        raise FileNotFoundError(path)

    monkeypatch.setattr(shutil, "rmtree", raced)
    assert new_run(repo).unpruned == ()


def test_pruning_from_a_half_deleted_runs_leftovers(repo):
    runs = old_runs(repo, 7)
    victim = runs[0].directory
    manifest_path(runs[0]).unlink()  # a prune died after removing the manifest
    age(victim)
    new = new_run(repo)
    assert not victim.exists() and new.unpruned == ()


def test_open_never_touches_what_is_not_a_run(repo):
    first = new_run(repo)
    stray = first.root / "runs" / "notes"
    stray.mkdir(mode=0o700)
    age(stray)
    new_run(repo)
    assert stray.is_dir()


# ---------- snapshots ----------


def test_a_snapshot_lives_while_a_manifest_names_its_commit(repo):
    first = new_run(repo, ref="main")
    second = new_run(repo, ref="main")
    snapshot = runfiles.snapshot_dir(first)
    assert snapshot == runfiles.snapshot_dir(second) and snapshot.parent == first.root / "snapshots"
    snapshot.mkdir(parents=True)
    (snapshot / "file.txt").write_text("x", encoding="utf-8")
    (snapshot / "file.txt").chmod(0o400)
    snapshot.chmod(0o500)  # depscan leaves a snapshot read-only
    age(first.directory)
    for _ in range(5):  # five newer runs push the first beyond the retained five
        new_run(repo)
    assert not first.directory.exists() and second.directory.is_dir()
    assert snapshot.is_dir(), "the second run still names the commit"
    age(second.directory)
    age(snapshot)
    for _ in range(5):
        new_run(repo)
    assert not second.directory.exists()
    assert not snapshot.exists(), "no run names the commit any more"


def test_an_unnamed_snapshot_changed_inside_24_hours_is_kept(repo):
    run = new_run(repo)
    snapshot = run.root / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True)
    (snapshot / "file.txt").write_text("x", encoding="utf-8")
    assert runfiles.prune(run.root, repo) == []
    assert snapshot.is_dir(), "a ref run may have been opened since the manifests were scanned"
    age(snapshot)
    assert runfiles.prune(run.root, repo) == []
    assert not snapshot.exists()


def test_open_run_fails_cleanly_when_the_runs_directory_vanishes(repo, monkeypatch):
    monkeypatch.setattr(runfiles, "_vet_runs", lambda base, *, create: None)
    with pytest.raises(runfiles.RunFilesError, match="runs"):
        new_run(repo)


def test_a_snapshot_name_that_is_not_a_commit_is_left_alone(repo):
    run = new_run(repo)
    staging = run.root / "snapshots" / ".staging-123"
    staging.mkdir(parents=True)
    runfiles.prune(run.root, repo)
    assert staging.is_dir()


def test_a_run_without_a_ref_has_no_snapshot(repo):
    with pytest.raises(runfiles.RunFilesError, match="no ref"):
        runfiles.snapshot_dir(new_run(repo))


def test_scan_root_is_the_snapshot_for_a_ref_run(repo):
    run = new_run(repo, ref="main")
    assert run.scan_root == runfiles.snapshot_dir(run)
    assert runfiles.load_run(run.run_id).scan_root == runfiles.snapshot_dir(run)
    assert new_run(repo).scan_root == repo


def test_open_with_ref_records_name_and_commit(repo):
    done = cli("open", repo, "--ref", "main", "--skill", "discover:stack")
    assert done.returncode == 0, done.stderr
    info = json.loads(done.stdout)
    assert info["ref"] == {"name": "main", "commit": git(repo, "rev-parse", "HEAD")}
    manifest = json.loads(Path(info["directory"], f"run.{info['run_id']}.json").read_text(encoding="utf-8"))
    assert manifest["ref"] == info["ref"]


def test_an_unknown_ref_exits_2(repo):
    message = error_of(cli("open", repo, "--ref", "no-such-branch", "--skill", "discover:stack"))
    assert "no-such-branch" in message


# ---------- project data ----------


def test_project_data_is_under_dot_local_of_the_top_level(repo):
    sub = repo / "pkg" / "inner"
    sub.mkdir(parents=True)
    run = new_run(sub)
    path = runfiles.write_project_json(run, "chaos-plan.json", {"plan": 1})
    assert path == repo / ".local" / "chaos" / f"chaos-plan.{run.run_id}.json"
    assert runfiles.project_path(sub, "chaos-plan.json", run.run_id) == path
    assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == run.run_id
    assert (path.stat().st_mode & 0o777) == 0o644


def test_dot_local_falls_back_to_the_main_checkout_in_a_linked_worktree(tmp_path, repo):
    (repo / ".local").mkdir()
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked), "-b", "side")
    linked = linked.resolve()
    assert runfiles.local_dir(linked, "chaos") == repo / ".local" / "chaos"
    shutil.rmtree(repo / ".local")
    assert runfiles.local_dir(linked, "chaos") == linked / ".local" / "chaos"
    assert not (linked / ".local").exists()  # naming it creates nothing


def test_without_git_the_target_is_the_directory_given(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert runfiles.local_dir(plain, "chaos") == plain / ".local" / "chaos"


def test_project_latest_is_the_newest_id_in_the_directory(repo):
    runs = [new_run(repo) for _ in range(3)]
    for run in (runs[1], runs[0], runs[2]):
        runfiles.write_project_json(run, "chaos-plan.json", {})
    runfiles.write_text(runs[0], "chaos-plan.html", "<html></html>")
    assert runfiles.project_latest(repo, "chaos-plan.json") == runs[2].run_id
    assert runfiles.read_project_json(repo, "chaos-plan.json", "latest")["run_id"] == runs[2].run_id
    assert runfiles.read_project_json(repo, "chaos-plan.json", runs[0].run_id)["run_id"] == runs[0].run_id
    empty = runfiles.local_dir(repo, "chaos")
    for plan in empty.glob("chaos-plan.*.json"):
        plan.unlink()
    with pytest.raises(runfiles.RunFilesError, match=r"chaos-plan\.json"):
        runfiles.project_latest(repo, "chaos-plan.json")


def test_a_project_file_must_agree_with_its_name(repo):
    named, inside = "20261206T141503Z-3fa9c1", "20261206T141503Z-aaaaaa"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"run_id": inside}), encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError) as caught:
        runfiles.read_project_json(repo, "chaos-plan.json", named)
    assert named in str(caught.value) and inside in str(caught.value)
    path.write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="None"):
        runfiles.read_project_json(repo, "chaos-plan.json", named)
    with pytest.raises(runfiles.RunFilesError, match="does not exist"):
        runfiles.read_project_json(repo, "chaos-plan.json", "20261206T141503Z-bbbbbb")


def test_project_functions_refuse_a_run_file_and_a_bad_id(repo):
    run = new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match="not project data"):
        runfiles.project_path(repo, "synthesis.json", run.run_id)
    with pytest.raises(runfiles.RunFilesError, match="not project data"):
        runfiles.write_project_json(run, "synthesis.json", {})
    with pytest.raises(runfiles.RunFilesError, match="not a run id"):
        runfiles.project_path(repo, "chaos-plan.json", "../x")
    with pytest.raises(runfiles.RunFilesError, match="not a permitted file"):
        runfiles.project_latest(repo, "other.json")


def test_read_project_json_consults_the_pairing_column(repo, monkeypatch):
    """A project row reads by provenance; a row whose pairing is not provenance is refused before any read."""
    run = new_run(repo)
    runfiles.write_project_json(run, "chaos-plan.json", {})
    assert runfiles.read_project_json(repo, "chaos-plan.json", run.run_id)["run_id"] == run.run_id
    row = runfiles.TABLE["chaos-plan.json"]
    monkeypatch.setitem(runfiles.TABLE, "chaos-plan.json", row._replace(pairing="run"))
    with pytest.raises(runfiles.RunFilesError, match=r"paired by run.*read_json"):
        runfiles.read_project_json(repo, "chaos-plan.json", run.run_id)


def test_every_project_row_is_provenance_and_no_run_row_is():
    for key, row in runfiles.TABLE.items():
        project = row.home.startswith("project:")
        assert (row.pairing == "provenance") == project, key


def test_a_project_text_file_is_written_for_a_run_that_is_gone(repo):
    run = new_run(repo)
    runfiles.write_project_json(run, "chaos-plan.json", {})
    shutil.rmtree(run.directory)
    path = runfiles.write_project_text_for(repo, "chaos-plan.html", run.run_id, "<html>1</html>")
    assert path == repo / ".local" / "chaos" / f"chaos-plan.{run.run_id}.html"
    assert (path.stat().st_mode & 0o777) == 0o644
    runfiles.write_project_text_for(repo, "chaos-plan.html", run.run_id, "<html>2</html>")  # a rendering is replaced
    assert path.read_text(encoding="utf-8") == "<html>2</html>"
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".")]


def test_write_project_text_for_refuses_a_contract_a_run_file_and_a_bad_id(repo):
    run_id = "20261206T141503Z-3fa9c1"
    with pytest.raises(runfiles.RunFilesError, match="JSON contract"):
        runfiles.write_project_text_for(repo, "chaos-plan.json", run_id, "{}")
    with pytest.raises(runfiles.RunFilesError, match="not project data"):
        runfiles.write_project_text_for(repo, "resilience.html", run_id, "x")
    with pytest.raises(runfiles.RunFilesError, match="not a run id"):
        runfiles.write_project_text_for(repo, "chaos-plan.html", "../x", "x")
    assert not (repo / ".local").exists()


def test_cli_target_is_the_given_directory_or_the_top_level_of_the_working_directory(repo, monkeypatch):
    sub = repo / "pkg"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert runfiles.cli_target(None) == repo
    assert runfiles.cli_target("..") == repo
    assert runfiles.cli_target(".") == sub
    with pytest.raises(runfiles.RunFilesError, match="not a directory"):
        runfiles.cli_target("nowhere")


def test_project_data_is_never_pruned(repo):
    runs = [new_run(repo) for _ in range(7)]
    plans = [runfiles.write_project_json(run, "chaos-plan.json", {}) for run in runs]
    for run, plan in zip(runs, plans, strict=True):
        age(run.directory)
        age(plan)
    new = new_run(repo)
    assert all(plan.is_file() for plan in plans)
    assert not runs[0].directory.exists() and new.directory.is_dir()


def test_a_profile_name_is_never_a_path_and_a_good_one_is_under_local(repo):
    assert runfiles.profile_path(repo, "lab-1") == repo / ".local" / "chaos" / "profiles" / "lab-1.json"


@pytest.mark.parametrize("name", ["../x", "/abs", "A", "", "a/b", "a\n", "-a", ".hidden"])
def test_a_profile_name_is_never_a_path(repo, name, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a path was built")

    monkeypatch.setattr(runfiles, "local_dir", forbidden)
    with pytest.raises(runfiles.RunFilesError, match="profile name"):
        runfiles.profile_path(repo, name)


def test_two_opens_of_one_target_do_not_interact(repo):
    first, second = new_run(repo), new_run(repo)
    one = runfiles.write_json(first, "stack.json", complete("stack.json", {"primary_language": "go"}))
    two = runfiles.write_json(second, "stack.json", complete("stack.json", {"primary_language": "c"}))
    assert one != two and one.parent != two.parent
    assert runfiles.read_json(first, "stack.json")["primary_language"] == "go"
    assert runfiles.read_json(second, "stack.json")["run_id"] == second.run_id


# ---------- publishing ----------


def test_publish_copies_the_run_file_to_its_fixed_path(repo):
    run = new_run(repo)
    runfiles.write_text(run, "dependencies.md", f"run {run.run_id}\nbody\n")
    published = runfiles.publish(run, "dependencies.md")
    assert published == repo / "docs" / "dependencies.md"
    assert published.read_text(encoding="utf-8") == f"run {run.run_id}\nbody\n"
    assert (published.stat().st_mode & 0o777) == 0o644


def test_publish_from_the_cli_prints_the_path_or_nothing(repo):
    run = new_run(repo)
    runfiles.write_text(run, "journeys.md", f"run {run.run_id}\nbody\n")
    first = cli("publish", repo, "--run", run.run_id, "journeys.md")
    assert first.returncode == 0 and first.stdout.strip() == str(repo / "docs" / "journeys.md")
    again = cli("publish", repo, "--run", run.run_id, "journeys.md")
    assert again.returncode == 0 and again.stdout == ""


def test_publish_leaves_a_document_alone_when_only_the_id_differs(repo):
    first, second = new_run(repo), new_run(repo)
    runfiles.write_text(first, "dependencies.md", f"run {first.run_id}\nbody\n")
    runfiles.write_text(second, "dependencies.md", f"run {second.run_id}\nbody\n")
    published = runfiles.publish(first, "dependencies.md")
    assert published is not None
    os.utime(published, (1_000_000_000, 1_000_000_000))
    before = (published.read_bytes(), published.stat().st_mtime)
    assert runfiles.publish(second, "dependencies.md") is None
    assert (published.read_bytes(), published.stat().st_mtime) == before
    runfiles.write_text(second, "dependencies.md", f"run {second.run_id}\nchanged\n", force=True)
    assert runfiles.publish(second, "dependencies.md") == published
    assert "changed" in published.read_text(encoding="utf-8")


def test_a_ref_run_never_publishes(repo):
    run = new_run(repo, ref="main")
    runfiles.write_text(run, "dependencies.md", "x\n")
    assert runfiles.publish(run, "dependencies.md") is None
    assert not (repo / "docs").exists()


def test_publish_needs_a_sealed_file_and_a_published_row(repo):
    run = new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match="not sealed"):
        runfiles.publish(run, "dependencies.md")
    with pytest.raises(runfiles.RunFilesError, match="no published path"):
        runfiles.publish(run, "stack.json")
    with pytest.raises(runfiles.RunFilesError, match="not a permitted file"):
        runfiles.publish(run, "../docs/x.md")


def test_publish_refuses_a_docs_directory_that_leaves_the_target(tmp_path, repo):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / "docs").symlink_to(elsewhere)
    run = new_run(repo)
    runfiles.write_text(run, "dependencies.md", "x\n")
    with pytest.raises(runfiles.RunFilesError, match="outside the target"):
        runfiles.publish(run, "dependencies.md")
    assert not list(elsewhere.iterdir())


# ---------- runs directory ----------


def test_a_symlinked_runs_directory_is_refused(tmp_path, repo):
    run = new_run(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (run.root / "runs").rename(run.root / "moved")
    (run.root / "runs").symlink_to(elsewhere)
    for call in (
        lambda: new_run(repo),
        lambda: runfiles.load_run(run.run_id),
        lambda: runfiles.join_run(repo, "latest"),
    ):
        with pytest.raises(runfiles.RunFilesError, match=rf"{re.escape(str(run.root / 'runs'))} is a symlink"):
            call()
    assert not list(elsewhere.iterdir())


DEEP = "[" * 100000 + "]" * 100000


def test_a_manifest_nested_too_deep_is_one_resolver_error_and_is_passed_over(repo):
    older = new_run(repo)
    newer = new_run(repo)
    manifest_path(newer).write_text(DEEP, encoding="utf-8")
    assert runfiles.join_run(repo, "latest").run_id == older.run_id
    with pytest.raises(runfiles.RunFilesError, match="unreadable"):
        runfiles.load_run(newer.run_id)
    assert runfiles._manifest_of(newer.directory)[0] == "unparseable"


def test_a_project_file_nested_too_deep_is_a_resolver_error(repo):
    named = "20261206T141503Z-3fa9c1"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    path.write_text(DEEP, encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not valid JSON"):
        runfiles.read_project_json(repo, "chaos-plan.json", named)


def test_a_plugin_record_or_manifest_nested_too_deep_is_handled(repo, tmp_path):
    run = new_run(repo)
    (run.directory / f"plugin.discover.{run.run_id}.json").write_text(DEEP, encoding="utf-8")
    assert runfiles.schema_path(run, "stack.json") is None
    plugin = tmp_path / "plug"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / ".claude-plugin").mkdir()
    (plugin / ".claude-plugin" / "plugin.json").write_text(DEEP, encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not a readable plugin manifest"):
        runfiles.plugin_of(plugin / "scripts" / "x.py")


def test_a_document_too_deep_to_serialize_is_a_resolver_error(repo):
    run = new_run(repo)
    nested = current = {}
    for _ in range(100000):
        current["a"] = {}
        current = current["a"]
    with pytest.raises(runfiles.RunFilesError, match="cannot be written"):
        runfiles.write_json(run, "stack.json", nested)


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_read_project_json_refuses_a_non_regular_file_without_blocking(repo, kind):
    named = "20261206T141503Z-3fa9c1"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    if kind == "fifo":
        os.mkfifo(path)
    else:
        path.mkdir()

    def _timeout(*_):
        raise TimeoutError("read blocked on a non-regular file")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)  # a read that blocks on the FIFO fails the test instead of hanging the suite
    try:
        with pytest.raises(runfiles.RunFilesError, match="not a regular file"):
            runfiles.read_project_json(repo, "chaos-plan.json", named)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_read_project_json_rejects_non_finite_numbers(repo, constant):
    named = "20261206T141503Z-3fa9c1"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    path.write_text(f'{{"run_id": "{named}", "x": {constant}}}', encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not valid JSON"):
        runfiles.read_project_json(repo, "chaos-plan.json", named)


# ---------- hostile reads: non-finite numbers, non-regular files, another run's content (Task 15) ----------


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_a_seal_rejects_non_finite_numbers(repo, constant):
    run = new_run(repo)
    draft = runfiles.claim_draft(run, "profile.json")
    draft.write_text(f'{{"run_id": "{run.run_id}", "x": {constant}}}', encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError, match="not valid JSON"):
        runfiles.seal(run, "profile.json")
    assert draft.exists() and not runfiles.sealed_path(run, "profile.json").exists()


def test_publish_refuses_a_non_regular_sealed_file_without_blocking(repo):
    run = new_run(repo)
    os.mkfifo(runfiles.sealed_path(run, "dependencies.md"))

    def _timeout(*_):
        raise TimeoutError("publish blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        with pytest.raises(runfiles.RunFilesError, match="not a regular file"):
            runfiles.publish(run, "dependencies.md")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert not (repo / "docs").exists()


def test_read_project_json_refuses_a_symlink(repo, tmp_path):
    named = "20261206T141503Z-3fa9c1"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    real = tmp_path / "real.json"
    real.write_text(f'{{"run_id": "{named}"}}', encoding="utf-8")
    path.symlink_to(real)
    with pytest.raises(runfiles.RunFilesError, match="not a regular file"):
        runfiles.read_project_json(repo, "chaos-plan.json", named)


@pytest.mark.parametrize("key", ["conventions.json", "critique.json", "state.json", "scenarios.json"])
def test_sealing_a_planning_contract_of_another_run_is_refused(repo, key):
    mine, other = new_run(repo), new_run(repo)
    runfiles.claim_draft(mine, key).write_text(json.dumps({"run_id": other.run_id}), encoding="utf-8")
    with pytest.raises(runfiles.RunFilesError) as raised:
        runfiles.seal(mine, key, validated_by="validate_contract.py")
    assert mine.run_id in str(raised.value) and other.run_id in str(raised.value)
    assert not runfiles.sealed_path(mine, key).exists()


def _guarded(call, message):
    def _timeout(*_):
        raise TimeoutError("blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        with pytest.raises(runfiles.RunFilesError, match=message):
            call()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.parametrize("key", ["syft.json", "dependencies.md"])
def test_a_sealed_read_refuses_a_fifo_without_blocking(repo, key):
    run = new_run(repo)
    os.mkfifo(runfiles.sealed_path(run, key))
    read = runfiles.read_json if key.endswith(".json") else runfiles.read_text
    _guarded(lambda: read(run, key), "not a regular file")


def test_a_sealed_read_refuses_a_symlink(repo, tmp_path):
    run = new_run(repo)
    target = tmp_path / "real.md"
    target.write_text("x", encoding="utf-8")
    runfiles.sealed_path(run, "dependencies.md").symlink_to(target)
    _guarded(lambda: runfiles.read_text(run, "dependencies.md"), "not a regular file")


def test_the_run_manifest_and_plugin_record_refuse_a_fifo_without_blocking(repo):
    run = new_run(repo)
    manifest = run.directory / runfiles._manifest_name(run.run_id)
    manifest.unlink()
    os.mkfifo(manifest)
    _guarded(lambda: runfiles.join_run(repo, run.run_id), "unreadable|not a regular")


def test_publish_refuses_a_symlink_at_the_published_path(repo, tmp_path):
    run = new_run(repo)
    runfiles.write_text(run, "dependencies.md", "# deps\n")
    destination = repo / "docs" / "dependencies.md"
    destination.parent.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("keep", encoding="utf-8")
    destination.symlink_to(outside)
    with pytest.raises(runfiles.RunFilesError, match="not a regular file"):
        runfiles.publish(run, "dependencies.md")
    assert outside.read_text(encoding="utf-8") == "keep"


def test_publish_refuses_a_fifo_at_the_published_path_without_blocking(repo):
    run = new_run(repo)
    runfiles.write_text(run, "dependencies.md", "# deps\n")
    destination = repo / "docs" / "dependencies.md"
    destination.parent.mkdir(parents=True)
    os.mkfifo(destination)
    _guarded(lambda: runfiles.publish(run, "dependencies.md"), "not a regular file")


# ---------- sibling scratch (#160) ----------


def _mtimes(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): p.lstat().st_mtime_ns for p in [root, *root.rglob("*")]}


def test_sibling_scratch_lists_the_other_runs_of_one_target_newest_first(repo):
    first = new_run(repo)
    second = new_run(repo)
    third = new_run(repo)
    runfiles.scratch(first, "run")
    runfiles.scratch(third, "run")
    assert runfiles.sibling_scratch(second, "run") == [
        (third.run_id, third.directory / "work" / "run"),
        (first.run_id, first.directory / "work" / "run"),
    ]
    assert runfiles.sibling_scratch(first, "run") == [(third.run_id, third.directory / "work" / "run")]
    assert runfiles.sibling_scratch(third, "run") == [(first.run_id, first.directory / "work" / "run")]


def test_sibling_scratch_leaves_out_what_is_not_a_sibling_of_this_target(tmp_path, repo):
    me = new_run(repo)
    elsewhere = new_run(make_repo(tmp_path / "other"))
    foreign = new_run(repo)
    bare = new_run(repo)
    linked_scratch = new_run(repo)
    for run in (elsewhere, foreign):
        runfiles.scratch(run, "run")
    _foreign_layout(foreign)
    (bare.directory / "work").mkdir(exist_ok=True)
    real = tmp_path / "real-scratch"
    real.mkdir()
    (linked_scratch.directory / "work").mkdir()
    (linked_scratch.directory / "work" / "run").symlink_to(real)
    (me.directory.parent / "not-a-run").mkdir()
    assert runfiles.sibling_scratch(me, "run") == []


def test_sibling_scratch_skips_a_directory_whose_name_is_not_a_run_id_even_with_a_manifest(repo):
    me = new_run(repo)
    real = new_run(repo)
    odd = "not-a-run"
    body = json.loads(manifest_path(real).read_text(encoding="utf-8"))
    body["run_id"] = odd  # a manifest that _read_run accepts under this name, so only the name check stops it
    (me.directory.parent / odd / "work" / "run").mkdir(parents=True)
    (me.directory.parent / odd / f"run.{odd}.json").write_text(json.dumps(body), encoding="utf-8")
    assert runfiles.sibling_scratch(me, "run") == []


def test_sibling_scratch_skips_a_run_directory_that_is_a_symlink(repo):
    me = new_run(repo)
    real = new_run(repo)
    runfiles.scratch(real, "run")
    alias_id = "20991231T000000Z-bbbbbb"
    body = json.loads(manifest_path(real).read_text(encoding="utf-8"))
    body["run_id"] = alias_id  # a manifest that _read_run accepts under the alias name, so only the link check stops it
    elsewhere = real.directory.parent.parent / "elsewhere"
    (elsewhere / "work" / "run").mkdir(parents=True)
    (elsewhere / f"run.{alias_id}.json").write_text(json.dumps(body), encoding="utf-8")
    (me.directory.parent / alias_id).symlink_to(elsewhere)
    assert runfiles.sibling_scratch(me, "run") == [(real.run_id, real.directory / "work" / "run")]


def test_sibling_scratch_skips_a_work_directory_that_is_a_symlink(tmp_path, repo):
    me = new_run(repo)
    other = new_run(repo)
    outside = tmp_path / "outside-work"
    (outside / "run").mkdir(parents=True)
    (other.directory / "work").symlink_to(outside)
    assert runfiles.sibling_scratch(me, "run") == []


def test_sibling_scratch_is_empty_when_the_runs_directory_cannot_be_listed(repo, monkeypatch):
    me = new_run(repo)

    def gone(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(runfiles.os, "listdir", gone)
    assert runfiles.sibling_scratch(me, "run") == []


def test_sibling_scratch_creates_and_touches_nothing(repo):
    first = new_run(repo)
    second = new_run(repo)
    runfiles.scratch(first, "run")
    runs = second.directory.parent
    before = (sorted(p.name for p in runs.iterdir()), _mtimes(runs))
    runfiles.sibling_scratch(second, "run")
    runfiles.sibling_scratch(second, "other-skill")
    assert (sorted(p.name for p in runs.iterdir()), _mtimes(runs)) == before
    assert not (second.directory / "work").exists()


@pytest.mark.parametrize("skill", ["a/b", "..", "", "A", None])
def test_sibling_scratch_checks_the_skill_name(repo, skill):
    run = new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match="bare skill name"):
        runfiles.sibling_scratch(run, skill)


# ---------- the file checked is the file read; dangling links; a bare top level (#158) ----------


def _lstat_says_regular(monkeypatch, path: Path, regular: Path) -> None:
    """``os.lstat(path)`` reports a regular file, as if the path were swapped for a link after the check."""
    real = os.lstat
    stand_in = real(regular)

    def lstat(candidate, *args, **kwargs):
        return stand_in if os.fspath(candidate) == os.fspath(path) else real(candidate, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)


def _swap(kind: str, path: Path, tmp_path: Path) -> None:
    if kind == "fifo":
        os.mkfifo(path)
    else:
        real = tmp_path / "real.bin"
        real.write_text("{}", encoding="utf-8")
        path.symlink_to(real)


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
def test_a_sealed_read_checks_the_descriptor_it_reads(repo, tmp_path, monkeypatch, kind):
    run = new_run(repo)
    path = runfiles.sealed_path(run, "syft.json")
    _swap(kind, path, tmp_path)
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    _lstat_says_regular(monkeypatch, path, plain)
    _guarded(lambda: runfiles.read_json(run, "syft.json"), "not a regular file")


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
def test_read_project_json_checks_the_descriptor_it_reads(repo, tmp_path, monkeypatch, kind):
    named = "20261206T141503Z-3fa9c1"
    path = runfiles.project_path(repo, "chaos-plan.json", named)
    path.parent.mkdir(parents=True)
    _swap(kind, path, tmp_path)
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    _lstat_says_regular(monkeypatch, path, plain)
    _guarded(lambda: runfiles.read_project_json(repo, "chaos-plan.json", named), "not a regular file")


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
@pytest.mark.parametrize("where", ["source", "destination"])
def test_publish_checks_the_descriptor_it_reads(repo, tmp_path, monkeypatch, kind, where):
    run = new_run(repo)
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    source = runfiles.sealed_path(run, "dependencies.md")
    destination = repo / "docs" / "dependencies.md"
    if where == "source":
        _swap(kind, source, tmp_path)
        swapped = source
    else:
        runfiles.write_text(run, "dependencies.md", "# deps\n")
        destination.parent.mkdir(parents=True)
        _swap(kind, destination, tmp_path)
        swapped = destination
    _lstat_says_regular(monkeypatch, swapped, plain)
    _guarded(lambda: runfiles.publish(run, "dependencies.md"), "not a regular file")


def test_a_dangling_symlink_in_the_project_data_path_is_named(repo, tmp_path):
    (repo / ".local").mkdir(exist_ok=True)
    link = repo / ".local" / "chaos"
    link.symlink_to(tmp_path / "nowhere")
    run = new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match=rf"{re.escape(str(link))} is a dangling symlink"):
        runfiles.write_project_json(run, "chaos-plan.json", {"run_id": run.run_id})


@pytest.mark.parametrize("value", [".", "", "sub/.."])
def test_project_file_refuses_the_top_level(repo, value):
    with pytest.raises(
        runfiles.RunFilesError, match=rf"locales_dir is {re.escape(repr(value))}, the repository's top level"
    ):
        runfiles.project_file(repo, value, label="locales_dir")


@pytest.mark.parametrize("spelling", ["self", "sub/../self", "docs/up"])
def test_project_file_refuses_a_symlink_that_resolves_to_the_top_level(repo, spelling):
    (repo / "self").symlink_to(repo)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "up").symlink_to(repo)
    (repo / "sub").mkdir()
    with pytest.raises(runfiles.RunFilesError, match=r"locales_dir is .*the repository's top level"):
        runfiles.project_file(repo, spelling, label="locales_dir")


def test_project_file_still_returns_a_symlink_to_a_directory_inside(repo):
    (repo / "docs").mkdir()
    (repo / "alias").symlink_to(repo / "docs")
    assert runfiles.project_file(repo, "alias", label="x") == repo / "alias"


def test_project_file_still_returns_a_named_directory(repo):
    assert runfiles.project_file(repo, "docs", label="x") == repo / "docs"


# ---------- join latest: the root check and the kinds filter (#158) ----------


def test_latest_reports_a_root_inside_the_target_not_no_run(repo):
    inside = repo / "estack-root"
    runfiles.open_run(repo, skill="discover:synthesize", root=repo.parent / "outside")
    shutil.copytree(repo.parent / "outside", inside)  # runs that name this target, under a root inside it
    with pytest.raises(runfiles.RunFilesError, match="lies inside the target"):
        runfiles.join_run(repo, "latest", root=inside)
    with pytest.raises(runfiles.RunFilesError, match="lies inside the target"):
        runfiles.join_run(repo, "latest", root=repo / "not-yet-created")


def _older_with_contract_newer_without(repo, newer_key=None):
    older = new_run(repo)
    install(older, "stack.json", {})
    newer = new_run(repo, skill="test-api-fuzzing:run")
    runfiles.scratch(newer, "run")
    if newer_key is not None:
        runfiles.write_text(newer, newer_key, "plan", force=True)
    return older, newer


@pytest.mark.parametrize("newer_key", [None, "dedupe-plan.txt"])
def test_latest_with_kinds_skips_a_newer_run_without_a_contract(repo, newer_key):
    older, newer = _older_with_contract_newer_without(repo, newer_key)
    assert runfiles.join_run(repo, "latest").run_id == newer.run_id
    assert runfiles.join_run(repo, "latest", kinds=("contract",)).run_id == older.run_id


def test_latest_with_kinds_names_the_kind_when_no_run_qualifies(repo):
    new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match=r"no run for.*kind contract"):
        runfiles.join_run(repo, "latest", kinds=("contract",))


def test_an_explicit_run_id_ignores_kinds(repo):
    _, newer = _older_with_contract_newer_without(repo)
    assert runfiles.join_run(repo, newer.run_id, kinds=("contract",)).run_id == newer.run_id


def test_an_unknown_kind_is_refused(repo):
    new_run(repo)
    with pytest.raises(runfiles.RunFilesError, match="bogus"):
        runfiles.join_run(repo, "latest", kinds=("bogus",))


def test_join_cli_takes_a_repeatable_kind(repo):
    older, _ = _older_with_contract_newer_without(repo)
    done = cli("join", repo, "--run", "latest", "--kind", "contract", "--kind", "index")
    assert json.loads(done.stdout)["run_id"] == older.run_id
    assert "bogus" in error_of(cli("join", repo, "--run", "latest", "--kind", "bogus"))


# ---------- publish refuses non-regular destinations; the retention and layout minors (#158) ----------


def test_open_regular_never_takes_a_controlling_terminal(tmp_path, monkeypatch):
    flags = []
    real = os.open

    def spy(path, flag, *args, **kwargs):
        flags.append(flag)
        return real(path, flag, *args, **kwargs)

    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    monkeypatch.setattr(os, "open", spy)
    os.close(runfiles._open_regular(plain))
    assert flags and flags[0] & os.O_NOCTTY


def _bind_socket(directory: Path, name: str):
    """A bound AF_UNIX socket at ``directory/name``, bound by a relative name: a socket path is capped at 104 bytes."""
    import socket

    server = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    os.chdir(directory)
    try:
        server.bind(name)
    finally:
        os.chdir(cwd)
    return server


def test_publish_refuses_a_socket_at_the_destination_and_leaves_it(repo):
    run = new_run(repo)
    runfiles.write_text(run, "dependencies.md", "# deps\n")
    destination = repo / "docs" / "dependencies.md"
    destination.parent.mkdir()
    server = _bind_socket(destination.parent, "dependencies.md")
    try:
        assert stat.S_ISSOCK(os.lstat(destination).st_mode)
        with pytest.raises(runfiles.RunFilesError, match=r"dependencies\.md is not a regular file; refusing"):
            runfiles.publish(run, "dependencies.md")
        assert stat.S_ISSOCK(os.lstat(destination).st_mode)
    finally:
        server.close()


def test_a_socket_is_not_a_regular_file(tmp_path):
    server = _bind_socket(tmp_path, "sock")
    try:
        with pytest.raises(runfiles.NotRegularFile):
            runfiles._open_regular(tmp_path / "sock")
    finally:
        server.close()


def test_publish_judges_a_document_that_names_the_placeholder_changed(repo):
    first, second = new_run(repo), new_run(repo)
    runfiles.write_text(first, "dependencies.md", f"run {first.run_id}\nsee <run_id>\n")
    published = runfiles.publish(first, "dependencies.md")
    assert published is not None
    runfiles.write_text(second, "dependencies.md", "run <run_id>\nsee <run_id>\n")
    assert runfiles.publish(second, "dependencies.md") == published  # the content changed: it is written
    assert published.read_text(encoding="utf-8") == "run <run_id>\nsee <run_id>\n"


def test_differs_only_in_own_id_masks_one_id_and_not_a_literal_placeholder():
    own, other = "20261206T141503Z-3fa9c1", "20200101T000000Z-bbbbbb"
    old = "20200101T000001Z-aaaaaa"
    differs = runfiles._differs_only_in_own_id
    assert differs(f"run {old}\n".encode(), f"run {own}\n".encode(), own)
    assert differs(b"no id here\n", b"no id here\n", own)
    assert differs(f"a {old} b {other}\n".encode(), f"a {own} b {other}\n".encode(), own)
    assert not differs(f"a {old} b {other}\n".encode(), f"a {own} b {old}\n".encode(), own)  # a second id differs
    assert not differs(f"see {old}\n".encode(), b"see <run_id>\n", own)  # a literal placeholder is content
    assert not differs(b"see <run_id>\n", f"see {own}\n".encode(), own)
    assert not differs(f"see {old}\n".encode(), f"see {own} <run_id>\n".encode(), own)


def test_differs_only_in_own_id_masks_with_a_sentinel_found_in_neither_text():
    own, old = "20261206T141503Z-3fa9c1", "20200101T000001Z-aaaaaa"
    differs = runfiles._differs_only_in_own_id
    # texts that already hold the obvious sentinels must still compare by content
    for token in ("<run_id>", "<run_id-0>", "<run_id-1>"):
        assert differs(f"{token} {old}".encode(), f"{token} {own}".encode(), own)
        assert not differs(f"{token} {old}".encode(), f"{token} {token}".encode(), own)


def test_differs_only_in_own_id_tries_a_bounded_number_of_candidate_ids():
    own = "20261206T141503Z-3fa9c1"
    ids = [f"20200101T0000{n // 16:02d}Z-aaaa{n % 16:02x}" for n in range(runfiles._MAX_ID_CANDIDATES + 6)]
    existing = " ".join(ids).encode()
    new = " ".join([own, *ids[1:]]).encode()
    assert runfiles._differs_only_in_own_id(existing, new, own)  # the own id is the first found
    last = " ".join([*ids[:-1], own]).encode()
    assert not runfiles._differs_only_in_own_id(existing, last, own)  # past the bound: treated as changed


def test_a_project_text_write_names_a_leftover_claim(repo, monkeypatch):
    import errno as errno_

    def refuse(source, destination, **kwargs):
        raise OSError(errno_.EPERM, os.strerror(errno_.EPERM))

    monkeypatch.setattr(os, "link", refuse)
    run = new_run(repo)
    path = runfiles.project_path(repo, "cats-results.db", run.run_id)
    path.parent.mkdir(parents=True)
    claim = path.parent / f".claim-{path.name}"
    claim.write_bytes(b"")
    with pytest.raises(runfiles.RunFilesError, match=r"claimed by another writer or left by a killed one: .*\.claim-"):
        runfiles.write_project_text_for(repo, "cats-results.db", run.run_id, "rows", force=False)
    assert claim.exists() and not path.exists()


@pytest.mark.parametrize("layout", [True, float(runfiles.LAYOUT)])
def test_a_manifest_whose_layout_is_not_the_integer_one_is_never_pruned(repo, layout):
    first = new_run(repo)
    odd = _planted_run(first.root, "20200101T000003Z-dddddd", {"layout": layout, "run_id": "20200101T000009Z-zzzzzz"})
    age(odd)
    new_run(repo)
    assert odd.is_dir()


# ---------- #184: the plugin record's wait, and pins ----------


def _plugin_script(tmp_path, name="myplug"):
    plugin = tmp_path / "plug"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / ".claude-plugin").mkdir()
    (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    script = plugin / "scripts" / "tool.py"
    script.write_text("", encoding="utf-8")
    return script


def _no_hard_links(monkeypatch):
    import errno as errno_

    def refuse(source, destination, **kwargs):
        raise OSError(errno_.ENOTSUP, os.strerror(errno_.ENOTSUP))

    monkeypatch.setattr(os, "link", refuse)


def test_a_plugin_record_claimed_by_a_concurrent_session_is_waited_for(repo, tmp_path, monkeypatch):
    script = _plugin_script(tmp_path)
    run = new_run(repo)
    _no_hard_links(monkeypatch)
    record = run.directory / f"plugin.myplug.{run.run_id}.json"
    claim = run.directory / f".claim-{record.name}"
    claim.write_bytes(b"")
    sleeps = []

    def sleep(seconds):  # the other session finishes its write while this one waits
        sleeps.append(seconds)
        record.write_text("{}", encoding="utf-8")
        claim.unlink()

    monkeypatch.setattr(time, "sleep", sleep)
    assert runfiles.load_run(run.run_id, script=script, root=run.root).run_id == run.run_id
    assert len(sleeps) == 1 and record.is_file()


def test_a_plugin_record_whose_claim_stays_is_an_error_after_five_waits(repo, tmp_path, monkeypatch):
    script = _plugin_script(tmp_path)
    run = new_run(repo)
    _no_hard_links(monkeypatch)
    claim = run.directory / f".claim-plugin.myplug.{run.run_id}.json"
    claim.write_bytes(b"")
    sleeps = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    with pytest.raises(runfiles.RunFilesError, match=r"was still claimed after 5 waits \(0\.1 s\)") as caught:
        runfiles.load_run(run.run_id, script=script, root=run.root)
    assert str(claim) in str(caught.value)
    assert len(sleeps) == 5


def test_load_run_refuses_a_root_that_is_a_link_into_the_target(repo, tmp_path):
    run = runfiles.open_run(repo, skill="discover:synthesize", root=tmp_path / "outside")
    link = repo / "alias"  # the root itself may not be a link; its parent is one that leads outside the target
    link.symlink_to(run.root.parent, target_is_directory=True)
    with pytest.raises(runfiles.RunFilesError, match="lies inside the target"):
        runfiles.load_run(run.run_id, root=link / run.root.name)


def test_prune_reports_a_delete_that_fails_for_another_reason_without_retrying(repo, monkeypatch):
    first = new_run(repo)
    junk = _planted_run(
        first.root, "20200101T000000Z-aaaaaa", {"layout": runfiles.LAYOUT, "run_id": "20200101T000009Z-zzzzzz"}
    )
    age(junk)
    calls = []

    def rmtree(path, *args, **kwargs):
        calls.append(path)
        raise PermissionError(13, "denied")

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    failed = runfiles.prune(first.root, repo)
    assert len(failed) == 1 and str(junk) in failed[0]
    assert len(calls) == 1
