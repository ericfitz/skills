import argparse
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import cats_tool as CT
import runfiles
from cats_fixtures import _tmp_dir, cats_json, make_config
from repobuilder import git_commit_all, git_init
from catslib import config as cfg
from catslib import parse as P
from catslib import runner as run
from catslib.classify import ClassifyError
from catslib.rules import RuleError


def make_db(case: unittest.TestCase, config) -> Path:
    """Parse one Test*.json into a real database under config.results_dir."""
    report = _tmp_dir(case)
    (report / "Test1.json").write_text(json.dumps(cats_json()))
    db = config.results_dir / "cats-results-R1.db"
    config.results_dir.mkdir(parents=True, exist_ok=True)
    P.parse_report(report, db, {"run_id": "R1"})
    return db


class TestResolveDb(unittest.TestCase):
    def test_missing_latest_exits_2(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(SystemExit) as ctx:
            CT.resolve_db(config, None)
        self.assertEqual(ctx.exception.code, 2)

    def test_latest_resolves_through_symlink(self):
        config = make_config(self)
        db = make_db(self, config)
        (config.results_dir / "latest.db").symlink_to(db.name)
        resolved = CT.resolve_db(config, "latest")
        self.assertEqual(resolved, db.resolve())

    def test_explicit_missing_path_exits_2(self):
        config = make_config(self)
        with self.assertRaises(SystemExit) as ctx:
            CT.resolve_db(config, str(config.results_dir / "nope.db"))
        self.assertEqual(ctx.exception.code, 2)

    def test_explicit_existing_path_returned(self):
        config = make_config(self)
        db = make_db(self, config)
        self.assertEqual(CT.resolve_db(config, str(db)), db)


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
    """Critical fix: resolve_db only checks that *some* file exists — a stale,
    truncated, or plain-wrong --db must not reach a raw sqlite3 traceback the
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
    def test_original_db_untouched(self):
        config = make_config(self)
        db = make_db(self, config)
        before = db.read_bytes()

        args = argparse.Namespace(db=str(db), dry_run=True, rules=None)
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(io.StringIO()):
            CT.cmd_classify(args)

        self.assertEqual(db.read_bytes(), before, "dry-run classify must not mutate the real database")

    def test_dry_run_still_reports_flagged_count(self):
        config = make_config(self)
        root = config.repo_root
        (root / "fp.yaml").write_text("version: 1\nrules:\n  - id: R1\n    why: test\n    when: {response_code: 400}\n")
        db = make_db(self, config)

        args = argparse.Namespace(db=str(db), dry_run=True, rules=None)
        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_classify(args)
        self.assertIn("flagged: 1 / 1", out.getvalue())

    def test_non_dry_run_mutates_db(self):
        config = make_config(self)
        root = config.repo_root
        (root / "fp.yaml").write_text("version: 1\nrules:\n  - id: R1\n    why: test\n    when: {response_code: 400}\n")
        db = make_db(self, config)
        before = db.read_bytes()

        args = argparse.Namespace(db=str(db), dry_run=False, rules=None)
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(io.StringIO()):
            CT.cmd_classify(args)

        self.assertNotEqual(db.read_bytes(), before)

    def test_dry_run_with_rules_override_touches_neither_db_nor_configured_rules(self):
        """--rules lets a caller classify against a draft rules file — e.g. one rule
        not yet added anywhere — without writing to config.false_positives (fp.yaml)
        or the real database, even in a real (non-dry-run) sense for the rules file:
        classify never writes rules files at all, only --db does the dry-run copy."""
        config = make_config(self)
        root = config.repo_root
        db = make_db(self, config)
        before_db = db.read_bytes()
        before_configured_rules = (root / "fp.yaml").read_text()

        draft = root / "draft-rules.yaml"
        draft.write_text("version: 1\nrules:\n  - id: DRAFT\n    why: test\n    when: {response_code: 400}\n")

        args = argparse.Namespace(db=str(db), dry_run=True, rules=str(draft))
        out = io.StringIO()
        with mock.patch.object(CT, "load", return_value=config), redirect_stdout(out):
            CT.cmd_classify(args)

        self.assertIn("flagged: 1 / 1", out.getvalue())
        self.assertIn("DRAFT", out.getvalue())
        self.assertEqual(db.read_bytes(), before_db, "dry-run must not mutate the real database")
        self.assertEqual(
            (root / "fp.yaml").read_text(),
            before_configured_rules,
            "--rules must not modify the configured rules file",
        )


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
        db = make_db(self, config)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "load_rules", side_effect=RuleError("boom rules")),
        ):
            code, err = self._run_main(["classify", "--db", str(db)])
        self.assertEqual(code, 2)
        self.assertIn("boom rules", err)

    def test_rule_error_from_rules_override_names_the_override_file(self):
        """A malformed --rules file must exit 2 through load_rules' real (unmocked)
        validation, naming the override path — not the configured false_positives
        path — since that's the file the caller actually pointed at."""
        config = make_config(self)
        db = make_db(self, config)
        bad_rules = config.repo_root / "bad-draft.yaml"
        bad_rules.write_text("version: 1\nrules:\n  - id: BAD\n    why: test\n")  # no when/any_of
        with mock.patch.object(CT, "load", return_value=config):
            code, err = self._run_main(["classify", "--db", str(db), "--rules", str(bad_rules)])
        self.assertEqual(code, 2)
        self.assertIn(str(bad_rules), err)

    def test_classify_error(self):
        config = make_config(self)
        db = make_db(self, config)
        with (
            mock.patch.object(CT, "load", return_value=config),
            mock.patch.object(CT, "classify_db", side_effect=ClassifyError("boom classify")),
        ):
            code, err = self._run_main(["classify", "--db", str(db)])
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
    mistyped --db actually hits; the --sql branch was already guarded."""

    def test_query_on_non_sqlite_db_exits_2_cleanly(self):
        config = make_config(self)
        config.results_dir.mkdir(parents=True, exist_ok=True)
        garbage = config.results_dir / "garbage.db"
        garbage.write_text("nope")

        args = argparse.Namespace(db=str(garbage), sql=None, json=False)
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
        config.results_dir.mkdir(parents=True, exist_ok=True)
        bogus = config.results_dir / "bogus.db"
        conn = sqlite3.connect(bogus)
        conn.execute("CREATE TABLE foo (x int)")
        conn.commit()
        conn.close()

        args = argparse.Namespace(db=str(bogus), sql=None, json=False)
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

        args = argparse.Namespace(db=str(db), sql="DROP TABLE tests", json=False)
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
        args = argparse.Namespace(db=None, sql=None, json=True)
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            CT.cmd_query(args)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--json requires --sql", err.getvalue())

    def test_json_with_sql_still_works(self):
        config = make_config(self)
        db = make_db(self, config)
        args = argparse.Namespace(db=str(db), sql="SELECT COUNT(*) AS n FROM tests", json=True)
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
            (config.results_dir / f"cats-results-{run_id}.db").write_text("x")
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


if __name__ == "__main__":
    unittest.main()
