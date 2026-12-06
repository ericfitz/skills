"""catslib.results: the results directory's name forms, run-argument vetting, companions and latest.db (#156)."""

from __future__ import annotations

import os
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
