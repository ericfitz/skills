import argparse
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import cats_tool as CT
import runfiles
from cats_fixtures import CONFIG, _tmp_dir, cats_json, make_config
from cats_fixtures import make_db as make_meta_db
from repobuilder import git_commit_all, git_init
from catslib import config as cfg
from catslib import parse as P
from catslib import results
from catslib import runner as run
from catslib.classify import ClassifyError
from catslib.rules import RuleError
from test_cats_classify import _downgrade_run_meta_to_prefix_schema


def make_db(case: unittest.TestCase, config, run_id: str = runfiles.EXAMPLE_RUN_ID) -> Path:
    """Parse one Test*.json into a real database under config.results_dir, named for ``run_id``."""
    report = _tmp_dir(case)
    (report / "Test1.json").write_text(json.dumps(cats_json()))
    db = results.db_path(config.repo_root, run_id)
    db.parent.mkdir(parents=True, exist_ok=True)
    P.parse_report(report, db, {"run_id": run_id})
    return db


def run_main(argv, stdin: str | None = None) -> tuple[int, str, str]:
    """Run CT.main() with ``argv``; (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    patches = [mock.patch.object(sys, "argv", ["cats_tool.py", *argv])]
    if stdin is not None:
        patches.append(mock.patch.object(sys, "stdin", io.StringIO(stdin)))
    with redirect_stdout(out), redirect_stderr(err):
        for patch in patches:
            patch.start()
        try:
            CT.main()
        except SystemExit as exc:
            code = exc.code
        finally:
            for patch in patches:
                patch.stop()
    return code, out.getvalue(), err.getvalue()


class TestRunSelection(unittest.TestCase):
    ID = runfiles.EXAMPLE_RUN_ID

    def _call(self, config, argv, stdin=None):
        with mock.patch.object(CT, "load", return_value=config):
            return run_main(argv, stdin)

    def test_run_value_is_vetted_by_every_reader(self):
        for command in ("classify", "query", "report"):
            for value in ("../x", "/etc/passwd", "", self.ID + "\n", self.ID.upper(), "20260727T204514Z\n"):
                with self.subTest(command=command, value=value):
                    config = make_config(self)
                    code, _out, err = self._call(config, [command, "--run", value])
                    self.assertEqual(code, 2)
                    self.assertIn("--run", err)
                    self.assertFalse(config.results_dir.exists())

    def test_removed_flags_are_gone(self):
        for argv in (
            ["classify", "--db", "x"],
            ["query", "--db", "x"],
            ["report", "--db", "x"],
            ["report", "--out", "x"],
            ["classify", "--rules", "x"],
        ):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                CT.build_parser().parse_args(argv)
            self.assertEqual(ctx.exception.code, 2)

    def test_default_run_is_latest_and_an_id_selects_its_own_database(self):
        config = make_config(self)
        older = "20261201T000000Z-aaaaaa"
        newer = "20261202T000000Z-bbbbbb"
        make_db(self, config, older)
        make_db(self, config, newer)
        results.point_latest(config.results_dir, results.db_path(config.repo_root, older))
        sql = "SELECT run_id FROM run_meta"
        code, out, err = self._call(config, ["query", "--json", "--sql", sql])
        self.assertEqual((code, json.loads(out)), (0, [{"run_id": older}]), err)
        code, out, err = self._call(config, ["query", "--run", newer, "--json", "--sql", sql])
        self.assertEqual((code, json.loads(out)), (0, [{"run_id": newer}]), err)

    def test_a_missing_latest_names_the_remedy(self):
        config = make_config(self)
        code, _out, err = self._call(config, ["query"])
        self.assertEqual(code, 2)
        self.assertIn("latest.db", err)
        self.assertIn("cats_tool.py run", err)


class TestLoad(unittest.TestCase):
    def _chdir(self, path: Path) -> None:
        cwd = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, cwd)

    def _repo(self, *, config: bool = True) -> Path:
        root = git_init(_tmp_dir(self)).resolve()
        (root / "openapi.json").write_text("{}")
        if config:
            self._write_config(root)
        return root

    def _write_config(self, where: Path) -> Path:
        path = where / ".local" / "cats" / "config.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(
            "version: 1\nspec: openapi.json\nserver: http://localhost:8080\n"
            "false_positives: fp.yaml\nidentities:\n  admin: {token_cmd: 'echo t'}\n"
        )
        return path

    def _fails(self) -> str:
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT.load()
        self.assertEqual(ctx.exception.code, 2)
        return err.getvalue()

    def test_config_is_found_from_a_subdirectory(self):
        root = self._repo()
        sub = root / "a" / "b"
        sub.mkdir(parents=True)
        self._chdir(sub)
        config = CT.load()
        self.assertEqual(config.repo_root, root)
        self.assertEqual(config.config_path, root / ".local" / "cats" / "config.yaml")

    def test_a_config_below_the_top_level_is_not_used(self):
        root = self._repo(config=False)
        sub = root / "old"
        sub.mkdir()
        self._write_config(sub)
        self._chdir(sub)
        err = self._fails()
        self.assertIn(str(root), err)
        self.assertIn("/test-api-fuzzing:init", err)

    def test_a_linked_worktree_uses_the_main_checkouts_config_and_its_own_tree(self):
        main = self._repo()
        (main / ".gitignore").write_text(".local/\n")
        git_commit_all(main)
        linked = _tmp_dir(self).resolve() / "linked"
        runfiles._git(main, "worktree", "add", "-q", str(linked), "-b", "side")
        linked = linked.resolve()
        self.assertFalse((linked / ".local").exists())
        self._chdir(linked)
        config = CT.load()
        self.assertEqual(config.config_path, main / ".local" / "cats" / "config.yaml")
        self.assertEqual(config.repo_root, linked)
        self.assertEqual(config.spec, linked / "openapi.json")
        self.assertEqual(config.results_dir, main / ".local" / "cats" / "results")

    def test_no_config_names_the_project_root(self):
        root = self._repo(config=False)
        self._chdir(root)
        err = self._fails()
        self.assertIn(f"No .local/cats/config.yaml for {root}.", err)
        self.assertIn("Run /test-api-fuzzing:init to create one.", err)


class TestOpenResultsDb(unittest.TestCase):
    """Critical fix: results.resolve only checks that a file of the right name exists — a stale,
    truncated, or plain-wrong database must not reach a raw sqlite3 traceback the
    first time a query touches it."""

    def test_non_sqlite_file_fails_cleanly(self):
        garbage = _tmp_dir(self) / "garbage.db"
        garbage.write_text("this is not a sqlite database")
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT.open_results_db(garbage)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("not a valid CATS results database", err.getvalue())

    def test_sqlite_db_without_run_meta_fails_cleanly(self):
        bogus = _tmp_dir(self) / "bogus.db"
        conn = sqlite3.connect(bogus)
        conn.execute("CREATE TABLE foo (x int)")
        conn.commit()
        conn.close()
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT.open_results_db(bogus)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("no run_meta table", err.getvalue())

    def test_a_finished_run_opens_without_creating_sidecars(self):
        from cats_fixtures import finished_wal_db

        directory = _tmp_dir(self)
        db = finished_wal_db(directory, runfiles.EXAMPLE_RUN_ID)
        before = sorted(p.name for p in directory.iterdir())
        CT.open_results_db(db).close()
        self.assertEqual(sorted(p.name for p in directory.iterdir()), before)

    def test_a_reader_of_an_unfinished_run_sees_the_wal(self):
        from cats_fixtures import finished_wal_db

        db = finished_wal_db(_tmp_dir(self), runfiles.EXAMPLE_RUN_ID, finished=False)
        writer = sqlite3.connect(db)
        try:
            writer.execute("CREATE TABLE late (x)")
            writer.execute("INSERT INTO late VALUES (7)")
            writer.commit()
            conn = CT.open_results_db(db)
            try:
                self.assertEqual(conn.execute("SELECT x FROM late").fetchone()[0], 7)
            finally:
                conn.close()
        finally:
            writer.close()

    def test_valid_db_opens_read_only(self):
        config = make_config(self)
        db = make_db(self, config)
        conn = CT.open_results_db(db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tests").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DROP TABLE tests")
        finally:
            conn.close()


class TestClassifyDryRun(unittest.TestCase):
    ID = runfiles.EXAMPLE_RUN_ID
    RULE_400 = "version: 1\nrules:\n  - id: R1\n    why: test\n    when: {response_code: 400}\n"

    def _call(self, config, argv, stdin=None):
        with mock.patch.object(CT, "load", return_value=config):
            return run_main(argv, stdin)

    def _snapshot(self, config):
        def entries(root):
            return sorted(str(p.relative_to(root)) for p in root.rglob("*") if not p.name.endswith(("-wal", "-shm")))

        temp = Path(tempfile.gettempdir())
        return entries(config.repo_root), entries(temp)

    def test_dry_run_writes_nothing(self):
        config = make_config(self)
        (config.repo_root / "fp.yaml").write_text(self.RULE_400)
        db = make_db(self, config)
        before, entries = db.read_bytes(), self._snapshot(config)
        code, out, err = self._call(config, ["classify", "--run", self.ID, "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertIn("flagged: 1 / 1", out)
        self.assertIn(f"(dry run: {db} was opened read-only; the database was not modified)", out)
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(self._snapshot(config), entries)

    def test_dry_run_on_a_database_without_classified_at_adds_no_column(self):
        config = make_config(self)
        (config.repo_root / "fp.yaml").write_text(self.RULE_400)
        db = make_db(self, config)
        _downgrade_run_meta_to_prefix_schema(db)
        before = db.read_bytes()
        code, out, err = self._call(config, ["classify", "--run", self.ID, "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertIn("flagged: 1 / 1", out)
        self.assertNotIn("Newly", out)
        self.assertEqual(db.read_bytes(), before)
        conn = sqlite3.connect(db)
        try:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(run_meta)")]
        finally:
            conn.close()
        self.assertNotIn("classified_at", columns)

    def test_non_dry_run_mutates_db(self):
        config = make_config(self)
        (config.repo_root / "fp.yaml").write_text(self.RULE_400)
        db = make_db(self, config)
        before = db.read_bytes()
        code, _out, err = self._call(config, ["classify", "--run", self.ID])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(db.read_bytes(), before)

    def test_draft_rules_come_from_stdin_and_touch_neither_database_nor_rules_file(self):
        config = make_config(self)
        db = make_db(self, config)
        before_db = db.read_bytes()
        before_rules = (config.repo_root / "fp.yaml").read_text()
        draft = "- id: DRAFT\n  why: test\n  when: {response_code: 400}\n"
        code, out, err = self._call(config, ["classify", "--run", self.ID, "--dry-run", "--draft"], draft)
        self.assertEqual(code, 0, err)
        self.assertIn("flagged: 1 / 1", out)
        self.assertIn("By rule", out)
        self.assertIn("DRAFT", out)
        self.assertEqual(db.read_bytes(), before_db)
        self.assertEqual((config.repo_root / "fp.yaml").read_text(), before_rules)

    def test_draft_without_dry_run_exits_2(self):
        config = make_config(self)
        make_db(self, config)
        code, _out, err = self._call(config, ["classify", "--draft"], "- id: X\n")
        self.assertEqual(code, 2)
        self.assertIn("--draft needs --dry-run", err)

    def test_draft_refuses_a_terminal_stdin(self):
        config = make_config(self)
        make_db(self, config)

        class Tty(io.StringIO):
            def isatty(self):
                return True

        argv = ["cats_tool.py", "classify", "--run", self.ID, "--dry-run", "--draft"]
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(sys, "stdin", Tty("")),
            mock.patch.object(sys, "argv", argv),
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("pipe the draft rules", err.getvalue())

    def test_a_bad_draft_names_stdin(self):
        config = make_config(self)
        (config.repo_root / "fp.yaml").write_text(self.RULE_400)
        db = make_db(self, config)
        before = db.read_bytes()
        one = "- id: A\n  why: w\n  when: {response_code: 400}\n"
        for draft in (one + one, "id: not-a-list\n", "- id: R1\n  why: w\n  when: {response_code: 400}\n"):
            with self.subTest(draft=draft):
                code, _out, err = self._call(config, ["classify", "--run", self.ID, "--dry-run", "--draft"], draft)
                self.assertEqual(code, 2)
                self.assertIn("<stdin>", err)
        self.assertEqual(db.read_bytes(), before)

    def test_an_empty_draft_exits_2(self):
        config = make_config(self)
        make_db(self, config)
        for draft in ("", "[]\n", "   \n"):
            with self.subTest(draft=draft):
                code, _out, err = self._call(config, ["classify", "--run", self.ID, "--dry-run", "--draft"], draft)
                self.assertEqual(code, 2)
                self.assertIn("<stdin>", err)


class TestCmdReport(unittest.TestCase):
    def _report(self, config, *argv):
        with mock.patch.object(CT, "load", return_value=config):
            return run_main(["report", *argv])

    def test_report_is_written_beside_its_database_and_printed(self):
        config = make_config(self)
        db = make_db(self, config)
        code, out, err = self._report(config)  # the default is latest
        self.assertEqual(code, 2, "no latest.db yet")
        results.point_latest(config.results_dir, db)
        code, out, err = self._report(config)
        self.assertEqual(code, 0, err)
        expected = db.parent / f"cats-report.{runfiles.EXAMPLE_RUN_ID}.html"
        self.assertIn(f"report: {expected}", out)
        self.assertIn("<html", expected.read_text(encoding="utf-8").lower())

    def test_report_of_a_legacy_database_keeps_the_legacy_name(self):
        config = make_config(self)
        make_db(self, config, "20260727T204514Z")
        code, out, err = self._report(config, "--run", "20260727T204514Z")
        self.assertEqual(code, 0, err)
        self.assertTrue((config.results_dir / "report-20260727T204514Z.html").is_file())
        self.assertIn("report-20260727T204514Z.html", out)

    def test_report_twice_replaces_the_file(self):
        config = make_config(self)
        db = make_db(self, config)
        for _ in range(2):
            code, _out, err = self._report(config, "--run", runfiles.EXAMPLE_RUN_ID)
            self.assertEqual(code, 0, err)
        names = sorted(p.name for p in db.parent.iterdir() if "report" in p.name)
        self.assertEqual(names, [f"cats-report.{runfiles.EXAMPLE_RUN_ID}.html"])


class TestTypedErrorsReachExit2(unittest.TestCase):
    """Every typed error from the five library modules must become a clean stderr
    message and exit(2) through main()'s central dispatch, never a traceback."""

    def _run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["cats_tool.py", *argv]),
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.main()
        return ctx.exception.code, err.getvalue()

    def test_config_error(self):
        with mock.patch.object(CT, "load", side_effect=cfg.ConfigError("boom config")):
            code, err = self._run_main(["doctor"])
        self.assertEqual(code, 2)
        self.assertIn("boom config", err)

    def test_rule_error(self):
        config = make_config(self)
        make_db(self, config)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "load_rules", side_effect=RuleError("boom rules")),
        ):
            code, err = self._run_main(["classify", "--run", runfiles.EXAMPLE_RUN_ID])
        self.assertEqual(code, 2)
        self.assertIn("boom rules", err)

    def test_classify_error(self):
        config = make_config(self)
        make_db(self, config)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "classify_db", side_effect=ClassifyError("boom classify")),
        ):
            code, err = self._run_main(["classify", "--run", runfiles.EXAMPLE_RUN_ID])
        self.assertEqual(code, 2)
        self.assertIn("boom classify", err)

    def test_hook_error(self):
        config = make_config(self)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", side_effect=run.HookError("boom hook")),
        ):
            code, err = self._run_main(["run"])
        self.assertEqual(code, 2)
        self.assertIn("boom hook", err)

    def test_preflight_error(self):
        config = make_config(self)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", side_effect=run.PreflightError("boom preflight")),
        ):
            code, err = self._run_main(["run"])
        self.assertEqual(code, 2)
        self.assertIn("boom preflight", err)

    def test_sqlite_error_from_run_summary(self):
        """A malformed database reached via a path that does NOT go through
        open_results_db (here: _print_run_summary -> reporting.summary() ->
        report._connect(), all inside cmd_run) must still exit 2, not traceback.
        Regression test for the class of bug fixed twice at two call sites
        (cmd_report directly, and here via the summary() rewiring) before being
        closed once at main()'s except tuple."""
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        bad_db = config.results_dir / "bad.db"
        bad_db.write_text("not a real sqlite database")
        result = run.RunResult(
            run_id="R1",
            db_path=bad_db,
            report_dir=config.results_dir,
            cats_exit_code=0,
            parse_stats=P.ParseStats(processed=1),
            classify_result=None,
        )
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", return_value=result),
        ):
            code, err = self._run_main(["run"])
        self.assertEqual(code, 2)
        # This backstop is intentionally less specific than open_results_db's
        # per-site guard (no path prefix) — it's just sqlite3's own message.
        self.assertIn("file is not a database", err)


class TestQueryCleanErrors(unittest.TestCase):
    """The `query` default (canned-summary) branch is the path a stale or
    mistyped run actually hits; the --sql branch was already guarded."""

    def test_query_on_non_sqlite_db_exits_2_cleanly(self):
        config = make_config(self)
        garbage = results.db_path(config.repo_root, runfiles.EXAMPLE_RUN_ID)
        garbage.parent.mkdir(parents=True, exist_ok=True)
        garbage.write_text("nope")

        args = argparse.Namespace(run=runfiles.EXAMPLE_RUN_ID, sql=None, json=False)
        err = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            redirect_stdout(io.StringIO()),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_query(args)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("not a valid CATS results database", err.getvalue())

    def test_query_on_non_catslib_db_exits_2_cleanly(self):
        config = make_config(self)
        bogus = results.db_path(config.repo_root, runfiles.EXAMPLE_RUN_ID)
        bogus.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(bogus)
        conn.execute("CREATE TABLE foo (x int)")
        conn.commit()
        conn.close()

        args = argparse.Namespace(run=runfiles.EXAMPLE_RUN_ID, sql=None, json=False)
        err = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            redirect_stdout(io.StringIO()),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_query(args)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("no run_meta table", err.getvalue())

    def test_destructive_sql_fails_cleanly_and_db_is_unmodified(self):
        config = make_config(self)
        db = make_db(self, config)
        before = db.read_bytes()

        args = argparse.Namespace(run=runfiles.EXAMPLE_RUN_ID, sql="DROP TABLE tests", json=False)
        err = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            redirect_stdout(io.StringIO()),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_query(args)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("SQL error", err.getvalue())
        self.assertEqual(db.read_bytes(), before, "query must open the database read-only")

    def test_json_without_sql_rejected(self):
        args = argparse.Namespace(run=None, sql=None, json=True)
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT.cmd_query(args)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--json requires --sql", err.getvalue())

    def test_json_with_sql_still_works(self):
        config = make_config(self)
        make_db(self, config)
        args = argparse.Namespace(run=runfiles.EXAMPLE_RUN_ID, sql="SELECT COUNT(*) AS n FROM tests", json=True)
        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_query(args)
        self.assertEqual(json.loads(out.getvalue()), [{"n": 1}])


class TestDoctorUsesSharedChecks(unittest.TestCase):
    """doctor must be a thin printer over runner.checks(), not an independent
    reimplementation — otherwise the two silently drift, as they had before."""

    def test_prints_every_check_and_exits_1_on_any_failure(self):
        config = make_config(self)
        fake_checks = [("a", True, "ok"), ("b", False, "bad detail")]
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "checks", return_value=fake_checks),
            redirect_stdout(out),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_doctor(argparse.Namespace())
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("✓ a: ok", out.getvalue())
        self.assertIn("✗ b: bad detail", out.getvalue())

    def test_exits_0_when_all_pass(self):
        config = make_config(self)
        fake_checks = [("a", True, "ok")]
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "checks", return_value=fake_checks),
            redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_doctor(argparse.Namespace())
        self.assertEqual(ctx.exception.code, 0)


class TestDiscoverSpec(unittest.TestCase):
    def test_single_match_used(self):
        root = _tmp_dir(self)
        (root / "openapi.json").write_text("{}")
        self.assertEqual(CT._discover_spec(root, non_interactive=True), "openapi.json")

    def test_multiple_matches_exit_2(self):
        root = _tmp_dir(self)
        (root / "docs").mkdir()
        (root / "docs" / "openapi.json").write_text("{}")
        (root / "docs" / "openapi-v2.json").write_text("{}")
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT._discover_spec(root, non_interactive=True)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("Multiple OpenAPI spec candidates", err.getvalue())

    def test_no_matches_non_interactive_exits_2(self):
        root = _tmp_dir(self)
        with self.assertRaises(SystemExit) as ctx:
            CT._discover_spec(root, non_interactive=True)
        self.assertEqual(ctx.exception.code, 2)

    def test_interactive_prompt_accepts_existing_path(self):
        root = _tmp_dir(self)
        (root / "my").mkdir()
        (root / "my" / "spec.json").write_text("{}")
        with mock.patch("builtins.input", return_value="my/spec.json"):
            self.assertEqual(CT._discover_spec(root, non_interactive=False), "my/spec.json")

    def test_interactive_reprompts_on_nonexistent_path(self):
        root = _tmp_dir(self)
        (root / "real.json").write_text("{}")
        with mock.patch("builtins.input", side_effect=["missing.json", "real.json"]):
            self.assertEqual(CT._discover_spec(root, non_interactive=False), "real.json")


class TestCmdInit(unittest.TestCase):
    def _chdir(self, path: Path) -> None:
        cwd = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, cwd)

    def _args(self, **over):
        base = {
            "spec": None,
            "server": CT.DEFAULT_SERVER,
            "health_url": None,
            "rules": CT.DEFAULT_RULES,
            "non_interactive": True,
            "force": False,
        }
        base.update(over)
        return argparse.Namespace(**base)

    def test_writes_config_rules_and_results_dir(self):
        root = _tmp_dir(self)
        (root / "openapi.json").write_text("{}")
        self._chdir(root)

        out = io.StringIO()
        with redirect_stdout(out):
            CT.cmd_init(self._args())

        config_path = root / ".local" / "cats" / "config.yaml"
        self.assertTrue(config_path.exists())
        loaded = cfg.load_config(config_path)
        self.assertEqual(loaded.server, CT.DEFAULT_SERVER)

        rules_path = root / CT.DEFAULT_RULES
        self.assertTrue(rules_path.exists())
        self.assertTrue((root / ".local" / "cats" / "results").is_dir())
        self.assertNotIn(".gitignore", out.getvalue())

    def test_init_has_no_results_dir_flag(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            CT.build_parser().parse_args(["init", "--results-dir", "x"])
        self.assertEqual(ctx.exception.code, 2)

    def test_force_rewrites_a_config_that_carries_results_dir_and_leaves_the_rules_file(self):
        root = self._repo()
        self._chdir(root)
        config_path = root / ".local" / "cats" / "config.yaml"
        config_path.parent.mkdir(parents=True)
        config_path.write_text("version: 1\nresults_dir: test/results/cats\n")
        rules_path = root / CT.DEFAULT_RULES
        rules_path.parent.mkdir(parents=True)
        rules_path.write_bytes(b"version: 1\nrules: []\n# mine\n")
        before = rules_path.read_bytes()
        code, _, err = self._main("init", "--non-interactive", "--force")
        self.assertEqual(code, 0, err)
        self.assertNotIn("results_dir", config_path.read_text())
        self.assertEqual(cfg.load_config(config_path).server, CT.DEFAULT_SERVER)
        self.assertEqual(rules_path.read_bytes(), before)

    def test_existing_config_without_force_exits_0_and_leaves_it(self):
        root = _tmp_dir(self)
        (root / "openapi.json").write_text("{}")
        self._chdir(root)
        config_path = root / ".local" / "cats" / "config.yaml"
        config_path.parent.mkdir(parents=True)
        config_path.write_text("sentinel")

        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            CT.cmd_init(self._args())
        self.assertEqual(ctx.exception.code, 0)
        self.assertEqual(config_path.read_text(), "sentinel")
        self.assertIn("already exists", out.getvalue())
        self.assertIn("--force", out.getvalue())

    def test_no_spec_non_interactive_exits_2(self):
        root = _tmp_dir(self)
        self._chdir(root)
        with (
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as ctx,
        ):
            CT.cmd_init(self._args())
        self.assertEqual(ctx.exception.code, 2)

    def _repo(self) -> Path:
        root = git_init(_tmp_dir(self)).resolve()
        (root / "openapi.json").write_text("{}")
        return root

    def _main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, "argv", ["cats_tool.py", *argv]), redirect_stdout(out), redirect_stderr(err):
            try:
                CT.main()
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_init_from_a_subdirectory_writes_at_the_git_top_level(self):
        root = self._repo()
        sub = root / "services" / "api"
        sub.mkdir(parents=True)
        self._chdir(sub)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            CT.cmd_init(self._args())
        self.assertTrue((root / ".local" / "cats" / "config.yaml").is_file())
        self.assertTrue((root / CT.DEFAULT_RULES).is_file())
        self.assertEqual(list(sub.iterdir()), [])

    def test_init_outside_a_repository_uses_the_working_directory(self):
        root = _tmp_dir(self).resolve()
        (root / "openapi.json").write_text("{}")
        self._chdir(root)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            CT.cmd_init(self._args())
        self.assertTrue((root / ".local" / "cats" / "config.yaml").is_file())

    def test_init_refuses_a_spec_or_rules_path_outside_the_repository(self):
        for flag, value in (
            ("--spec", "../x.json"),
            ("--spec", "/abs/x.json"),
            ("--rules", "../fp.yaml"),
            ("--rules", "~/fp.yaml"),
        ):
            with self.subTest(flag=flag, value=value):
                root = self._repo()
                self._chdir(root)
                code, _, err = self._main("init", "--non-interactive", flag, value)
                self.assertEqual(code, 2)
                self.assertIn(flag, err)
                self.assertFalse((root / ".local").exists())
                self.assertFalse((root / "test").exists())

    def test_init_refuses_an_empty_or_top_level_spec_or_rules_value(self):
        for flag, value in (("--spec", ""), ("--spec", "."), ("--spec", "a/.."), ("--rules", ""), ("--rules", ".")):
            with self.subTest(flag=flag, value=value):
                root = self._repo()
                self._chdir(root)
                code, _, err = self._main("init", "--non-interactive", flag, value)
                self.assertEqual(code, 2)
                self.assertIn(flag, err)
                self.assertFalse((root / ".local").exists())
                self.assertFalse((root / "test").exists())

    def test_init_in_a_linked_worktree_writes_config_and_results_in_main_and_rules_in_the_worktree(self):
        main = self._repo()
        (main / ".local").mkdir()
        (main / ".gitignore").write_text(".local/\n")
        git_commit_all(main)
        linked = _tmp_dir(self).resolve() / "linked"
        runfiles._git(main, "worktree", "add", "-q", str(linked), "-b", "side")
        self._chdir(linked)
        code, _, err = self._main("init", "--non-interactive")
        self.assertEqual(code, 0, err)
        self.assertTrue((main / ".local" / "cats" / "config.yaml").is_file())
        self.assertTrue((main / ".local" / "cats" / "results").is_dir())
        self.assertTrue((linked / CT.DEFAULT_RULES).is_file())
        self.assertFalse((main / CT.DEFAULT_RULES).exists())
        self.assertFalse((linked / ".local").exists())

    def test_init_notes_an_unignored_results_directory(self):
        root = self._repo()
        self._chdir(root)
        code, _, err = self._main("init", "--non-interactive")
        self.assertEqual(code, 0)
        self.assertIn("is not ignored by git", err)
        self.assertIn("this tool never edits it", err)
        self.assertFalse((root / ".gitignore").exists())

    def test_init_is_silent_when_local_is_ignored(self):
        root = self._repo()
        (root / ".gitignore").write_text(".local/\n")
        self._chdir(root)
        code, _, err = self._main("init", "--non-interactive")
        self.assertEqual(code, 0)
        self.assertNotIn("not ignored", err)


class TestCmdRunPruning(unittest.TestCase):
    """cmd_run's --no-prune threading and its "Pruned ..." summary line
    (runner.execute itself is exercised end-to-end in test_cats_runner.py;
    these tests only cover cmd_run's own wiring, via a stubbed execute())."""

    def _args(self, **over):
        base = {
            "identity": None,
            "path": None,
            "rate": None,
            "blackbox": False,
            "skip_seed": False,
            "skip_parse": False,
            "allow_port_forward": False,
            "no_prune": False,
        }
        base.update(over)
        return argparse.Namespace(**base)

    def _result(self, config, db, **over):
        # Annotated because callers splat arbitrary overrides in via **over;
        # without it each **base kwarg is checked against the union of values.
        base: dict[str, Any] = {
            "run_id": "R1",
            "db_path": db,
            "report_dir": config.results_dir,
            "cats_exit_code": 0,
            "parse_stats": P.ParseStats(processed=1),
            "classify_result": None,
        }
        base.update(over)
        return run.RunResult(**base)

    def test_no_prune_flag_is_threaded_to_execute(self):
        config = make_config(self)
        db = make_db(self, config)
        captured = {}

        def fake_execute(_config, **kwargs):
            captured.update(kwargs)
            return self._result(config, db)

        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", side_effect=fake_execute),
            redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(self._args(no_prune=True))

        self.assertTrue(captured["no_prune"])

    def test_default_no_prune_is_false(self):
        config = make_config(self)
        db = make_db(self, config)
        captured = {}

        def fake_execute(_config, **kwargs):
            captured.update(kwargs)
            return self._result(config, db)

        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", side_effect=fake_execute),
            redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(self._args())

        self.assertFalse(captured["no_prune"])

    def test_pruned_results_are_reported_with_size_and_keep_runs(self):
        config = make_config(self)
        db = make_db(self, config)
        result = self._result(
            config,
            db,
            pruned=[config.results_dir / "cats-results-OLD.db"],
            pruned_bytes=4_500_000_000,
        )
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", return_value=result),
            redirect_stdout(out),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(self._args())

        text = out.getvalue()
        self.assertIn("Pruned 1 old run database(s)", text)
        self.assertIn("4.2 GB", text)
        self.assertIn(f"keep_runs: {config.keep_runs}", text)

    def test_nothing_printed_when_pruning_enabled_but_nothing_removed(self):
        config = make_config(self)
        db = make_db(self, config)
        result = self._result(config, db)  # pruned defaults to []
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", return_value=result),
            redirect_stdout(out),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(self._args())

        self.assertNotIn("Pruned", out.getvalue())

    def test_run_notes_an_unignored_results_directory(self):
        config = make_config(self)
        db = make_db(self, config)
        git_init(config.repo_root)
        err = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", return_value=self._result(config, db)),
            redirect_stdout(io.StringIO()),
            redirect_stderr(err),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(self._args())
        self.assertIn("is not ignored by git", err.getvalue())
        self.assertIn("this tool never edits it", err.getvalue())


class TestCmdPrune(unittest.TestCase):
    def _args(self, **over):
        base = {"keep": None, "dry_run": False}
        base.update(over)
        return argparse.Namespace(**base)

    def _seed(self, config, count):
        config.results_dir.mkdir(parents=True, exist_ok=True)
        ids = [f"202601{i:02d}T000000Z" for i in range(1, count + 1)]
        for run_id in ids:
            make_meta_db(config.results_dir / f"cats-results-{run_id}.db", run_id=run_id)
        return ids

    def test_prunes_down_to_config_keep_runs_by_default(self):
        config = make_config(self)
        self._seed(config, 7)  # config.keep_runs defaults to 5

        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_prune(self._args())

        remaining = list(config.results_dir.glob("cats-results-*.db"))
        self.assertEqual(len(remaining), config.keep_runs)
        self.assertIn("Total: 2 database(s)", out.getvalue())
        self.assertIn(f"keep_runs: {config.keep_runs}", out.getvalue())

    def test_keep_override(self):
        config = make_config(self)
        self._seed(config, 3)

        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(io.StringIO()):
            CT.cmd_prune(self._args(keep=1))

        remaining = list(config.results_dir.glob("cats-results-*.db"))
        self.assertEqual(len(remaining), 1)

    def test_dry_run_deletes_nothing(self):
        config = make_config(self)
        self._seed(config, 3)

        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_prune(self._args(keep=1, dry_run=True))

        self.assertEqual(len(list(config.results_dir.glob("cats-results-*.db"))), 3)
        self.assertIn("Would delete", out.getvalue())

    def test_latest_target_protected_standalone(self):
        config = make_config(self)
        ids = self._seed(config, 3)
        oldest = f"cats-results-{ids[0]}.db"
        (config.results_dir / "latest.db").symlink_to(oldest)

        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(io.StringIO()):
            CT.cmd_prune(self._args(keep=1))

        remaining = {p.name for p in config.results_dir.glob("cats-results-*.db")}
        self.assertIn(oldest, remaining)

    def test_a_run_that_may_be_in_progress_is_spared_and_counted(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        ids = ["20260101T000000Z", "20260102T000000Z"]
        make_meta_db(config.results_dir / f"cats-results-{ids[0]}.db", run_id=ids[0], finished=False)
        make_meta_db(config.results_dir / f"cats-results-{ids[1]}.db", run_id=ids[1])

        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_prune(self._args(keep=1))

        self.assertTrue((config.results_dir / f"cats-results-{ids[0]}.db").exists())
        self.assertIn("Nothing to prune", out.getvalue())
        self.assertIn("1 run(s) spared as possibly in progress", out.getvalue())

    def test_a_stamped_run_with_a_marker_is_spared(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        old, new = "20260101T000000Z-aaaaaa", "20260102T000000Z-bbbbbb"
        for run_id in (old, new):
            make_meta_db(config.results_dir / f"cats-results.{run_id}.db", run_id=run_id)
        (config.results_dir / f"cats-results.{old}.running").touch()

        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(io.StringIO()):
            CT.cmd_prune(self._args(keep=1))

        self.assertTrue((config.results_dir / f"cats-results.{old}.db").exists())

    def test_the_report_names_what_the_real_pass_removed(self):
        config = make_config(self)
        ids = self._seed(config, 3)
        out = io.StringIO()
        real = run.prune_run_dbs
        calls = []

        def spy(*args, **kwargs):
            calls.append(kwargs.get("now"))
            return real(*args, **kwargs)

        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "prune_run_dbs", spy),
            redirect_stdout(out),
        ):
            CT.cmd_prune(self._args(keep=1))

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertIn(f"Deleted cats-results-{ids[0]}.db", out.getvalue())
        self.assertNotIn(ids[2], out.getvalue())

    def test_prune_reports_the_databases_the_real_pass_removed_not_the_planned_ones(self):
        config = make_config(self)
        ids = self._seed(config, 3)
        planned = config.results_dir / f"cats-results-{ids[0]}.db"
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "prune_run_dbs", side_effect=[[planned], []]),
            redirect_stdout(out),
        ):
            CT.cmd_prune(self._args(keep=1))
        self.assertIn("Nothing to prune", out.getvalue())
        self.assertNotIn("Deleted", out.getvalue())

    def test_nothing_to_prune_message(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)

        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_prune(self._args())

        self.assertIn("Nothing to prune", out.getvalue())


class TestCmdParse(unittest.TestCase):
    SOURCE = "20261206T141503Z-3fa9c1"
    LEGACY = "20260727T204514Z"

    def _raw(self, config, name):
        raw = config.results_dir / name
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "Test1.json").write_text(json.dumps(cats_json()))
        return raw

    def _parse(self, config, run_value):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(sys, "argv", ["cats_tool.py", "parse", "--run", run_value]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                CT.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def _fields(self, out):
        return dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)

    def test_parse_reads_the_named_runs_raw_report_into_a_new_run(self):
        config = make_config(self)
        raw = self._raw(config, f"cats-report.{self.SOURCE}.raw")
        before = sorted(p.name for p in raw.iterdir())
        code, out, err = self._parse(config, self.SOURCE)
        self.assertEqual(code, 0, err)
        fields = self._fields(out)
        self.assertTrue(runfiles.is_run_id(fields["run_id"]))
        self.assertNotEqual(fields["run_id"], self.SOURCE)
        self.assertEqual(fields["db"], str(config.results_dir / f"cats-results.{fields['run_id']}.db"))
        self.assertEqual(fields["parsed from"], str(raw))
        self.assertEqual(sorted(p.name for p in raw.iterdir()), before)
        conn = sqlite3.connect(fields["db"])
        try:
            self.assertEqual(conn.execute("SELECT run_id FROM run_meta").fetchone()[0], fields["run_id"])
        finally:
            conn.close()

    def test_parse_marks_the_source_in_use_so_a_concurrent_prune_spares_it(self):
        config = make_config(self)
        raw = self._raw(config, f"cats-report.{self.SOURCE}.raw")
        old = time.time() - 25 * 3600
        os.utime(raw / "Test1.json", (old, old))
        os.utime(raw, (old, old))
        self.assertFalse(results.may_be_running(config.results_dir, self.SOURCE, now=time.time()))
        code, _, _ = self._parse(config, self.SOURCE)
        self.assertEqual(code, 0)
        self.assertTrue(results.may_be_running(config.results_dir, self.SOURCE, now=time.time()))
        self.assertTrue(raw.is_dir())

    def test_parse_reads_a_legacy_report_directory(self):
        config = make_config(self)
        raw = self._raw(config, f"report-{self.LEGACY}")
        code, out, err = self._parse(config, self.LEGACY)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._fields(out)["parsed from"], str(raw))

    def test_parse_rejects_latest_and_path_like_values(self):
        for value in (
            "../x",
            "/etc/passwd",
            "",
            self.SOURCE + "\n",
            self.SOURCE.upper(),
            self.LEGACY + "\n",
            "latest",
        ):
            with self.subTest(value=value):
                config = make_config(self)
                self._raw(config, f"cats-report.{self.SOURCE}.raw")
                results_before = sorted(p.name for p in config.results_dir.iterdir())
                temp_before = sorted(p.name for p in Path(tempfile.gettempdir()).iterdir())
                self.assertEqual(list(Path(tempfile.gettempdir()).glob("estack-*/runs/*")), [])
                code, _out, err = self._parse(config, value)
                self.assertEqual(code, 2)
                self.assertTrue(err.strip())
                self.assertEqual(sorted(p.name for p in config.results_dir.iterdir()), results_before)
                self.assertEqual(sorted(p.name for p in Path(tempfile.gettempdir()).iterdir()), temp_before)
                self.assertEqual(list(Path(tempfile.gettempdir()).glob("estack-*/runs/*")), [])

    def test_parse_names_a_missing_raw_report(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True)
        code, _out, err = self._parse(config, self.SOURCE)
        self.assertEqual(code, 2)
        self.assertIn(f"cats-report.{self.SOURCE}.raw", err)
        self.assertIn("retain_raw_report: true", err)
        self.assertIn("--skip-parse", err)
        self.assertIn("failed parse", err)

    def test_parse_redacts_the_configured_auth_header(self):
        config = make_config(self, CONFIG + 'auth:\n  header: X-Api-Key\n  template: "{token}"\n')
        raw = self._raw(config, f"cats-report.{self.SOURCE}.raw")
        data = cats_json()
        data["request"]["headers"] = [{"key": "X-Api-Key", "value": "plain-api-key-value"}]
        (raw / "Test1.json").write_text(json.dumps(data))
        code, out, err = self._parse(config, self.SOURCE)
        self.assertEqual(code, 0, err)
        conn = sqlite3.connect(self._fields(out)["db"])
        try:
            values = [
                r[0] for r in conn.execute("SELECT header_value FROM request_headers WHERE header_key = 'X-Api-Key'")
            ]
            blob = "".join(str(r) for r in conn.execute("SELECT * FROM request_headers"))
        finally:
            conn.close()
        self.assertTrue(values)
        self.assertNotIn("plain-api-key-value", blob)

    def test_parse_twice_makes_two_databases(self):
        config = make_config(self)
        self._raw(config, f"cats-report.{self.SOURCE}.raw")
        ids = []
        for _ in range(2):
            code, out, err = self._parse(config, self.SOURCE)
            self.assertEqual(code, 0, err)
            ids.append(self._fields(out)["run_id"])
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(len(list(config.results_dir.glob("cats-results.*.db"))), 2)


class TestOrphanReportsInTheTool(unittest.TestCase):
    """#160: `run` counts and `prune` lists the raw reports of runs without a database."""

    A = "20260101T000000Z-aaaaaa"
    B = "20260102T000000Z-bbbbbb"

    def _orphan(self, config):
        config.results_dir.mkdir(parents=True, exist_ok=True)
        make_meta_db(config.results_dir / f"cats-results.{self.B}.db", run_id=self.B)
        raw = config.results_dir / f"cats-report.{self.A}.raw"
        raw.mkdir()
        (raw / "Test1.json").write_text("x" * 2048)
        old = time.time() - 25 * 3600
        os.utime(raw / "Test1.json", (old, old))
        os.utime(raw, (old, old))
        return raw

    def _prune(self, config, **over):
        out = io.StringIO()
        args = argparse.Namespace(**{"keep": 1, "dry_run": False, **over})
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_prune(args)
        return out.getvalue()

    def test_prune_lists_each_removed_report_directory_with_its_size_and_a_total(self):
        config = make_config(self)
        raw = self._orphan(config)
        text = self._prune(config)
        self.assertIn(f"Deleted {raw.name} (2.0 KB)", text)
        self.assertIn("Total: 1 raw report(s) without a database, 2.0 KB (keep_runs: 1)", text)
        self.assertFalse(raw.exists())
        self.assertNotIn("Nothing to prune", text)

    def test_prune_dry_run_names_the_directory_and_removes_nothing(self):
        config = make_config(self)
        raw = self._orphan(config)
        text = self._prune(config, dry_run=True)
        self.assertIn(f"Would delete {raw.name} (2.0 KB)", text)
        self.assertTrue(raw.is_dir())

    def test_prune_reports_what_the_real_pass_removed(self):
        config = make_config(self)
        raw = self._orphan(config)
        with mock.patch.object(CT, "prune_orphan_reports", side_effect=[[raw], []]):
            text = self._prune(config)
        self.assertIn("Nothing to prune", text)

    def test_a_link_in_a_raw_report_counts_as_a_link_not_as_its_target(self):
        config = make_config(self)
        raw = self._orphan(config)
        big = Path(tempfile.mkdtemp()) / "big"
        self.addCleanup(shutil.rmtree, big.parent, True)
        big.write_bytes(b"x" * 500_000)
        link = raw / "big-link"
        link.symlink_to(big)
        self.assertEqual(CT._tree_size(raw), 2048 + os.lstat(link).st_size)

    def test_prune_with_nothing_old_says_so(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        self.assertIn("Nothing to prune", self._prune(config))

    def _run_text(self, config, **over):
        helper = TestCmdRunPruning()
        db = make_db(self, config)
        result = helper._result(config, db, **over)
        out = io.StringIO()
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "execute", return_value=result),
            redirect_stdout(out),
            self.assertRaises(SystemExit),
        ):
            CT.cmd_run(helper._args())
        return out.getvalue()

    def test_run_prints_the_count_of_removed_raw_reports(self):
        config = make_config(self)
        text = self._run_text(config, pruned_reports=[config.results_dir / "a", config.results_dir / "b"])
        self.assertIn("Removed 2 raw report(s) of runs without a database", text)

    def test_run_prints_nothing_when_no_raw_report_was_removed(self):
        text = self._run_text(make_config(self))
        self.assertNotIn("raw report(s)", text)

    def test_prune_counts_an_orphan_spared_as_possibly_in_progress(self):
        config = make_config(self)
        raw = self._orphan(config)
        fresh = time.time()
        os.utime(raw, (fresh, fresh))
        text = self._prune(config)
        self.assertTrue(raw.is_dir())
        self.assertIn("Nothing to prune (keep_runs: 1; 1 run(s) spared as possibly in progress).", text)


if __name__ == "__main__":
    unittest.main()
