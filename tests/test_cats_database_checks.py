"""The checks made before an existing CATS results database is opened (#215)."""

import subprocess
import sys
from pathlib import Path

import pytest
from cats_fixtures import CONFIG, ONE_RULE, finished_wal_db
from catslib import parse, results
from journal_fixture import plant_journal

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
    database(repo, OLDER)
    newer = database(repo, NEWER)
    results.point_latest(newer.parent, newer)
    tracked = newer.with_name(newer.name + suffix)
    tracked.touch()
    git(repo, "add", "-f", str(tracked))
    for command in ("classify", "query", "report"):
        done = cats(repo, command, "--run", NEWER)
        assert done.returncode == 2, done.stdout
        assert tracked.name in done.stderr and "git rm --cached" in done.stderr, done.stderr
    done = cats(repo, "classify")
    assert done.returncode == 0, done.stderr
    assert done.stderr.count("\n") == 1 and tracked.name in done.stderr and OLDER in done.stderr, done.stderr


def test_latest_is_refused_when_only_tracked_databases_exist(repo):
    newer = database(repo, NEWER)
    results.point_latest(newer.parent, newer)
    git(repo, "add", "-f", str(newer))
    done = cats(repo, "query")
    assert done.returncode == 2 and "git rm --cached" in done.stderr, done.stderr
