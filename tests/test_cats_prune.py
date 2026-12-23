"""Tests for catslib.runner.prune_run_dbs (issue #587: per-run DB retention).

SAFETY: every test here operates against a fresh tempfile.TemporaryDirectory —
never against a repo's real results_dir. Do not change that.
"""

import contextlib
import io
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from catslib import runner as run
from cats_fixtures import make_db


def _mk_db(root: Path, run_id: str) -> Path:
    return make_db(root / f"cats-results-{run_id}.db", run_id=run_id)


# Five run_ids, oldest to newest; the filename format sorts lexicographically
# in the same order as chronologically, matching run_id_for's own output.
RUN_IDS = [
    "20260101T000000Z",
    "20260102T000000Z",
    "20260103T000000Z",
    "20260104T000000Z",
    "20260105T000000Z",
]


class TestPruneRunDbs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _seed(self, ids=RUN_IDS):
        return [_mk_db(self.root, i) for i in ids]

    def test_keeps_n_newest_by_run_id(self):
        self._seed()
        deleted = run.prune_run_dbs(self.root, keep=2)

        remaining = {p.name for p in self.root.glob("cats-results-*.db")}
        self.assertEqual(
            remaining,
            {f"cats-results-{i}.db" for i in RUN_IDS[-2:]},
        )
        self.assertEqual(
            {p.name for p in deleted},
            {f"cats-results-{i}.db" for i in RUN_IDS[:3]},
        )

    def test_latest_db_target_protected_even_when_older_than_cutoff(self):
        self._seed()
        oldest = f"cats-results-{RUN_IDS[0]}.db"
        (self.root / "latest.db").symlink_to(oldest)

        deleted = run.prune_run_dbs(self.root, keep=2)

        self.assertNotIn(oldest, {p.name for p in deleted})
        self.assertTrue((self.root / oldest).exists())
        # the two naturally-newest are still kept alongside the protected one
        remaining = {p.name for p in self.root.glob("cats-results-*.db")}
        self.assertEqual(
            remaining,
            {oldest, f"cats-results-{RUN_IDS[-1]}.db", f"cats-results-{RUN_IDS[-2]}.db"},
        )

    def test_dangling_latest_db_protects_the_name_and_does_not_raise(self):
        self._seed()
        target = f"cats-results-{RUN_IDS[0]}.db"
        (self.root / "latest.db").symlink_to(target)
        (self.root / target).unlink()  # latest.db now dangles

        try:
            deleted = run.prune_run_dbs(self.root, keep=2)
        except OSError:
            self.fail("prune_run_dbs raised on a dangling latest.db symlink")

        # the dangling target never existed as a candidate, so pruning of the
        # remaining four proceeds normally (keep 2, delete 2) with no crash
        remaining = {p.name for p in self.root.glob("cats-results-*.db")}
        self.assertEqual(len(remaining), 2)
        self.assertEqual(len(deleted), 2)

    def test_non_matching_filenames_are_never_candidates(self):
        # The report file here belongs to RUN_IDS[2], the run that survives
        # `keep=1` below. Since #600, a report whose run_id IS pruned is
        # deleted with it — see TestPruneReportCompanions — so this case has
        # to name a surviving run to still be testing what it says it tests.
        untouched = [
            "cats-test-data.yml",
            "report-20260103T000000Z.html",
            "cats-results-junk.db",
        ]
        for name in untouched:
            (self.root / name).write_text("x")
        (self.root / "latest.db").write_text("not actually a symlink")
        self._seed(RUN_IDS[:3])

        run.prune_run_dbs(self.root, keep=1)

        remaining = {p.name for p in self.root.iterdir()}
        for name in [*untouched, "latest.db"]:
            self.assertIn(name, remaining)

    def test_keep_zero_disables_pruning(self):
        self._seed()
        deleted = run.prune_run_dbs(self.root, keep=0)
        self.assertEqual(deleted, [])
        self.assertEqual(len(list(self.root.glob("cats-results-*.db"))), len(RUN_IDS))

    def test_dry_run_deletes_nothing(self):
        self._seed()
        would_delete = run.prune_run_dbs(self.root, keep=2, dry_run=True)

        self.assertEqual(len(would_delete), 3)
        for p in would_delete:
            self.assertTrue(p.exists())
        self.assertEqual(len(list(self.root.glob("cats-results-*.db"))), len(RUN_IDS))

    def test_unlink_oserror_is_logged_and_pruning_continues(self):
        self._seed(RUN_IDS[:4])  # keep=1 -> 3 candidates for deletion
        flaky_name = f"cats-results-{RUN_IDS[0]}.db"
        real_unlink = Path.unlink

        def flaky_unlink(self, missing_ok=False):
            if self.name == flaky_name:
                raise OSError("simulated unlink failure")
            return real_unlink(self, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", flaky_unlink), self.assertLogs(run.__name__, level="WARNING") as ctx:
            deleted = run.prune_run_dbs(self.root, keep=1)

        self.assertNotIn(flaky_name, {p.name for p in deleted})
        self.assertTrue((self.root / flaky_name).exists())  # failed delete leaves it in place
        # the other two candidates still get removed despite one failure
        self.assertEqual(len(deleted), 2)
        self.assertTrue(any(flaky_name in m for m in ctx.output))

    def test_protect_names_survive_outside_the_keep_window(self):
        self._seed()
        protected = f"cats-results-{RUN_IDS[0]}.db"  # oldest; would normally be pruned

        deleted = run.prune_run_dbs(self.root, keep=1, protect=frozenset({protected}))

        self.assertNotIn(protected, {p.name for p in deleted})
        self.assertTrue((self.root / protected).exists())

    def test_sidecar_wal_shm_files_removed_alongside_db(self):
        [oldest, *_rest] = self._seed(RUN_IDS[:2])
        wal = oldest.with_name(oldest.name + "-wal")
        shm = oldest.with_name(oldest.name + "-shm")
        classifying = oldest.with_name(oldest.name + ".classifying")
        wal.write_text("w")
        shm.write_text("s")
        classifying.touch()

        run.prune_run_dbs(self.root, keep=1)

        self.assertFalse(oldest.exists())
        self.assertFalse(classifying.exists())
        self.assertFalse(wal.exists())
        self.assertFalse(shm.exists())


class TestMixedForms(unittest.TestCase):
    """Databases from before the universal run id and new ones prune together (#156)."""

    NEW_IDS: ClassVar[list[str]] = [f"2026110{i}T000000Z-00000{i}" for i in range(1, 4)]
    LEGACY_IDS: ClassVar[list[str]] = RUN_IDS[:3]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _new_db(self, run_id):
        return make_db(self.root / f"cats-results.{run_id}.db", run_id=run_id)

    def test_new_and_legacy_databases_prune_in_one_chronological_order(self):
        for i in self.LEGACY_IDS:
            _mk_db(self.root, i)
        for i in self.NEW_IDS:
            self._new_db(i)

        run.prune_run_dbs(self.root, keep=2)

        self.assertEqual(
            sorted(p.name for p in self.root.glob("*.db")),
            sorted(f"cats-results.{i}.db" for i in self.NEW_IDS[-2:]),
        )

    def test_a_pruned_new_database_takes_its_raw_report_and_html_report_and_leaves_its_neighbors(self):
        old, new = self.NEW_IDS[0], self.NEW_IDS[-1]
        self._new_db(old)
        self._new_db(new)
        for i in (old, new):
            (self.root / f"cats-report.{i}.raw").mkdir()
            (self.root / f"cats-report.{i}.raw" / "T.json").write_text("{}")
            (self.root / f"cats-report.{i}.html").write_text("<html>")
        (self.root / "cats-report.20990101T000000Z-ffffff.raw").mkdir()
        (self.root / f"cats-report.{old}.raw.keep").mkdir()

        run.prune_run_dbs(self.root, keep=1)

        self.assertFalse((self.root / f"cats-report.{old}.raw").exists())
        self.assertFalse((self.root / f"cats-report.{old}.html").exists())
        self.assertTrue((self.root / f"cats-report.{new}.raw").is_dir())
        self.assertTrue((self.root / f"cats-report.{new}.html").is_file())
        self.assertTrue((self.root / "cats-report.20990101T000000Z-ffffff.raw").is_dir())
        self.assertTrue((self.root / f"cats-report.{old}.raw.keep").is_dir())

    def test_a_legacy_and_a_new_id_in_the_same_second_prune_the_legacy_one_first(self):
        legacy = "20261101T000000Z"
        new = "20261101T000000Z-aaaaaa"
        _mk_db(self.root, legacy)
        self._new_db(new)

        deleted = run.prune_run_dbs(self.root, keep=1)

        self.assertEqual([p.name for p in deleted], [f"cats-results-{legacy}.db"])
        self.assertTrue((self.root / f"cats-results.{new}.db").exists())

    def test_latest_target_is_protected_in_either_form(self):
        for target in (f"cats-results-{self.LEGACY_IDS[0]}.db", f"cats-results.{self.NEW_IDS[0]}.db"):
            with self.subTest(target=target):
                for i in self.LEGACY_IDS:
                    _mk_db(self.root, i)
                for i in self.NEW_IDS:
                    self._new_db(i)
                latest = self.root / "latest.db"
                latest.unlink(missing_ok=True)
                latest.symlink_to(target)
                run.prune_run_dbs(self.root, keep=1)
                self.assertTrue((self.root / target).exists())
                self.assertTrue((self.root / f"cats-results.{self.NEW_IDS[-1]}.db").exists())

    def test_look_alike_names_are_never_candidates(self):
        names = [
            "notes.db",
            f"cats-results.{self.NEW_IDS[0]}.draft.db",
            "cats-results.20261206T141503Z-XYZ123.db",
            f"cats-results-{RUN_IDS[0]}-annotated.db",
            f"chaos-plan.{self.NEW_IDS[0]}.json",
        ]
        for name in names:
            (self.root / name).write_text("x")
        for i in self.NEW_IDS:
            self._new_db(i)

        run.prune_run_dbs(self.root, keep=1)

        for name in names:
            self.assertTrue((self.root / name).exists(), name)


class TestPruneReportCompanions(unittest.TestCase):
    """Issue #600: a pruned run must take its raw report artifacts with it,
    and a surviving run must keep its own."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _mk_report(self, run_id: str):
        d = self.root / f"report-{run_id}"
        d.mkdir()
        (d / "Test1.json").write_text("{}")
        (self.root / f"report-{run_id}.html").write_text("<html>")
        return d

    def test_companions_of_pruned_runs_are_removed(self):
        for i in RUN_IDS:
            _mk_db(self.root, i)
            self._mk_report(i)

        run.prune_run_dbs(self.root, keep=2)

        for i in RUN_IDS[:3]:
            self.assertFalse((self.root / f"report-{i}").exists(), i)
            self.assertFalse((self.root / f"report-{i}.html").exists(), i)
        for i in RUN_IDS[-2:]:
            self.assertTrue((self.root / f"report-{i}").is_dir(), i)
            self.assertTrue((self.root / f"report-{i}.html").is_file(), i)

    def test_dry_run_leaves_companions_alone(self):
        for i in RUN_IDS:
            _mk_db(self.root, i)
            self._mk_report(i)

        run.prune_run_dbs(self.root, keep=2, dry_run=True)

        for i in RUN_IDS:
            self.assertTrue((self.root / f"report-{i}").is_dir(), i)

    def test_suffixed_sibling_directory_is_not_swept_up(self):
        # A `report-<run_id>*` glob would delete a deliberately-kept annotated
        # copy; only the exact name and `report-<run_id>.<ext>` files may go.
        _mk_db(self.root, RUN_IDS[0])
        _mk_db(self.root, RUN_IDS[-1])
        self._mk_report(RUN_IDS[0])
        keep_me = self.root / f"report-{RUN_IDS[0]}-annotated"
        keep_me.mkdir()

        run.prune_run_dbs(self.root, keep=1)

        self.assertFalse((self.root / f"report-{RUN_IDS[0]}").exists())
        self.assertTrue(keep_me.is_dir())

    def test_missing_companions_are_not_an_error(self):
        self._seeded = [_mk_db(self.root, i) for i in RUN_IDS]
        deleted = run.prune_run_dbs(self.root, keep=2)
        self.assertEqual(len(deleted), 3)

    def test_failed_db_unlink_leaves_its_companions_alone(self):
        # The companion is the evidence for a run; it must not be destroyed
        # when the database it belongs to survived the prune by accident.
        for i in RUN_IDS:
            _mk_db(self.root, i)
            self._mk_report(i)

        real_unlink = Path.unlink
        doomed = f"cats-results-{RUN_IDS[0]}.db"

        def flaky(self, *a, **kw):
            if self.name == doomed:
                raise OSError("EPERM")
            return real_unlink(self, *a, **kw)

        with mock.patch.object(Path, "unlink", flaky):
            run.prune_run_dbs(self.root, keep=2)

        self.assertTrue((self.root / f"report-{RUN_IDS[0]}").is_dir())
        self.assertFalse((self.root / f"report-{RUN_IDS[1]}").exists())


HOURS_25 = 25 * 3600


class TestPruneNeverRemovesARunInProgress(unittest.TestCase):
    OLD = "20260101T000000Z-aaaaaa"
    NEW = "20260102T000000Z-bbbbbb"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.protect = frozenset({f"cats-results.{self.NEW}.db"})
        make_db(self.root / f"cats-results.{self.NEW}.db", run_id=self.NEW)

    def _old_run(self, *, readable=True, stamped=False):
        """The older run, unfinished, with every companion a run can own."""
        db = self.root / f"cats-results.{self.OLD}.db"
        if readable:
            make_db(db, run_id=self.OLD, finished=stamped)
        else:
            db.write_text("not sqlite")
        wal = self.root / (db.name + "-wal")
        shm = self.root / (db.name + "-shm")
        wal.write_text("w")
        shm.write_text("s")
        raw = self.root / f"cats-report.{self.OLD}.raw"
        raw.mkdir()
        (raw / "Test1.json").write_text("{}")
        html = self.root / f"cats-report.{self.OLD}.html"
        html.write_text("<html>")
        return [db, wal, shm, raw, html]

    def _age(self, paths):
        old = time.time() - HOURS_25
        for path in paths:
            if path.is_dir():
                for child in path.iterdir():
                    os.utime(child, (old, old))
            os.utime(path, (old, old))

    def test_a_recent_unfinished_run_survives_with_its_files(self):
        paths = self._old_run()
        deleted = run.prune_run_dbs(self.root, keep=1, protect=self.protect)
        self.assertEqual(deleted, [])
        for path in paths:
            self.assertTrue(path.exists(), path.name)

    def test_the_same_run_aged_25_hours_is_pruned_with_its_files(self):
        paths = self._old_run()
        self._age(paths)
        deleted = run.prune_run_dbs(self.root, keep=1, protect=self.protect)
        self.assertEqual(deleted, [paths[0]])
        for path in paths:
            self.assertFalse(path.exists(), path.name)

    def _marker(self, run_id):
        marker = self.root / f"cats-results.{run_id}.running"
        marker.touch()
        return marker

    def test_a_stamped_run_with_a_fresh_marker_survives_a_newer_runs_prune(self):
        # The reviewer's experiment 2: A is stamped but still executing; B, started later, prunes with keep=1.
        paths = self._old_run(stamped=True)
        marker = self._marker(self.OLD)
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [])
        for path in [*paths, marker]:
            self.assertTrue(path.exists(), path.name)

    def test_a_stamped_run_without_a_marker_is_pruned(self):
        paths = self._old_run(stamped=True)
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [paths[0]])

    def test_a_stamped_run_whose_marker_aged_25_hours_is_pruned_with_the_marker(self):
        paths = self._old_run(stamped=True)
        marker = self._marker(self.OLD)
        self._age([*paths, marker])
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [paths[0]])
        for path in [*paths, marker]:
            self.assertFalse(path.exists(), path.name)

    def test_a_run_aged_23_hours_survives(self):
        paths = self._old_run()
        old = time.time() - 23 * 3600
        for path in paths:
            if path.is_dir():
                os.utime(path / "Test1.json", (old, old))
            os.utime(path, (old, old))
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [])

    def test_a_marker_is_never_a_prune_candidate(self):
        newest = self._marker(self.NEW)
        self._age([newest])
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [])
        self.assertTrue(newest.exists())

    def test_an_unreadable_database_survives_while_recent(self):
        paths = self._old_run(readable=False)
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [])
        for path in paths:
            self.assertTrue(path.exists(), path.name)

    def test_an_unreadable_database_is_pruned_when_aged(self):
        paths = self._old_run(readable=False)
        self._age(paths)
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [paths[0]])
        for path in paths:
            self.assertFalse(path.exists(), path.name)

    def test_dry_run_returns_exactly_what_the_real_pass_deletes(self):
        for aged in (False, True):
            with self.subTest(aged=aged):
                paths = self._old_run()
                if aged:
                    self._age(paths)
                planned = run.prune_run_dbs(self.root, keep=1, protect=self.protect, dry_run=True)
                self.assertTrue(paths[0].exists())
                actual = run.prune_run_dbs(self.root, keep=1, protect=self.protect)
                self.assertEqual(planned, actual)
                self.assertEqual(actual, [paths[0]] if aged else [])
                for path in paths:
                    if path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        path.unlink(missing_ok=True)

    def test_a_now_25_hours_ahead_prunes_what_the_present_keeps(self):
        paths = self._old_run()
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect), [])
        later = time.time() + HOURS_25
        self.assertEqual(run.prune_run_dbs(self.root, keep=1, protect=self.protect, now=later), [paths[0]])
        for path in paths:
            self.assertFalse(path.exists(), path.name)


class TestPruneOrphanReports(unittest.TestCase):
    """#160: a raw report whose run has no database is pruned beyond keep_runs, never displacing a database."""

    A = "20260101T000000Z-aaaaaa"
    B = "20260102T000000Z-bbbbbb"
    C = "20260103T000000Z-cccccc"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _db(self, run_id):
        return make_db(self.root / f"cats-results.{run_id}.db", run_id=run_id)

    def _orphan(self, run_id, *, aged=True, html=True):
        raw = self.root / f"cats-report.{run_id}.raw"
        raw.mkdir()
        (raw / "Test1.json").write_text("{}")
        paths = [raw]
        if html:
            page = self.root / f"cats-report.{run_id}.html"
            page.write_text("<html>")
            paths.append(page)
        if aged:
            old = time.time() - HOURS_25
            for path in paths:
                if path.is_dir():
                    for child in path.iterdir():
                        os.utime(child, (old, old))
                os.utime(path, (old, old))
        return paths

    def test_an_aged_orphan_beyond_the_window_is_removed_with_its_html_report(self):
        raw, page = self._orphan(self.A)
        self._db(self.B)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [raw])
        self.assertFalse(raw.exists())
        self.assertFalse(page.exists())

    def test_an_orphan_changed_a_minute_ago_is_kept(self):
        raw, page = self._orphan(self.A, aged=False)
        self._db(self.B)
        os.utime(raw, (time.time() - 60, time.time() - 60))
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(raw.is_dir())
        self.assertTrue(page.is_file())

    def test_an_orphan_that_is_the_newest_run_is_kept(self):
        raw, _ = self._orphan(self.B)
        self._db(self.A)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(raw.is_dir())

    def test_an_orphan_inside_the_window_keeps_and_displaces_no_database(self):
        raw, _ = self._orphan(self.B)
        self._db(self.A)
        self._db(self.C)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=2), [])
        self.assertTrue(raw.is_dir())
        self.assertEqual(run.prune_run_dbs(self.root, keep=2), [])
        self.assertTrue((self.root / f"cats-results.{self.A}.db").exists())

    def test_the_window_counts_runs_without_a_database_too(self):
        # Two newer orphans fill keep=2 for the oldest orphan, though no database is newer.
        raw_old, _ = self._orphan(self.A)
        self._orphan(self.B)
        self._orphan(self.C)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=2), [raw_old])

    def test_a_raw_report_that_has_a_database_is_never_an_orphan(self):
        self._db(self.A)
        raw, _ = self._orphan(self.A)
        self._db(self.B)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(raw.is_dir())

    def test_a_symlink_named_like_a_raw_report_is_not_followed_or_removed(self):
        victim = self.root / "elsewhere"
        victim.mkdir()
        (victim / "keep.txt").write_text("x")
        link = self.root / f"cats-report.{self.A}.raw"
        link.symlink_to(victim, target_is_directory=True)
        old = time.time() - HOURS_25
        os.utime(link, (old, old), follow_symlinks=False)
        self._db(self.B)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1, dry_run=True), [])
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(link.is_symlink())
        self.assertTrue((victim / "keep.txt").exists())

    def test_a_symlink_swapped_in_after_planning_is_not_followed(self):
        raw, _ = self._orphan(self.A)
        self._db(self.B)
        victim = self.root / "elsewhere"
        victim.mkdir()
        (victim / "keep.txt").write_text("x")
        real = run._orphan_reports

        def swap(*args, **kwargs):
            planned = real(*args, **kwargs)
            shutil.rmtree(raw)
            raw.symlink_to(victim, target_is_directory=True)
            return planned

        with mock.patch.object(run, "_orphan_reports", swap):
            self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(raw.is_symlink())
        self.assertTrue((victim / "keep.txt").exists())

    def test_a_run_that_may_be_in_progress_keeps_its_orphan(self):
        raw, _ = self._orphan(self.A)
        self._db(self.B)
        marker = self.root / f"cats-results.{self.A}.running"
        marker.touch()
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(raw.is_dir())

    def test_a_run_whose_marker_aged_out_is_pruned_with_the_marker(self):
        raw, page = self._orphan(self.A)
        self._db(self.B)
        marker = self.root / f"cats-results.{self.A}.running"
        marker.touch()
        old = time.time() - HOURS_25
        os.utime(marker, (old, old))
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [raw])
        self.assertFalse(marker.exists())
        self.assertFalse(page.exists())

    def test_an_orphan_whose_html_report_changed_a_minute_ago_is_kept(self):
        raw, page = self._orphan(self.A)
        self._db(self.B)
        fresh = time.time() - 60
        os.utime(page, (fresh, fresh))
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertEqual(run.spared_orphans(self.root, keep=1), [self.A])
        self.assertTrue(raw.is_dir())
        self.assertTrue(page.is_file())

    def test_a_link_named_like_the_html_report_is_left_alone_when_its_orphan_goes(self):
        raw, page = self._orphan(self.A)
        self._db(self.B)
        victim = self.root / "victim.html"
        victim.write_text("keep")
        page.unlink()
        page.symlink_to(victim)
        old = time.time() - HOURS_25
        os.utime(page, (old, old), follow_symlinks=False)
        os.utime(victim, (old, old))
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [raw])
        self.assertFalse(raw.exists())
        self.assertTrue(page.is_symlink())
        self.assertTrue(victim.exists())

    def test_dry_run_deletes_nothing_and_returns_the_same_list(self):
        raw, page = self._orphan(self.A)
        self._db(self.B)
        planned = run.prune_orphan_reports(self.root, keep=1, dry_run=True)
        self.assertEqual(planned, [raw])
        self.assertTrue(raw.is_dir())
        self.assertTrue(page.is_file())
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), planned)

    def test_keep_zero_disables_it(self):
        raw, _ = self._orphan(self.A)
        self._db(self.B)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=0), [])
        self.assertTrue(raw.is_dir())

    def test_a_legacy_orphan_follows_the_same_rule(self):
        legacy, newer = "20260101T000000Z", "20260102T000000Z"
        raw = self.root / f"report-{legacy}"
        raw.mkdir()
        (raw / "Test1.json").write_text("{}")
        page = self.root / f"report-{legacy}.html"
        page.write_text("<html>")
        old = time.time() - HOURS_25
        for path in (raw / "Test1.json", raw, page):
            os.utime(path, (old, old))
        make_db(self.root / f"cats-results-{newer}.db", run_id=newer)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [raw])
        self.assertFalse(page.exists())

    def test_the_annotated_directory_is_nobodys(self):
        legacy, newer = "20260101T000000Z", "20260102T000000Z"
        annotated = self.root / f"report-{legacy}-annotated"
        annotated.mkdir()
        old = time.time() - HOURS_25
        os.utime(annotated, (old, old))
        make_db(self.root / f"cats-results-{newer}.db", run_id=newer)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertTrue(annotated.is_dir())

    def test_an_unlistable_directory_returns_nothing(self):
        self.assertEqual(run.prune_orphan_reports(self.root / "missing", keep=1), [])


class TestPruneStaleMarkers(unittest.TestCase):
    """#160: a marker whose run has neither a database nor a raw report is removed once it may not be running."""

    A = "20260101T000000Z-aaaaaa"
    B = "20260102T000000Z-bbbbbb"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _marker(self, run_id, *, aged=True):
        marker = self.root / f"cats-results.{run_id}.running"
        marker.touch()
        if aged:
            old = time.time() - HOURS_25
            os.utime(marker, (old, old))
        return marker

    def test_an_aged_marker_alone_is_removed(self):
        marker = self._marker(self.A)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [])
        self.assertFalse(marker.exists())

    def test_a_marker_touched_a_minute_ago_is_kept(self):
        marker = self._marker(self.A, aged=False)
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(marker.exists())

    def test_a_marker_whose_run_has_a_database_is_not_this_passs(self):
        marker = self._marker(self.A)
        database = make_db(self.root / f"cats-results.{self.A}.db", run_id=self.A)
        old = time.time() - HOURS_25
        os.utime(database, (old, old))
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(marker.exists())

    def test_a_marker_whose_run_has_a_raw_report_is_left_to_the_orphan_rule(self):
        marker = self._marker(self.A)
        raw = self.root / f"cats-report.{self.A}.raw"
        raw.mkdir()
        old = time.time() - HOURS_25
        os.utime(raw, (old, old))
        make_db(self.root / f"cats-results.{self.B}.db", run_id=self.B)
        self.assertEqual(run.prune_orphan_reports(self.root, keep=1), [raw])
        self.assertFalse(marker.exists())

    def test_a_marker_is_kept_while_the_runs_html_report_is_fresh(self):
        marker = self._marker(self.A)
        page = self.root / f"cats-report.{self.A}.html"
        page.write_text("<html>")
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(marker.exists())
        self.assertTrue(page.exists())

    def test_an_html_report_alone_is_never_removed(self):
        page = self.root / f"cats-report.{self.A}.html"
        page.write_text("<html>")
        old = time.time() - HOURS_25
        os.utime(page, (old, old))
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(page.exists())

    def test_a_marker_that_is_not_a_regular_file_is_kept(self):
        victim = self.root / "victim"
        victim.write_text("keep")
        link = self.root / f"cats-results.{self.A}.running"
        link.symlink_to(victim)
        old = time.time() - HOURS_25
        os.utime(link, (old, old), follow_symlinks=False)
        folder = self.root / f"cats-results.{self.B}.running"
        folder.mkdir()
        os.utime(folder, (old, old))
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(link.is_symlink())
        self.assertTrue(victim.exists())
        self.assertTrue(folder.is_dir())

    def test_dry_run_and_keep_zero_remove_nothing(self):
        marker = self._marker(self.A)
        run.prune_orphan_reports(self.root, keep=1, dry_run=True)
        run.prune_orphan_reports(self.root, keep=0)
        self.assertTrue(marker.exists())

    def test_a_look_alike_name_is_never_removed(self):
        other = self.root / f"cats-results.{self.A}.running.bak"
        other.touch()
        old = time.time() - HOURS_25
        os.utime(other, (old, old))
        run.prune_orphan_reports(self.root, keep=1)
        self.assertTrue(other.exists())


class TestPruneLeftovers(unittest.TestCase):
    """#182: sidecars and HTML reports a killed prune orphaned are removed once they are 24 hours old."""

    UNIVERSAL = "20260101T000000Z-ab12cd"
    LEGACY = "20260102T000000Z"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.now = time.time()

    def _file(self, name: str, age: float = HOURS_25) -> Path:
        path = self.root / name
        path.write_text("x")
        os.utime(path, (self.now - age, self.now - age))
        return path

    def _db(self, run_id: str) -> Path:
        name = f"cats-results-{run_id}.db" if "-" not in run_id else f"cats-results.{run_id}.db"
        return make_db(self.root / name, run_id=run_id)

    def test_orphan_sidecars_are_removed_when_old(self):
        wal = self._file(f"cats-results.{self.UNIVERSAL}.db-wal")
        shm = self._file(f"cats-results.{self.UNIVERSAL}.db-shm")
        removed = run.prune_leftovers(self.root, now=self.now)
        self.assertEqual(sorted(removed), sorted([wal, shm]))
        self.assertFalse(wal.exists() or shm.exists())

    def test_an_orphan_classify_marker_is_removed_when_old(self):
        marker = self._file(f"cats-results.{self.UNIVERSAL}.db.classifying")
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [marker])
        self.assertFalse(marker.exists())

    def test_young_orphan_sidecars_stay(self):
        wal = self._file(f"cats-results.{self.UNIVERSAL}.db-wal", age=3600)
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(wal.exists())

    def test_sidecars_of_an_existing_database_stay_at_any_age(self):
        self._db(self.UNIVERSAL)
        wal = self._file(f"cats-results.{self.UNIVERSAL}.db-wal", age=10 * HOURS_25)
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(wal.exists())

    def test_a_symlink_or_directory_named_like_an_orphan_sidecar_stays(self):
        victim = self._file("victim.txt")
        link = self.root / f"cats-results.{self.UNIVERSAL}.db-wal"
        link.symlink_to(victim.name)
        folder = self.root / f"cats-results.{self.UNIVERSAL}.db-shm"
        folder.mkdir()
        os.utime(folder, (self.now - HOURS_25, self.now - HOURS_25))
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(link.is_symlink() and victim.exists() and folder.is_dir())

    def test_a_name_that_is_no_run_database_stays(self):
        other = self._file("notes.db-wal")
        also = self._file(f"cats-results.{self.UNIVERSAL}.db.bak-wal")
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(other.exists() and also.exists())

    def test_orphan_html_report_is_removed_when_old(self):
        html = self._file(f"cats-report.{self.UNIVERSAL}.html")
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [html])
        self.assertFalse(html.exists())

    def test_html_report_with_a_raw_report_directory_stays(self):
        html = self._file(f"cats-report.{self.UNIVERSAL}.html")
        (self.root / f"cats-report.{self.UNIVERSAL}.raw").mkdir()
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(html.exists())

    def test_html_report_with_a_database_stays(self):
        self._db(self.UNIVERSAL)
        html = self._file(f"cats-report.{self.UNIVERSAL}.html")
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(html.exists())

    def test_young_orphan_html_report_stays(self):
        html = self._file(f"cats-report.{self.UNIVERSAL}.html", age=3600)
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(html.exists())

    def test_legacy_names_follow_the_same_rule(self):
        wal = self._file(f"cats-results-{self.LEGACY}.db-wal")
        html = self._file(f"report-{self.LEGACY}.html")
        self.assertEqual(sorted(run.prune_leftovers(self.root, now=self.now)), sorted([wal, html]))
        kept = self._file("report-20260103T000000Z.html")
        (self.root / "report-20260103T000000Z").mkdir()
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(kept.exists())

    def test_a_run_with_a_marker_keeps_its_html_report_and_sidecars_in_either_form(self):
        for run_id, marker_name, html_name, wal_name in (
            (
                self.UNIVERSAL,
                f"cats-results.{self.UNIVERSAL}.running",
                f"cats-report.{self.UNIVERSAL}.html",
                f"cats-results.{self.UNIVERSAL}.db-wal",
            ),
            (
                self.LEGACY,
                f"cats-results-{self.LEGACY}.running",
                f"report-{self.LEGACY}.html",
                f"cats-results-{self.LEGACY}.db-shm",
            ),
        ):
            with self.subTest(run_id=run_id):
                marker = self._file(marker_name, age=10 * HOURS_25)
                html = self._file(html_name)
                wal = self._file(wal_name)
                self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
                self.assertTrue(html.exists() and wal.exists())
                marker.unlink()
                self.assertEqual(sorted(run.prune_leftovers(self.root, now=self.now)), sorted([html, wal]))

    def test_annotated_report_and_look_alikes_stay(self):
        other = self._file(f"report-{self.LEGACY}-annotated.html")
        also = self._file(f"cats-report.{self.UNIVERSAL}.html.bak")
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])
        self.assertTrue(other.exists() and also.exists())

    def test_dry_run_returns_the_same_list_and_removes_nothing(self):
        wal = self._file(f"cats-results.{self.UNIVERSAL}.db-wal")
        html = self._file(f"cats-report.{self.UNIVERSAL}.html")
        planned = run.prune_leftovers(self.root, now=self.now, dry_run=True)
        self.assertTrue(wal.exists() and html.exists())
        self.assertEqual(planned, run.prune_leftovers(self.root, now=self.now))

    def test_a_second_call_returns_nothing(self):
        self._file(f"cats-results.{self.UNIVERSAL}.db-wal")
        self.assertEqual(len(run.prune_leftovers(self.root, now=self.now)), 1)
        self.assertEqual(run.prune_leftovers(self.root, now=self.now), [])

    def test_an_unlink_that_raises_is_logged_and_skipped(self):
        wal = self._file(f"cats-results.{self.UNIVERSAL}.db-wal")
        html = self._file(f"cats-report.{self.UNIVERSAL}.html")
        real = Path.unlink

        def flaky(path, *args, **kwargs):
            if path == wal:
                raise PermissionError("denied")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", flaky), self.assertLogs("catslib.runner", "WARNING") as logs:
            removed = run.prune_leftovers(self.root, now=self.now)
        self.assertEqual(removed, [html])
        self.assertTrue(wal.exists())
        self.assertIn("denied", "\n".join(logs.output))

    def test_a_missing_directory_returns_nothing(self):
        with self.assertLogs("catslib.runner", "WARNING"):
            self.assertEqual(run.prune_leftovers(self.root / "absent", now=self.now), [])

    def test_a_prune_killed_after_the_database_unlink_is_finished_by_the_next_one(self):
        import cats_tool as CT
        from cats_fixtures import make_config

        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        old_id, new_id = "20260101T000000Z", "20260105T000000Z"
        for run_id in (old_id, new_id):
            make_db(config.results_dir / f"cats-results-{run_id}.db", run_id=run_id)
        (config.results_dir / f"cats-results-{old_id}.db-wal").write_text("x")
        (config.results_dir / f"cats-results-{old_id}.db-shm").write_text("x")
        (config.results_dir / f"report-{old_id}.html").write_text("x")
        args = mock.Mock(keep=1, dry_run=False)
        real_unlink = Path.unlink

        def dying(path, *a, **kw):
            if path.name.endswith(("-wal", "-shm")):
                raise RuntimeError("killed")
            return real_unlink(path, *a, **kw)

        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(Path, "unlink", dying),
            self.assertRaises(RuntimeError),
        ):
            CT.cmd_prune(args)
        left = sorted(p.name for p in config.results_dir.iterdir() if old_id in p.name)
        self.assertEqual(
            left, [f"cats-results-{old_id}.db-shm", f"cats-results-{old_id}.db-wal", f"report-{old_id}.html"]
        )

        later = time.time() + HOURS_25
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(time, "time", return_value=later),
            contextlib.redirect_stdout(out),
        ):
            CT.cmd_prune(args)
        self.assertEqual([p.name for p in config.results_dir.iterdir() if old_id in p.name], [])
        self.assertIn("leftover file(s)", out.getvalue())
        self.assertNotIn("Total: 3 database", out.getvalue())

    def _leftover_config(self):
        from cats_fixtures import make_config

        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        make_db(config.results_dir / f"cats-results-{self.LEGACY}.db", run_id=self.LEGACY)
        wal = config.results_dir / f"cats-results.{self.UNIVERSAL}.db-wal"
        wal.write_text("x")
        os.utime(wal, (self.now - HOURS_25, self.now - HOURS_25))
        return config, wal

    def _cmd_prune(self, config, **argv):
        import cats_tool as CT

        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(time, "time", return_value=self.now),
            contextlib.redirect_stdout(out),
        ):
            CT.cmd_prune(mock.Mock(**argv))
        return out.getvalue()

    def test_cmd_prune_with_keep_zero_leaves_the_leftovers(self):
        config, wal = self._leftover_config()
        self.assertIn("Nothing to prune", self._cmd_prune(config, keep=0, dry_run=False))
        self.assertTrue(wal.exists())

    def test_cmd_prune_with_keep_one_removes_the_leftovers(self):
        config, wal = self._leftover_config()
        out = self._cmd_prune(config, keep=1, dry_run=False)
        self.assertFalse(wal.exists())
        self.assertIn("Deleted 1 leftover file(s)", out)

    def test_cmd_prune_dry_run_lists_the_leftovers_and_removes_nothing(self):
        config, wal = self._leftover_config()
        out = self._cmd_prune(config, keep=1, dry_run=True)
        self.assertTrue(wal.exists())
        self.assertIn("Would delete 1 leftover file(s)", out)


if __name__ == "__main__":
    unittest.main()
