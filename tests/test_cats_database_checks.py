"""The checks made before an existing CATS results database is opened (#215)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cats_fixtures import CONFIG, ONE_RULE, cats_json, finished_wal_db
from catslib import parse, results, runner
from journal_fixture import plant_journal
from planted_fixture import plant_bare_shape

TOOL = Path(__file__).resolve().parent.parent / "test-api-fuzzing" / "scripts" / "cats_tool.py"
OLDER, NEWER = "20261201T000000Z-aaaaaa", "20261202T000000Z-bbbbbb"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / ".local" / "cats").mkdir(parents=True)
    (root / ".local" / "cats" / "config.yaml").write_text(CONFIG)
    (root / "openapi.json").write_text("{}")
    (root / "fp.yaml").write_text(ONE_RULE)
    git(root, "init", "-q")
    return root


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, timeout=60)


def database(repo, run_id):
    return finished_wal_db(results.results_dir(repo), run_id)


def cats(repo, *args):
    command = [sys.executable, str(TOOL), *args]
    return subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=60)


def victim_in(directory):
    victim = directory / "precious.txt"
    victim.write_text("the user's data")
    return victim


def test_classify_refuses_a_journal_that_names_a_file_to_delete(repo, tmp_path):
    db, victim = database(repo, OLDER), victim_in(tmp_path)
    plant_journal(db, victim)
    done = cats(repo, "classify", "--run", OLDER)
    assert victim.exists(), done.stderr
    assert done.returncode == 2 and "-journal" in done.stderr and "Traceback" not in done.stderr, done.stderr


def test_an_ordinary_run_still_classifies(repo):
    database(repo, OLDER)
    done = cats(repo, "classify", "--run", OLDER)
    assert done.returncode == 0 and "flagged: 1 / 1" in done.stdout, done.stderr


def test_parse_uses_nothing_planted_beside_the_database_it_makes(tmp_path):
    report = tmp_path / "report"
    report.mkdir()
    db, victim = tmp_path / "cats-results.db", victim_in(tmp_path)
    plant_journal(db, victim)
    for suffix in ("-wal", "-shm"):
        db.with_name(db.name + suffix).symlink_to(victim)
    parse.parse_report(report, db, {"run_id": OLDER})
    assert victim.read_text() == "the user's data"
    assert not any(db.with_name(db.name + suffix).exists() for suffix in ("-journal", "-wal", "-shm"))


@pytest.mark.parametrize("suffix", ["", "-journal"])
def test_a_tracked_database_is_not_taken(repo, suffix):
    database(repo, OLDER)  # an untracked run of the user's, which `latest` must not fall back to
    newer = database(repo, NEWER)
    results.point_latest(newer.parent, newer)
    tracked = newer.with_name(newer.name + suffix)
    tracked.touch()
    git(repo, "add", "-f", str(tracked))
    for args in (("--run", NEWER), ()):
        for command in ("classify", "query", "report"):
            done = cats(repo, command, *args)
            assert done.returncode == 2 and not done.stdout, done.stdout
            assert tracked.name in done.stderr and "git rm --cached" in done.stderr, done.stderr
            assert "--run <id>" in done.stderr, done.stderr


@pytest.mark.parametrize("where", [".local/cats/results", ".local"])
def test_a_directory_shaped_like_a_repository_changes_nothing(repo, tmp_path, where):
    db = database(repo, OLDER)
    ran = plant_bare_shape(repo / where, tmp_path)
    git(repo, "add", "-f", ".local")
    assert db.name in subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True).stdout
    done = cats(repo, "query", "--run", OLDER)
    assert not ran.exists(), done.stderr
    assert done.returncode == 2 and "git rm --cached" in done.stderr, done.stderr


def test_a_tracked_name_the_file_system_folds_is_refused(repo):
    db = database(repo, OLDER)
    folded = db.with_name(db.name.replace("s", "\u017f"))
    db.rename(folded)
    if not db.exists():
        pytest.skip("this file system keeps the two spellings apart")
    git(repo, "add", "-f", ".local")
    done = cats(repo, "query", "--run", OLDER)
    assert done.returncode == 2 and "git rm --cached" in done.stderr, done.stderr


def test_git_failing_inside_a_repository_is_refused(repo):
    database(repo, OLDER)
    (repo / ".git" / "index").write_bytes(b"not an index")
    done = cats(repo, "query", "--run", OLDER)
    assert done.returncode == 2 and "cannot say" in done.stderr and "Traceback" not in done.stderr, done.stderr


def test_a_link_is_not_opened_read_write(repo):
    db = database(repo, OLDER)
    link = db.with_name("link.db")
    link.symlink_to(db)
    with pytest.raises(results.ResultsError, match="not a regular file"):
        results.open_read_write(link)


def test_a_tracked_file_in_a_directory_that_cannot_be_searched_is_passed_over(repo):
    database(repo, OLDER)
    kept = repo / "volume" / "keep"
    kept.parent.mkdir()
    kept.touch()
    git(repo, "add", str(kept))
    kept.parent.chmod(0)
    try:
        done = cats(repo, "query", "--run", OLDER)
    finally:
        kept.parent.chmod(0o700)
    assert done.returncode == 0, done.stderr


def raw_report(repo, run_id):
    raw = results.raw_dir(repo, run_id)
    raw.mkdir(parents=True)
    (raw / "Test1.json").write_text(json.dumps(cats_json()))
    return raw


def test_parse_refuses_a_raw_report_git_tracks(repo):
    raw = raw_report(repo, OLDER)
    git(repo, "add", "-f", str(raw / "Test1.json"))
    done = cats(repo, "parse", "--run", OLDER)
    assert done.returncode == 2 and not done.stdout, done.stdout
    assert "git rm -r --cached" in done.stderr and "Test1.json" in done.stderr, done.stderr


def test_parse_takes_an_untracked_raw_report(repo):
    raw_report(repo, OLDER)
    done = cats(repo, "parse", "--run", OLDER)
    assert done.returncode == 0 and "processed: 1" in done.stdout, done.stderr


def test_parse_refuses_a_tracked_link_as_the_raw_report(repo):
    raw = raw_report(repo, NEWER)
    link = raw.with_name(raw.name.replace(NEWER, OLDER))
    link.symlink_to(raw.name)
    git(repo, "add", "-f", str(link))
    done = cats(repo, "parse", "--run", OLDER)
    assert done.returncode == 2 and "git tracks" in done.stderr, done.stderr


def test_a_tracked_database_neither_counts_nor_is_pruned(repo):
    mine_old, mine_new = database(repo, OLDER), database(repo, NEWER)
    planted = database(repo, "20991231T000000Z-cccccc")
    planted_raw = raw_report(repo, "20991231T000000Z-cccccc")
    git(repo, "add", "-f", str(planted))
    directory = results.results_dir(repo)
    assert runner.prune_orphan_reports(directory, 1) == []
    assert runner.prune_run_dbs(directory, 1) == [mine_old]
    assert mine_new.exists() and planted.exists() and planted_raw.exists()


@pytest.mark.parametrize("there", ["a file", "nothing"])
def test_classify_does_not_follow_a_link_in_its_markers_place(repo, tmp_path, there):
    db, victim = database(repo, OLDER), tmp_path / "victim"
    if there == "a file":
        victim.write_text("x")
        os.utime(victim, (0, 0))
    results.classifying_marker(db).symlink_to(victim)
    done = cats(repo, "classify", "--run", OLDER)
    assert done.returncode == 2 and ".classifying" in done.stderr, done.stderr
    assert victim.stat().st_mtime == 0 if there == "a file" else not victim.exists()


def test_classify_takes_over_the_marker_a_crashed_one_left(repo):
    db = database(repo, OLDER)
    results.classifying_marker(db).touch()
    done = cats(repo, "classify", "--run", OLDER)
    assert done.returncode == 0, done.stderr
    assert not results.classifying_marker(db).exists()
