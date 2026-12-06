"""catslib.results: the results directory's name forms, run-argument vetting, companions and latest.db (#156)."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest
import runfiles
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
