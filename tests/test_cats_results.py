"""catslib.results: the results directory's name forms, run-argument vetting, companions and latest.db (#156)."""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
import runfiles
from cats_fixtures import make_db
from catslib import results

NEW = runfiles.EXAMPLE_RUN_ID
NEW2 = "20261206T141504Z-aaaaaa"
LEGACY = "20260727T204514Z"


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "repo"
    (base / ".local" / "cats").mkdir(parents=True)
    return base


def test_check_run_arg():
    assert results.check_run_arg(None) == "latest"
    assert results.check_run_arg("latest") == "latest"
    assert results.check_run_arg(runfiles.EXAMPLE_RUN_ID) == runfiles.EXAMPLE_RUN_ID
    assert results.check_run_arg(LEGACY) == LEGACY


@pytest.mark.parametrize(
    "value",
    ["../x", "/etc/passwd", "", NEW + "\n", NEW.upper(), LEGACY + "\n", "٢٠٢٦0727T204514Z"],  # noqa: RUF001,
)
def test_run_value_is_validated_before_any_path_is_built(value, monkeypatch):
    def fail(*_a, **_k):
        raise AssertionError("a path was built for an unvetted value")

    monkeypatch.setattr(runfiles, "local_dir", fail)
    monkeypatch.setattr(runfiles, "project_path", fail)
    with pytest.raises(results.ResultsError):
        results.check_run_arg(value)
    for build in (results.db_path, results.raw_dir):
        with pytest.raises(results.ResultsError):
            build(Path("repo"), value)


def test_paths_in_both_forms(root):
    directory = results.results_dir(root)
    assert directory == runfiles.local_dir(root, "cats/results")
    assert results.db_path(root, NEW) == directory / f"cats-results.{NEW}.db"
    assert results.db_path(root, LEGACY).name == "cats-results-20260727T204514Z.db"
    assert results.raw_dir(root, NEW) == directory / f"cats-report.{NEW}.raw"
    assert results.raw_dir(root, LEGACY) == directory / "report-20260727T204514Z"


def test_run_id_of():
    assert results.run_id_of(f"cats-results.{NEW}.db") == NEW
    assert results.run_id_of(f"cats-results-{LEGACY}.db") == LEGACY
    for name in (
        "latest.db",
        "notes.db",
        f"cats-results.{NEW}.draft.db",
        "cats-results.20261206T141503Z-XYZ123.db",
        f"chaos-plan.{NEW}.json",
        f"cats-results-{LEGACY}-annotated.db",
    ):
        assert results.run_id_of(name) is None, name


def test_is_legacy_id():
    assert results.is_legacy_id(LEGACY)
    assert not results.is_legacy_id(NEW)
    assert not results.is_legacy_id(LEGACY + "\n")
    assert not results.is_legacy_id("٢٠٢٦0727T204514Z")  # noqa: RUF001
    assert not results.is_legacy_id(None)


def test_companions_are_only_that_runs(tmp_path):
    d = tmp_path
    for run_id in (NEW, NEW2):
        (d / f"cats-report.{run_id}.raw").mkdir()
        (d / f"cats-report.{run_id}.html").write_text("x")
    (d / f"report-{LEGACY}").mkdir()
    (d / f"report-{LEGACY}.html").write_text("x")
    (d / f"report-{LEGACY}-annotated").mkdir()
    names = lambda run_id: sorted(p.name for p in results.companions(d, run_id))  # noqa: E731
    assert names(NEW) == [f"cats-report.{NEW}.html", f"cats-report.{NEW}.raw"]
    assert names(NEW2) == [f"cats-report.{NEW2}.html", f"cats-report.{NEW2}.raw"]
    assert names(LEGACY) == [f"report-{LEGACY}", f"report-{LEGACY}.html"]


@pytest.mark.parametrize("before", ["link", "dangling", "file"])
def test_point_latest_replaces_a_link_a_dangling_link_and_a_regular_file(tmp_path, before):
    d = tmp_path
    db = d / f"cats-results.{NEW}.db"
    db.write_text("x")
    latest = d / results.LATEST
    if before == "link":
        (d / "old.db").write_text("o")
        latest.symlink_to("old.db")
    elif before == "dangling":
        latest.symlink_to("gone.db")
    else:
        latest.write_text("not a link")
    seen = {p.name for p in d.iterdir()}
    results.point_latest(d, db)
    assert os.readlink(latest) == db.name
    assert {p.name for p in d.iterdir()} - seen <= {results.LATEST}
    db2 = d / f"cats-results.{NEW2}.db"
    db2.write_text("y")
    results.point_latest(d, db2)
    assert os.readlink(latest) == db2.name
    assert sorted(p.name for p in d.iterdir() if p.name.startswith(".")) == []
    assert Path(latest).resolve() == db2.resolve()


def _make_db(root, run_id, *, run_meta_id=None):
    """A minimal results database named for ``run_id`` whose run_meta carries ``run_meta_id`` (default: ``run_id``)."""
    path = results.db_path(root, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE run_meta (run_id TEXT)")
    conn.execute("INSERT INTO run_meta VALUES (?)", (run_meta_id or run_id,))
    conn.commit()
    conn.close()
    return path


def test_latest_is_the_pointer_not_the_newest_id(root):
    older = _make_db(root, NEW)
    _make_db(root, NEW2)
    results.point_latest(older.parent, older)
    assert results.resolve(root, None) == (NEW, older)
    assert results.resolve(root, "latest") == (NEW, older)


def test_latest_naming_a_legacy_database_resolves(root):
    legacy = _make_db(root, LEGACY)
    results.point_latest(legacy.parent, legacy)
    assert results.resolve(root, None) == (LEGACY, legacy)


@pytest.mark.parametrize("kind", ["missing", "dangling", "file", "parent", "absolute", "not-a-db-name"])
def test_a_bad_latest_pointer_is_refused(root, kind):
    directory = results.results_dir(root)
    directory.mkdir(parents=True)
    latest = directory / results.LATEST
    if kind == "dangling":
        latest.symlink_to(f"cats-results.{NEW}.db")
    elif kind == "file":
        latest.write_text("not a link")
    elif kind == "parent":
        (directory.parent / "elsewhere.db").write_text("x")
        latest.symlink_to("../elsewhere.db")
    elif kind == "absolute":
        target = _make_db(root, NEW)
        latest.symlink_to(target.resolve())
    elif kind == "not-a-db-name":
        (directory / "notes.db").write_text("x")
        latest.symlink_to("notes.db")
    with pytest.raises(results.ResultsError) as caught:
        results.resolve(root, None)
    message = str(caught.value)
    assert "latest.db" in message
    assert "cats_tool.py run" in message
    assert "--run <id>" in message


def test_an_id_resolves_in_either_form_and_a_missing_database_is_named(root):
    new, legacy = _make_db(root, NEW), _make_db(root, LEGACY)
    assert results.resolve(root, NEW) == (NEW, new)
    assert results.resolve(root, LEGACY) == (LEGACY, legacy)
    with pytest.raises(results.ResultsError) as caught:
        results.resolve(root, NEW2)
    assert f"cats-results.{NEW2}.db" in str(caught.value)
    assert NEW2 in str(caught.value)


def test_an_id_naming_a_link_is_refused(root):
    real = _make_db(root, NEW)
    link = results.db_path(root, NEW2)
    link.symlink_to(real.name)
    with pytest.raises(results.ResultsError):
        results.resolve(root, NEW2)


def test_a_database_under_another_runs_name_is_refused(root):
    a = _make_db(root, NEW)
    shutil.copy(a, results.db_path(root, NEW2))
    with pytest.raises(results.ResultsError) as caught:
        results.resolve(root, NEW2)
    assert NEW in str(caught.value) and NEW2 in str(caught.value)


def test_a_file_that_is_not_the_expected_database_passes_resolve(root):
    garbage = results.db_path(root, NEW)
    garbage.parent.mkdir(parents=True)
    garbage.write_text("not sqlite")
    assert results.resolve(root, NEW) == (NEW, garbage)
    bare = results.db_path(root, NEW2)
    conn = sqlite3.connect(bare)
    conn.execute("CREATE TABLE foo (x int)")
    conn.commit()
    conn.close()
    assert results.resolve(root, NEW2) == (NEW2, bare)


@pytest.mark.parametrize("value", ["../x", "/etc/passwd", "", NEW + "\n", NEW.upper()])
def test_resolve_vets_the_value_first(root, value):
    with pytest.raises(results.ResultsError):
        results.resolve(root, value)
    assert not results.results_dir(root).exists()


def test_write_report_names_and_replaces(root):
    new = results.write_report(root, NEW, "<html>one</html>")
    assert new == results.results_dir(root) / f"cats-report.{NEW}.html"
    legacy = results.write_report(root, LEGACY, "<html>one</html>")
    assert legacy == results.results_dir(root) / f"report-{LEGACY}.html"
    for path in (new, legacy):
        results.write_report(root, NEW if path == new else LEGACY, "<html>two</html>")
        assert path.read_text(encoding="utf-8") == "<html>two</html>"
    assert sorted(p.name for p in results.results_dir(root).iterdir()) == sorted([new.name, legacy.name])


HOUR = 3600
DAY_AND_HOUR = 25 * HOUR


def _age(*paths, seconds=DAY_AND_HOUR):
    old = time.time() - seconds
    for path in paths:
        os.utime(path, (old, old))


def _db_name(run_id):
    return f"cats-results-{run_id}.db" if results.is_legacy_id(run_id) else f"cats-results.{run_id}.db"


def _raw_name(run_id):
    return f"report-{run_id}" if results.is_legacy_id(run_id) else f"cats-report.{run_id}.raw"


def _marker_name(run_id):
    return f"cats-results-{run_id}.running" if results.is_legacy_id(run_id) else f"cats-results.{run_id}.running"


def test_finished_is_false_for_a_text_file(tmp_path):
    db = tmp_path / "t.db"
    db.write_text("not sqlite")
    assert results.finished(db) is False


def test_finished_is_false_for_a_missing_file(tmp_path):
    assert results.finished(tmp_path / "gone.db") is False
    assert not (tmp_path / "gone.db").exists()  # opening read-only creates nothing


def test_finished_is_false_without_run_meta(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE other (x)")
    conn.commit()
    conn.close()
    assert results.finished(db) is False


def test_finished_is_false_for_an_empty_run_meta(tmp_path):
    db = make_db(tmp_path / "t.db", run_id=NEW)
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM run_meta")
    conn.commit()
    conn.close()
    assert results.finished(db) is False


def test_finished_is_false_for_a_null_finished_at(tmp_path):
    assert results.finished(make_db(tmp_path / "t.db", run_id=NEW, finished=False)) is False


def test_finished_is_true_when_finished_at_is_set(tmp_path):
    assert results.finished(make_db(tmp_path / "t.db", run_id=NEW)) is True


@pytest.mark.parametrize("run_id", [NEW, LEGACY])
class TestMayBeRunning:
    def test_finished_is_false_whatever_the_times(self, tmp_path, run_id):
        make_db(tmp_path / _db_name(run_id), run_id=run_id)
        (tmp_path / _raw_name(run_id)).mkdir()
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_unfinished_and_written_now_is_running(self, tmp_path, run_id):
        make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True

    def test_unfinished_aged_25_hours_is_not_running(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        raw = tmp_path / _raw_name(run_id)
        raw.mkdir()
        _age(db, raw)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_an_unreadable_database_follows_the_same_two_cases(self, tmp_path, run_id):
        db = tmp_path / _db_name(run_id)
        db.write_text("not sqlite")
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True
        _age(db)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_no_database_but_a_raw_report_changed_now_is_running(self, tmp_path, run_id):
        (tmp_path / _raw_name(run_id)).mkdir()
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True

    def test_no_path_at_all_is_not_running(self, tmp_path, run_id):
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_a_fresh_also_path_makes_it_running(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        _age(db)
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        assert results.may_be_running(tmp_path, run_id, now=time.time(), also=[scratch]) is True
        _age(scratch)
        assert results.may_be_running(tmp_path, run_id, now=time.time(), also=[scratch]) is False
        assert results.may_be_running(tmp_path, run_id, now=time.time(), also=[tmp_path / "gone"]) is False

    def test_a_fresh_wal_beside_an_old_database_is_running(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        _age(db)
        wal = tmp_path / (db.name + "-wal")
        wal.write_text("w")
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True
        _age(wal)
        shm = tmp_path / (db.name + "-shm")
        shm.write_text("s")
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True

    def test_now_decides_the_age(self, tmp_path, run_id):
        make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        now = time.time()
        assert results.may_be_running(tmp_path, run_id, now=now) is True
        assert results.may_be_running(tmp_path, run_id, now=now + DAY_AND_HOUR) is False

    def test_a_finished_database_with_a_fresh_marker_is_running(self, tmp_path, run_id):
        make_db(tmp_path / _db_name(run_id), run_id=run_id)
        (tmp_path / _marker_name(run_id)).touch()
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True

    def test_a_finished_database_with_a_marker_aged_25_hours_is_not_running(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id)
        marker = tmp_path / _marker_name(run_id)
        marker.touch()
        _age(db, marker)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_an_unfinished_database_counts_a_fresh_marker_as_one_more_path(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        marker = tmp_path / _marker_name(run_id)
        marker.touch()
        _age(db)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True
        _age(marker)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_a_marker_alone_is_running_while_fresh(self, tmp_path, run_id):
        marker = tmp_path / _marker_name(run_id)
        marker.touch()
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is True
        _age(marker)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_the_floor_is_exactly_keep_seconds(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        mtime = os.lstat(db).st_mtime
        assert results.may_be_running(tmp_path, run_id, now=mtime + runfiles.KEEP_SECONDS - 1) is True
        assert results.may_be_running(tmp_path, run_id, now=mtime + runfiles.KEEP_SECONDS) is False

    def test_a_symlinked_path_counts_by_its_own_time_not_its_target(self, tmp_path, run_id):
        target = tmp_path / "target"
        target.touch()
        link = tmp_path / _marker_name(run_id)
        link.symlink_to(target)
        _age(link)  # follows the link: ages the target
        os.utime(link, (time.time() - DAY_AND_HOUR,) * 2, follow_symlinks=False)
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False
        os.utime(target, None)  # a fresh target must not revive an old link
        assert results.may_be_running(tmp_path, run_id, now=time.time()) is False

    def test_an_empty_string_stamp_is_still_a_stamp(self, tmp_path, run_id):
        db = make_db(tmp_path / _db_name(run_id), run_id=run_id, finished=False)
        conn = sqlite3.connect(db)
        conn.execute("UPDATE run_meta SET finished_at = ''")
        conn.commit()
        conn.close()
        assert results.finished(db) is True  # the contract is "not NULL", not "truthy"


@pytest.mark.parametrize("value", ["latest", "", "../x", None, "a/b", NEW.upper(), NEW + "\n", LEGACY + "\n"])
def test_may_be_running_rejects_a_non_id(tmp_path, value):
    with pytest.raises(results.ResultsError):
        results.may_be_running(tmp_path, value, now=time.time())


def test_mark_running_creates_the_named_empty_file_and_rejects_a_non_id(tmp_path):
    marker = results.mark_running(tmp_path, NEW)
    assert marker == tmp_path / f"cats-results.{NEW}.running"
    assert marker.read_bytes() == b""
    assert results.mark_running(tmp_path, NEW) == marker  # a second call touches it
    for bad in ("latest", "../x", "", LEGACY):
        with pytest.raises(results.ResultsError):
            results.mark_running(tmp_path, bad)
    assert not (tmp_path / f"cats-results.{LEGACY}.running").exists()  # no marker a reader never looks for


def test_a_marker_is_never_a_database_candidate():
    for run_id in (NEW, LEGACY):
        assert results.run_id_of(_marker_name(run_id)) is None


def test_finished_never_touches_the_sidecars(tmp_path):
    db = make_db(tmp_path / "t.db", run_id=NEW, finished=False)
    sidecars = [tmp_path / "t.db-wal", tmp_path / "t.db-shm"]
    for sidecar in sidecars:
        sidecar.write_text("stale")
    _age(db, *sidecars)
    before = [os.lstat(p).st_mtime_ns for p in sidecars]
    assert results.finished(db) is False
    assert [os.lstat(p).st_mtime_ns for p in sidecars] == before
    assert [p.read_text() for p in sidecars] == ["stale", "stale"]


def test_finished_waits_for_the_wal_writer_to_close(tmp_path):
    """An immutable open cannot see a stamp that is only in the WAL: finished() is False until the writer closes."""
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute("PRAGMA journal_mode=wal")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("CREATE TABLE run_meta (run_id TEXT, finished_at TEXT)")
        conn.execute("INSERT INTO run_meta VALUES (?, NULL)", (NEW,))
        conn.commit()
        conn.execute("UPDATE run_meta SET finished_at = '2026-01-01T00:00:00Z'")
        conn.commit()
        assert (tmp_path / "t.db-wal").stat().st_size > 0
        assert results.finished(db) is False
    finally:
        conn.close()
    assert results.finished(db) is True


class TestRawRunIdOf:
    def test_both_forms_name_their_run(self):
        assert results.raw_run_id_of("cats-report.20260101T000000Z-aaaaaa.raw") == "20260101T000000Z-aaaaaa"
        assert results.raw_run_id_of("report-20260101T000000Z") == "20260101T000000Z"

    def test_every_other_name_is_nobodys(self):
        for name in (
            "report-20260101T000000Z-annotated",
            "report-20260101T000000Z.html",
            "cats-report.20260101T000000Z-aaaaaa.html",
            "cats-results.20260101T000000Z-aaaaaa.db",
            "cats-report.20260101T000000Z.raw",
            "xreport-20260101T000000Z",
            "report-2026",
            "latest.db",
        ):
            assert results.raw_run_id_of(name) is None, name


# ---------------------------------------------------------------------------
# read_only_uri (#181)
# ---------------------------------------------------------------------------


def _uri_db(tmp_path, run_id=NEW, *, finished=True):
    from cats_fixtures import finished_wal_db

    return finished_wal_db(tmp_path / "results", run_id, finished=finished)


def test_read_only_uri_is_immutable_for_a_finished_run_without_a_marker(tmp_path):
    db = _uri_db(tmp_path)
    assert results.read_only_uri(db).endswith("?mode=ro&immutable=1")
    legacy = _uri_db(tmp_path, LEGACY)
    assert results.read_only_uri(legacy).endswith("&immutable=1")


@pytest.mark.parametrize("run_id", [NEW, LEGACY])
def test_read_only_uri_is_plain_beside_a_marker(tmp_path, run_id):
    db = _uri_db(tmp_path, run_id)
    (db.parent / _marker_name(run_id)).touch()
    assert results.read_only_uri(db).endswith("?mode=ro")


def test_read_only_uri_is_plain_for_an_unfinished_run(tmp_path):
    assert results.read_only_uri(_uri_db(tmp_path, finished=False)).endswith("?mode=ro")


def test_read_only_uri_is_plain_beside_a_non_empty_wal(tmp_path):
    db = _uri_db(tmp_path)
    writer = sqlite3.connect(db)
    try:
        writer.execute("CREATE TABLE late (x)")
        writer.commit()
        assert os.path.getsize(f"{db}-wal") > 0
        assert results.read_only_uri(db).endswith("?mode=ro")
    finally:
        writer.close()


def test_read_only_uri_is_plain_for_a_name_that_is_no_run_database(tmp_path):
    db = _uri_db(tmp_path)
    other = db.with_name("something.db")
    shutil.copy(db, other)
    assert results.read_only_uri(other).endswith("?mode=ro")


def test_read_only_uri_never_raises_for_a_missing_file(tmp_path):
    assert results.read_only_uri(tmp_path / "cats-results.20261206T141504Z-aaaaaa.db").endswith("?mode=ro")


def test_read_only_uri_follows_latest_to_the_run(tmp_path):
    finished_db = _uri_db(tmp_path, NEW)
    unfinished_db = _uri_db(tmp_path, NEW2, finished=False)
    latest = finished_db.parent / results.LATEST
    os.symlink(finished_db.name, latest)
    assert results.read_only_uri(latest).endswith("&immutable=1")
    latest.unlink()
    os.symlink(unfinished_db.name, latest)
    assert results.read_only_uri(latest).endswith("?mode=ro")


def _listing(directory):
    return sorted(p.name for p in directory.iterdir())


def test_check_run_meta_on_a_finished_database_leaves_no_sidecars(root):
    from cats_fixtures import finished_wal_db

    db = finished_wal_db(results.results_dir(root), NEW)
    before = _listing(db.parent)
    results.resolve(root, NEW)
    assert _listing(db.parent) == before
    assert not any(n.endswith(("-wal", "-shm")) for n in before)


@pytest.mark.parametrize(
    "directory",
    ["with space", "q?mark", "hash#tag", "per%cent", "pct%20twenty", "amp&immutable=0", "caf\u00e9-\u65e5\u672c"],
)
def test_read_only_uri_opens_an_immutable_database_in_an_awkward_directory(tmp_path, directory):
    from cats_fixtures import finished_wal_db

    db = finished_wal_db(tmp_path / directory, NEW)
    before = sorted(p.name for p in db.parent.iterdir())
    uri = results.read_only_uri(db)
    assert uri.endswith("?mode=ro&immutable=1")
    conn = sqlite3.connect(uri, uri=True)
    try:
        assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
        assert conn.execute("PRAGMA query_only").fetchone() is not None
    finally:
        conn.close()
    assert sorted(p.name for p in db.parent.iterdir()) == before


def test_read_only_uri_is_plain_beside_a_classify_marker(tmp_path):
    db = _uri_db(tmp_path)
    results.classifying_marker(db).touch()
    assert results.read_only_uri(db).endswith("?mode=ro")


def test_classify_marks_its_write_and_removes_the_marker_on_success_and_error(tmp_path):
    from unittest import mock

    from catslib import classify

    db = _uri_db(tmp_path)
    marker = results.classifying_marker(db)
    marker.touch()  # a crashed classify's leftover
    seen = []
    real = classify._write_classification

    def spy(*args):
        seen.append((marker.exists(), results.read_only_uri(db).endswith("?mode=ro")))
        return real(*args)

    with mock.patch.object(classify, "_write_classification", spy):
        classify.classify_db(db, [], allow_5xx=False)
    assert seen == [(True, True)]
    assert not marker.exists()

    boom = mock.Mock(side_effect=RuntimeError("boom"))
    with mock.patch.object(classify, "_write_classification", boom), pytest.raises(RuntimeError):
        classify.classify_db(db, [], allow_5xx=False)
    assert not marker.exists()
    classify.classify_db(db, [], allow_5xx=False, dry_run=True)
    assert not marker.exists()
