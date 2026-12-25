import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "environment" / "scripts"))

import env_check as ec

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repobuilder

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# fixture helpers
# ---------------------------------------------------------------------------


def _write_requirements(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _write_raw(path: Path, text: str) -> Path:
    """Write literal (possibly malformed) text, for broken-declaration fixtures."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _plugin_marker(plugin_dir: Path) -> None:
    """Drop a .claude-plugin/plugin.json so the dir is recognized as a plugin
    for undeclared-plugin discovery, mirroring the real marketplace layout."""
    marker = plugin_dir / ".claude-plugin" / "plugin.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"name": plugin_dir.name, "description": "x"}))


def _fake_probe_script(bindir: Path, filename: str, body: str) -> Path:
    """Create a tiny executable shell script on a directory, for use as a
    declared probe argv[0] (mirrors tests/test_cats_runner.py _with_fake_cats)."""
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / filename
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return script


# ---------------------------------------------------------------------------
# version comparison
# ---------------------------------------------------------------------------


class TestCompareVersions(unittest.TestCase):
    def test_higher_patch_satisfies_minimum(self):
        self.assertTrue(ec.compare_versions("2.41.1", "2.40"))

    def test_equal_versions_satisfy_minimum(self):
        self.assertTrue(ec.compare_versions("2.40", "2.40"))

    def test_lower_version_fails_minimum(self):
        self.assertFalse(ec.compare_versions("2.39", "2.40"))

    def test_short_version_is_padded_before_comparison(self):
        self.assertTrue(ec.compare_versions("2.40", "2.40.0"))

    def test_unparseable_found_version_is_unknown_not_failure(self):
        self.assertIsNone(ec.compare_versions("not-a-version", "2.40"))

    def test_unparseable_minimum_is_unknown_not_failure(self):
        self.assertIsNone(ec.compare_versions("2.40", "also-not-a-version"))


# ---------------------------------------------------------------------------
# discovery: flat source layout
# ---------------------------------------------------------------------------


class TestDiscoveryFlatLayout(unittest.TestCase):
    def test_flat_layout_discovers_all_declared_plugins(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(
                root / "alpha" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "alpha"}
            )
            _write_requirements(
                root / "beta" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "beta"}
            )

            found = ec.discover(root / "env")

            self.assertEqual(set(found), {"env", "alpha", "beta"})
            for name, (version, path) in found.items():
                with self.subTest(plugin=name):
                    self.assertIsNone(version)
                    self.assertTrue(path.is_file())

    def test_flat_layout_degraded_reports_self_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self_path = _write_requirements(
                root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"}
            )

            found = ec.discover(root / "env")

            self.assertEqual(found, {"env": (None, self_path)})


# ---------------------------------------------------------------------------
# discovery: installed cache layout
# ---------------------------------------------------------------------------


class TestDiscoveryCacheLayout(unittest.TestCase):
    def test_cache_layout_picks_highest_version_and_names_it(self):
        with tempfile.TemporaryDirectory() as d:
            mkt = Path(d) / "cache" / "estack"
            self_path = _write_requirements(
                mkt / "env" / "1.0.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"}
            )
            _write_requirements(
                mkt / "ui" / "1.0.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "ui"}
            )
            newest = _write_requirements(
                mkt / "ui" / "1.1.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "ui"}
            )

            found = ec.discover(mkt / "env" / "1.0.0")

            self.assertEqual(found["env"], ("1.0.0", self_path))
            self.assertEqual(found["ui"], ("1.1.0", newest))

    def test_cache_layout_equal_length_version_ordering(self):
        with tempfile.TemporaryDirectory() as d:
            mkt = Path(d) / "cache" / "estack"
            _write_requirements(
                mkt / "env" / "1.0.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"}
            )
            _write_requirements(
                mkt / "wiki" / "1.9.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "wiki"}
            )
            best = _write_requirements(
                mkt / "wiki" / "1.10.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "wiki"}
            )

            found = ec.discover(mkt / "env" / "1.0.0")

            # string-sort would put "1.10.0" before "1.9.0"; numeric compare must not.
            self.assertEqual(found["wiki"], ("1.10.0", best))

    def test_cache_layout_degraded_reports_self_only_when_no_siblings(self):
        with tempfile.TemporaryDirectory() as d:
            mkt = Path(d) / "cache" / "estack"
            self_path = _write_requirements(
                mkt / "env" / "1.0.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"}
            )

            found = ec.discover(mkt / "env" / "1.0.0")

            self.assertEqual(found, {"env": ("1.0.0", self_path)})


class TestDiscoveryErrors(unittest.TestCase):
    def test_missing_self_declaration_raises_discovery_error(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ec.DiscoveryError):
            ec.discover(Path(d) / "env")


# ---------------------------------------------------------------------------
# broken declarations: a sibling requirements.json that exists but fails to
# parse must never crash the checker (IMPORTANT 1) and must never be
# misclassified as neutrally "undeclared" (MINOR 3).
# ---------------------------------------------------------------------------


class TestBrokenDeclarations(unittest.TestCase):
    def test_flat_layout_broken_declaration_is_not_treated_as_undeclared(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(
                root / "alpha" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "alpha"}
            )
            _write_raw(root / "broken" / "requirements.json", "{not valid json")
            _plugin_marker(root / "env")
            _plugin_marker(root / "alpha")
            _plugin_marker(root / "broken")

            found = ec.discover(root / "env")
            undeclared = ec.discover_undeclared(root / "env")
            broken = ec._discover_broken(root / "env")

            self.assertNotIn("broken", found)
            self.assertNotIn("broken", undeclared)  # MINOR 3: not neutral-undeclared
            self.assertEqual([f["plugin"] for f in broken], ["broken"])
            self.assertEqual(broken[0]["section"], "declaration")

    def test_cache_layout_broken_sibling_does_not_crash_build_report(self):
        # IMPORTANT 1: a malformed sibling declaration in the installed cache
        # must not traceback build_report -- it must be named as broken, and
        # a valid sibling elsewhere must still be evaluated normally.
        with tempfile.TemporaryDirectory() as d:
            mkt = Path(d) / "cache" / "estack"
            _write_requirements(
                mkt / "env" / "1.0.0" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"}
            )
            bindir = mkt / "bin"
            _fake_probe_script(bindir, "sem", "exit 0")
            _write_requirements(
                mkt / "dev" / "1.0.0" / "requirements.json",
                {
                    "requirements_version": "1.0.0",
                    "plugin": "dev",
                    "tools": [{"name": "sem", "required": True, "why": "x", "probe": [str(bindir / "sem")]}],
                },
            )
            _write_raw(mkt / "ghost" / "1.0.0" / "requirements.json", "{not valid json")

            report = ec.build_report(root=mkt / "env" / "1.0.0")  # must not raise

            self.assertEqual(report["exit_code"], 0)
            broken_findings = [f for f in report["degraded"] if f["section"] == "declaration"]
            self.assertEqual([f["plugin"] for f in broken_findings], ["ghost"])
            self.assertIn("dev", report["plugins"])  # valid sibling still evaluated
            self.assertNotIn("ghost", report["plugins"])

    def test_keying_uses_directory_name_not_declared_plugin_field(self):
        # MINOR 2: a declaration whose own `plugin` field disagrees with its
        # directory name must key by directory name in both layouts, so it
        # can't appear as both declared (one name) and undeclared (the other).
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(
                root / "actual-dir-name" / "requirements.json",
                {"requirements_version": "1.0.0", "plugin": "different-name"},
            )
            _plugin_marker(root / "env")
            _plugin_marker(root / "actual-dir-name")

            found = ec.discover(root / "env")
            undeclared = ec.discover_undeclared(root / "env")

            self.assertIn("actual-dir-name", found)
            self.assertNotIn("different-name", found)
            self.assertEqual(undeclared, [])  # not misfiled as undeclared either


# ---------------------------------------------------------------------------
# undeclared plugins
# ---------------------------------------------------------------------------


class TestUndeclared(unittest.TestCase):
    def test_undeclared_plugin_listed_neutrally(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(
                root / "alpha" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "alpha"}
            )
            _plugin_marker(root / "env")
            _plugin_marker(root / "alpha")
            _plugin_marker(root / "undeclared_plugin")  # no requirements.json

            undeclared = ec.discover_undeclared(root / "env")

            self.assertEqual(undeclared, ["undeclared_plugin"])

    def test_no_undeclared_when_all_plugins_have_declarations(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _plugin_marker(root / "env")

            self.assertEqual(ec.discover_undeclared(root / "env"), [])

    def test_degraded_discovery_reports_no_undeclared(self):
        # No siblings at all -- discover() itself degrades to self-only, and
        # undeclared-plugin discovery must not claim visibility it doesn't have.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _plugin_marker(root / "env")

            self.assertEqual(ec.discover_undeclared(root / "env"), [])


# ---------------------------------------------------------------------------
# run_probe: shell=False, argv safety
# ---------------------------------------------------------------------------


class TestRunProbe(unittest.TestCase):
    def test_shell_false_is_always_passed(self):
        with mock.patch.object(ec.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr="")
            ec.run_probe(["true"])
            _args, kwargs = run.call_args
            self.assertIs(kwargs["shell"], False)
            self.assertEqual(kwargs["timeout"], 30)
            self.assertTrue(kwargs["capture_output"])

    def test_argv_is_never_shell_interpolated(self):
        # A fake probe that echoes its literal argv[1]. If run_probe ever went
        # through a shell, "$(id)" would be expanded by the shell before the
        # script saw it; with shell=False it must arrive untouched.
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "echoargv", 'printf "ARGV:%s" "$1"')
            code, output = ec.run_probe([str(script), "$(id)"])
            self.assertEqual(code, 0)
            self.assertEqual(output, "ARGV:$(id)")

    def test_missing_executable_returns_127(self):
        with tempfile.TemporaryDirectory() as d:
            code, _output = ec.run_probe([str(Path(d) / "does-not-exist")])
            self.assertEqual(code, 127)

    def test_timeout_returns_124(self):
        with mock.patch.object(ec.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd="x", timeout=30)):
            code, _output = ec.run_probe(["whatever"])
            self.assertEqual(code, 124)


# ---------------------------------------------------------------------------
# tool evaluation: hard vs optional, version comparison
# ---------------------------------------------------------------------------


class TestEvaluateTool(unittest.TestCase):
    def test_required_tool_missing_is_hard_missing(self):
        with tempfile.TemporaryDirectory() as d:
            tool = {"name": "ghost", "required": True, "why": "x", "probe": [str(Path(d) / "nope")]}
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "missing")
            self.assertEqual(finding["plugin"], "dev")
            self.assertEqual(finding["name"], "ghost")

    def test_optional_tool_missing_is_degraded(self):
        with tempfile.TemporaryDirectory() as d:
            tool = {"name": "ghost", "required": False, "why": "x", "probe": [str(Path(d) / "nope")]}
            status, _finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "degraded")

    def test_tool_present_and_no_version_check_is_ok(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", "exit 0")
            tool = {"name": "tool", "required": True, "why": "x", "probe": [str(script)]}
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)

    def test_version_above_minimum_is_ok(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", 'echo "tool version 2.41.1"')
            tool = {
                "name": "tool",
                "required": True,
                "why": "x",
                "probe": [str(script)],
                "version_pattern": r"tool version (\d+\.\d+\.\d+)",
                "min_version": "2.40",
            }
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)

    def test_version_below_minimum_required_is_hard_missing(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", 'echo "tool version 2.10.0"')
            tool = {
                "name": "tool",
                "required": True,
                "why": "x",
                "probe": [str(script)],
                "version_pattern": r"tool version (\d+\.\d+\.\d+)",
                "min_version": "2.40",
            }
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "missing")
            self.assertIn("2.10.0", finding["detail"])

    def test_version_below_minimum_optional_is_degraded(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", 'echo "tool version 2.10.0"')
            tool = {
                "name": "tool",
                "required": False,
                "why": "x",
                "probe": [str(script)],
                "version_pattern": r"tool version (\d+\.\d+\.\d+)",
                "min_version": "2.40",
            }
            status, _finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "degraded")

    def test_version_output_unparseable_is_ok_not_failure(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", 'echo "tool version dev-build"')
            tool = {
                "name": "tool",
                "required": True,
                "why": "x",
                "probe": [str(script)],
                "version_pattern": r"tool version (\S+)",
                "min_version": "2.40",
            }
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)

    def test_version_pattern_no_match_in_output_is_ok_not_failure(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "tool", 'echo "no version info here"')
            tool = {
                "name": "tool",
                "required": True,
                "why": "x",
                "probe": [str(script)],
                "version_pattern": r"tool version (\d+\.\d+)",
                "min_version": "2.40",
            }
            status, finding = ec.evaluate_tool("dev", tool)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)


# ---------------------------------------------------------------------------
# config evaluation
# ---------------------------------------------------------------------------


class TestEvaluateConfig(unittest.TestCase):
    def test_present_config_is_ok(self):
        with tempfile.TemporaryDirectory() as d:
            repo_root = Path(d)
            (repo_root / ".local").mkdir()
            (repo_root / ".local" / "thing.json").write_text("{}")
            entry = {"path": ".local/thing.json", "scope": "repo", "required": False, "why": "x", "remedy": "y"}
            status, finding = ec.evaluate_config("github", entry, repo_root=repo_root, home=repo_root)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)

    def test_missing_required_config_is_hard_missing(self):
        with tempfile.TemporaryDirectory() as d:
            repo_root = Path(d)
            entry = {"path": ".local/thing.json", "scope": "repo", "required": True, "why": "x", "remedy": "y"}
            status, finding = ec.evaluate_config("github", entry, repo_root=repo_root, home=repo_root)
            self.assertEqual(status, "missing")
            self.assertEqual(finding["remedy"], "y")

    def test_missing_optional_config_is_degraded(self):
        with tempfile.TemporaryDirectory() as d:
            repo_root = Path(d)
            entry = {"path": ".local/thing.json", "scope": "repo", "required": False, "why": "x", "remedy": "y"}
            status, _finding = ec.evaluate_config("github", entry, repo_root=repo_root, home=repo_root)
            self.assertEqual(status, "degraded")

    def test_home_scope_resolves_against_home_not_repo_root(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            repo_root = Path(d) / "repo"
            home.mkdir()
            repo_root.mkdir()
            (home / "present.json").write_text("{}")
            entry = {"path": "present.json", "scope": "home", "required": True, "why": "x", "remedy": "y"}
            status, _finding = ec.evaluate_config("env", entry, repo_root=repo_root, home=home)
            self.assertEqual(status, "ok")


class TestEvaluateConfigWithoutRepo(unittest.TestCase):
    def test_no_repository_required_is_missing(self):
        entry = {"path": ".local/thing.json", "scope": "repo", "required": True, "why": "x", "remedy": "y"}
        status, finding = ec.evaluate_config("github", entry, repo_root=None, home=Path("/nonexistent-home"))
        self.assertEqual(status, "missing")
        self.assertEqual(finding["detail"], "not inside a git repository")

    def test_no_repository_optional_is_degraded(self):
        entry = {"path": ".local/thing.json", "scope": "repo", "required": False, "why": "x", "remedy": "y"}
        status, finding = ec.evaluate_config("github", entry, repo_root=None, home=Path("/nonexistent-home"))
        self.assertEqual(status, "degraded")
        self.assertEqual(finding["detail"], "not inside a git repository")

    def test_home_scope_is_unaffected_by_a_missing_repository(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "present.json").write_text("{}")
            entry = {"path": "present.json", "scope": "home", "required": True, "why": "x", "remedy": "y"}
            status, _finding = ec.evaluate_config("env", entry, repo_root=None, home=Path(d))
            self.assertEqual(status, "ok")


class TestRepoScopeRoot(unittest.TestCase):
    """The repo-scope root is git's top level, asked of git from the inherited working directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.root = self.base / "disc"
        _write_requirements(
            self.root / "thing" / "requirements.json",
            {
                "requirements_version": "1.0.0",
                "plugin": "thing",
                "config": [{"path": ".local/thing.json", "scope": "repo", "required": True, "why": "x", "remedy": "y"}],
            },
        )
        _plugin_marker(self.root / "thing")

    def _repo(self, name: str = "repo", *, with_config: bool = True) -> Path:
        top = repobuilder.git_init(self.base / name)
        if with_config:
            repobuilder.build_repo(top, {".local/thing.json": "{}"})
        (top / "sub" / "dir").mkdir(parents=True)
        return top

    def _check(self, cwd: Path, *, path: str | None = None, ceiling: Path | None = None) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        if path is not None:
            env["PATH"] = path
        if ceiling is not None:
            env["GIT_CEILING_DIRECTORIES"] = str(ceiling)
        script = REPO / "environment" / "scripts" / "env_check.py"
        result = subprocess.run(
            [sys.executable, str(script), "check", "--json", "--root", str(self.root / "thing")],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return json.loads(result.stdout)

    def test_found_from_a_subdirectory(self):
        top = self._repo()
        report = self._check(top / "sub" / "dir")
        self.assertEqual(report["missing"], [])

    def test_not_found_names_the_top_level_path(self):
        top = self._repo(with_config=False)
        report = self._check(top / "sub" / "dir")
        self.assertEqual(len(report["missing"]), 1)
        detail = report["missing"][0]["detail"]
        self.assertTrue(detail.endswith(str(top / ".local" / "thing.json")), detail)

    def _linked_worktree(self, top: Path) -> Path:
        (top / "tracked.txt").write_text("x")
        env = {
            **repobuilder.QUIET_GIT,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "PATH": os.environ.get("PATH", ""),
        }
        subprocess.run(["git", "-C", str(top), "add", "tracked.txt"], check=True)
        subprocess.run(["git", "-C", str(top), "commit", "-q", "-m", "init"], check=True, env=env)
        wt = self.base / "linked"
        subprocess.run(["git", "-C", str(top), "worktree", "add", "-q", "-b", "wt", str(wt)], check=True, env=env)
        return wt

    def test_a_linked_worktree_without_local_uses_the_main_checkouts(self):
        wt = self._linked_worktree(self._repo())
        # .local/thing.json exists only in the main checkout (it is untracked)
        self.assertFalse((wt / ".local").exists())
        self.assertEqual(self._check(wt)["missing"], [])

    def test_a_linked_worktree_with_its_own_local_does_not_fall_back(self):
        wt = self._linked_worktree(self._repo())
        (wt / ".local").mkdir()
        report = self._check(wt)
        self.assertEqual(len(report["missing"]), 1)
        self.assertTrue(report["missing"][0]["detail"].endswith(str(wt / ".local" / "thing.json")))

    def test_a_file_a_github_origin_makes_unnecessary_is_reported_only_without_one(self):
        declaration = self.root / "thing" / "requirements.json"
        data = json.loads(declaration.read_text())
        data["config"][0]["unless_origin_host"] = "github.com"
        declaration.write_text(json.dumps(data))
        top = self._repo(with_config=False)
        self.assertEqual(len(self._check(top)["missing"]), 1)
        subprocess.run(["git", "-C", str(top), "remote", "add", "origin", "x"], check=True)
        for url, reported in [
            ("git@github.com:octo/widgets.git", 0),
            ("https://github.com/octo/widgets", 0),
            ("ssh://git@github.com/octo/widgets.git", 0),
            ("git@gitlab.com:octo/widgets.git", 1),
            ("https://gitlab.com/github.com/widgets", 1),
            ("https://notgithub.com/octo/widgets", 1),
        ]:
            with self.subTest(url=url):
                subprocess.run(["git", "-C", str(top), "remote", "set-url", "origin", url], check=True)
                self.assertEqual(len(self._check(top)["missing"]), reported)

    def test_a_repo_path_outside_local_never_falls_back(self):
        top = self._repo()
        (top / "config").mkdir()
        (top / "config" / "thing.json").write_text("{}")
        wt = self._linked_worktree(top)
        _write_requirements(
            self.root / "thing" / "requirements.json",
            {
                "requirements_version": "1.0.0",
                "plugin": "thing",
                "config": [{"path": "config/thing.json", "scope": "repo", "required": True, "why": "x", "remedy": "y"}],
            },
        )
        report = self._check(wt)
        self.assertEqual(len(report["missing"]), 1)
        self.assertTrue(report["missing"][0]["detail"].endswith(str(wt / "config" / "thing.json")))

    def test_outside_a_repository_is_not_found(self):
        outside = self.base / "plain"
        outside.mkdir()
        report = self._check(outside, ceiling=self.base)
        self.assertEqual(len(report["missing"]), 1)
        self.assertEqual(report["missing"][0]["detail"], "not inside a git repository")

    def test_git_absent_is_treated_as_no_repository(self):
        top = self._repo()
        empty_bin = self.base / "empty-bin"
        empty_bin.mkdir()
        report = self._check(top, path=str(empty_bin))
        self.assertEqual(len(report["missing"]), 1)
        self.assertEqual(report["missing"][0]["detail"], "not inside a git repository")


# ---------------------------------------------------------------------------
# auth evaluation: always degraded (no `required` field in the schema), and
# output truncated to one line so token-like content never leaks.
# ---------------------------------------------------------------------------


class TestEvaluateAuth(unittest.TestCase):
    def test_auth_success_is_ok(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "auth", "exit 0")
            entry = {"name": "github", "probe": [str(script)], "why": "x", "remedy": "y"}
            status, finding = ec.evaluate_auth("github", entry)
            self.assertEqual(status, "ok")
            self.assertIsNone(finding)

    def test_auth_failure_is_degraded_never_hard(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(Path(d), "auth", "exit 1")
            entry = {"name": "github", "probe": [str(script)], "why": "x", "remedy": "y"}
            status, finding = ec.evaluate_auth("github", entry)
            self.assertEqual(status, "degraded")
            self.assertIsNotNone(finding)

    def test_auth_output_is_status_plus_one_line_no_token_leak(self):
        with tempfile.TemporaryDirectory() as d:
            script = _fake_probe_script(
                Path(d),
                "auth",
                'echo "Logged in to github.com as testuser"\n'
                'echo "Token: ghp_totallyFakeSecretForTestingOnly123"\n'
                "exit 1",
            )
            entry = {"name": "github", "probe": [str(script)], "why": "x", "remedy": "y"}
            _status, finding = ec.evaluate_auth("github", entry)
            self.assertIn("Logged in to github.com as testuser", finding["detail"])
            self.assertNotIn("ghp_totallyFakeSecretForTestingOnly123", finding["detail"])
            self.assertNotIn("\n", finding["detail"])


# ---------------------------------------------------------------------------
# _install_hint: platform-aware remedy resolution
# ---------------------------------------------------------------------------


class TestInstallHint(unittest.TestCase):
    def test_picks_the_detected_platform_key(self):
        install = {"macos": "brew install x", "linux": "apt install x", "docs": "https://x"}
        with mock.patch.object(ec.platform, "system", return_value="Darwin"):
            self.assertEqual(ec._install_hint(install), "brew install x")
        with mock.patch.object(ec.platform, "system", return_value="Linux"):
            self.assertEqual(ec._install_hint(install), "apt install x")

    def test_falls_through_to_docs_when_host_key_absent(self):
        install = {"macos": "brew install x", "docs": "https://x"}
        with mock.patch.object(ec.platform, "system", return_value="Linux"):
            self.assertEqual(ec._install_hint(install), "https://x")

    def test_falls_through_to_docs_on_unrecognized_platform(self):
        install = {"macos": "brew install x", "docs": "https://x"}
        with mock.patch.object(ec.platform, "system", return_value="FreeBSD"):
            self.assertEqual(ec._install_hint(install), "https://x")

    def test_no_install_object_is_empty_string(self):
        self.assertEqual(ec._install_hint(None), "")

    def test_no_matching_key_and_no_docs_is_empty_string(self):
        install = {"linux": "apt install x"}
        with mock.patch.object(ec.platform, "system", return_value="Darwin"):
            self.assertEqual(ec._install_hint(install), "")


# ---------------------------------------------------------------------------
# report assembly: categories + exit codes
# ---------------------------------------------------------------------------


def _github_style_declaration(bindir: Path, *, gh_exit=0, auth_exit=0, required_gh=True) -> dict:
    _fake_probe_script(
        bindir,
        "gh",
        f'if [ "$1" = "--version" ]; then '
        f'echo "gh version 2.41.1 (fake)"; exit {gh_exit}; fi\n'
        f'if [ "$1" = "auth" ]; then exit {auth_exit}; fi',
    )
    return {
        "requirements_version": "1.0.0",
        "plugin": "github",
        "tools": [
            {
                "name": "gh",
                "required": required_gh,
                "why": "x",
                "probe": [str(bindir / "gh"), "--version"],
                "version_pattern": r"gh version (\d+\.\d+\.\d+)",
                "min_version": "2.40",
            }
        ],
        "auth": [
            {
                "name": "github",
                "probe": [str(bindir / "gh"), "auth"],
                "why": "x",
                "remedy": "gh auth login",
            }
        ],
    }


class TestBuildReport(unittest.TestCase):
    def test_hard_tool_failure_drives_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=1)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)

            report = ec.build_report(root=root / "env")

            self.assertEqual(report["exit_code"], 1)
            self.assertTrue(any(f["name"] == "gh" for f in report["missing"]))

    def test_only_optional_failures_keep_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=0, auth_exit=1)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)

            report = ec.build_report(root=root / "env")

            self.assertEqual(report["exit_code"], 0)
            self.assertTrue(any(f["name"] == "github" for f in report["degraded"]))

    def test_all_hard_met_is_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=0, auth_exit=0)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)

            report = ec.build_report(root=root / "env")

            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["missing"], [])

    def test_undeclared_listed_neutrally_not_mixed_with_failures(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=0, auth_exit=0)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)
            _plugin_marker(root / "env")
            _plugin_marker(root / "github")
            _plugin_marker(root / "ui")  # no requirements.json

            report = ec.build_report(root=root / "env")

            self.assertEqual(report["undeclared"], ["ui"])
            self.assertNotIn("ui", [f["plugin"] for f in report["missing"]])
            self.assertNotIn("ui", [f["plugin"] for f in report["degraded"]])

    def test_ok_is_summarized_as_a_count_not_enumerated(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=0, auth_exit=0)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)

            report = ec.build_report(root=root / "env")

            self.assertIsInstance(report["ok_count"], int)
            self.assertGreaterEqual(report["ok_count"], 2)  # gh tool + auth
            self.assertNotIn("ok", report)  # no enumerated list under that key

    def test_plugin_filter_restricts_evaluation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            gh_decl = _github_style_declaration(bindir, gh_exit=1)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", gh_decl)

            report = ec.build_report(root=root / "env", plugin_filter="env")

            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["missing"], [])

    def test_unknown_plugin_filter_is_usage_error(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})

            report = ec.build_report(root=root / "env", plugin_filter="nonexistent")

            self.assertEqual(report["exit_code"], 2)


# ---------------------------------------------------------------------------
# _print_human: undeclared plugins render as a warning, not a neutral list
# (issue #21 item 3 -- once every marketplace plugin is declared, undeclared
# should be rare, so it earns warning-toned wording in the human renderer;
# the JSON `undeclared` list itself stays a neutral list, unchanged).
# ---------------------------------------------------------------------------


def _bare_report(**overrides) -> dict:
    report = {
        "plugins": {},
        "degraded_discovery": False,
        "missing": [],
        "degraded": [],
        "undeclared": [],
        "ok_count": 0,
        "exit_code": 0,
    }
    report.update(overrides)
    return report


class TestPrintHumanUndeclaredWarning(unittest.TestCase):
    def test_undeclared_line_is_warning_toned_plural(self):
        out = io.StringIO()
        with redirect_stdout(out):
            ec._print_human(_bare_report(undeclared=["alpha", "beta"]))
        text = out.getvalue()
        self.assertIn("WARNING", text)
        self.assertIn("2 plugins have no requirements.json", text)
        self.assertIn("unchecked", text)
        self.assertIn("alpha, beta", text)

    def test_undeclared_line_is_warning_toned_singular(self):
        out = io.StringIO()
        with redirect_stdout(out):
            ec._print_human(_bare_report(undeclared=["alpha"]))
        self.assertIn("1 plugin has no requirements.json", out.getvalue())

    def test_no_undeclared_line_when_empty(self):
        out = io.StringIO()
        with redirect_stdout(out):
            ec._print_human(_bare_report())
        self.assertNotIn("WARNING", out.getvalue())


# ---------------------------------------------------------------------------
# probe subcommand
# ---------------------------------------------------------------------------


class TestProbeSubcommand(unittest.TestCase):
    def _root_with_declaration(self, d: Path, decl: dict) -> Path:
        root = Path(d)
        _write_requirements(root / "env" / "requirements.json", decl)
        return root / "env"

    def test_probe_runs_only_the_named_declared_probe(self):
        with tempfile.TemporaryDirectory() as d:
            bindir = Path(d) / "bin"
            script = _fake_probe_script(bindir, "tool", "exit 0")
            decl = {
                "requirements_version": "1.0.0",
                "plugin": "env",
                "tools": [{"name": "tool", "required": True, "why": "x", "probe": [str(script)]}],
            }
            self_dir = self._root_with_declaration(Path(d), decl)

            out = io.StringIO()
            with redirect_stdout(out):
                code = ec.cmd_probe("env", "tool", self_dir)

            self.assertEqual(code, 0)
            self.assertIn("exit 0", out.getvalue())

    def test_probe_reports_nonzero_exit_from_probe(self):
        with tempfile.TemporaryDirectory() as d:
            bindir = Path(d) / "bin"
            script = _fake_probe_script(bindir, "tool", "exit 3")
            decl = {
                "requirements_version": "1.0.0",
                "plugin": "env",
                "tools": [{"name": "tool", "required": True, "why": "x", "probe": [str(script)]}],
            }
            self_dir = self._root_with_declaration(Path(d), decl)
            code = ec.cmd_probe("env", "tool", self_dir)
            self.assertEqual(code, 1)

    def test_probe_unknown_plugin_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            decl = {"requirements_version": "1.0.0", "plugin": "env"}
            self_dir = self._root_with_declaration(Path(d), decl)
            code = ec.cmd_probe("nonexistent-plugin", "tool", self_dir)
            self.assertEqual(code, 2)

    def test_probe_unknown_name_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            decl = {
                "requirements_version": "1.0.0",
                "plugin": "env",
                "tools": [{"name": "tool", "required": True, "why": "x", "probe": ["true"]}],
            }
            self_dir = self._root_with_declaration(Path(d), decl)
            code = ec.cmd_probe("env", "nonexistent-probe", self_dir)
            self.assertEqual(code, 2)

    def test_probe_can_reach_an_auth_entry_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            bindir = Path(d) / "bin"
            script = _fake_probe_script(bindir, "authcheck", 'echo "ok line"; exit 0')
            decl = {
                "requirements_version": "1.0.0",
                "plugin": "env",
                "auth": [{"name": "svc", "probe": [str(script)], "why": "x", "remedy": "y"}],
            }
            self_dir = self._root_with_declaration(Path(d), decl)
            code = ec.cmd_probe("env", "svc", self_dir)
            self.assertEqual(code, 0)


# ---------------------------------------------------------------------------
# CLI entry point (main())
# ---------------------------------------------------------------------------


class TestMain(unittest.TestCase):
    def test_check_exits_1_on_hard_failure_and_2_on_unknown_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bindir = root / "bin"
            decl = _github_style_declaration(bindir, gh_exit=1)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            _write_requirements(root / "github" / "requirements.json", decl)

            out = io.StringIO()
            with redirect_stdout(out):
                code = ec.main(["check", "--root", str(root / "env"), "--json"])
            self.assertEqual(code, 1)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["exit_code"], 1)

            out2 = io.StringIO()
            with redirect_stdout(out2):
                code2 = ec.main(["check", "--root", str(root / "env"), "--plugin", "nonexistent"])
            self.assertEqual(code2, 2)

    def test_bare_invocation_defaults_to_check(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_requirements(root / "env" / "requirements.json", {"requirements_version": "1.0.0", "plugin": "env"})
            out = io.StringIO()
            with redirect_stdout(out):
                code = ec.main(["--root", str(root / "env")])
            self.assertEqual(code, 0)

    def test_missing_self_declaration_is_usage_error_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with redirect_stdout(out):
                code = ec.main(["check", "--root", str(Path(d) / "env")])
            self.assertEqual(code, 2)


class TestGitCallsAreBoundedAndAnchored(unittest.TestCase):
    """Review of #179: one no-work-tree probe per run, and every git call runs with -C beside its siblings."""

    def test_the_no_work_tree_probe_runs_once_for_many_repo_entries(self):
        entries = [
            {"path": f".local/t{i}.json", "scope": "repo", "required": False, "why": "x", "remedy": "y"}
            for i in range(5)
        ]
        calls = []

        def fake(cmd, **kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ec.subprocess, "run", side_effect=fake),
            mock.patch.object(ec, "_git_top_level", return_value=None),
            mock.patch.object(ec, "discover", return_value={"p": ("1", Path(d) / "r.json")}),
            mock.patch.object(ec, "discover_undeclared", return_value=[]),
        ):
            (Path(d) / "r.json").write_text(json.dumps({"config": entries}))
            ec.build_report(Path(d), home=Path(d))
        probes = [c for c in calls if "--is-inside-work-tree" in c]
        self.assertEqual(len(probes), 1, probes)

    def test_the_bare_repository_call_is_anchored_with_dash_c(self):
        calls = []

        with tempfile.TemporaryDirectory() as d:
            base = Path(d).resolve()
            (base / ".local").mkdir()
            (base / "wt").mkdir()
            out = {"--git-dir": str(base / "wt.git"), "--git-common-dir": str(base / "bare")}

            def fake(cmd, **kwargs):
                calls.append(cmd)
                for key, value in out.items():
                    if key in cmd and "--path-format=absolute" in cmd:
                        return subprocess.CompletedProcess(cmd, 0, stdout=value + "\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")

            with mock.patch.object(ec.subprocess, "run", side_effect=fake):
                result = ec._local_dir(base / "wt")
        self.assertEqual(result, base / ".local")
        bare = [c for c in calls if "--is-bare-repository" in c]
        self.assertTrue(bare)
        for cmd in bare:
            self.assertEqual(cmd[:2], ["git", "-C"], cmd)
            self.assertEqual(cmd[2], str(base / "wt"), cmd)


if __name__ == "__main__":
    unittest.main()
