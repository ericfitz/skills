import contextlib
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import bump
import runfiles
from bumplib import categorize as cat
from bumplib.ecosystems import python as py

BASE = Path(__file__).resolve().parents[1]
FIX = BASE / "tests" / "fixtures" / "bump"
UV = {"packageManager": "uv", "present": True, "projects": [{"dir": ".", "members": ["."]}]}
PIP = {"packageManager": "pip", "present": True}
NESTED = "writing/skills/boring"
TWO = {
    "packageManager": "uv",
    "present": True,
    "projects": [{"dir": ".", "members": ["."]}, {"dir": NESTED, "members": [NESTED]}],
}


class TestPython(unittest.TestCase):
    def test_parse_outdated(self):
        recs = {r.name: r for r in py.parse_outdated((FIX / "pip_outdated.json").read_text())}
        self.assertEqual(recs["requests"].current, "2.28.0")
        self.assertEqual(recs["requests"].latest, "2.31.0")

    def test_parse_audit(self):
        advs = py.parse_audit((FIX / "pip_audit.json").read_text())
        self.assertTrue(any("PYSEC" in (a.ids[0] if a.ids else "") for a in advs))

    def test_the_fix_is_on_the_installed_line(self):
        advs = py.parse_audit((FIX / "pip_audit_release_lines.json").read_text())
        # The recording lists PYSEC-2022-304 twice for django; both must pick 4.1.2.
        mine = [x for x in advs if x.package == "django" and x.ids == ["PYSEC-2022-304"]]
        self.assertTrue(mine)
        for a in mine:
            self.assertEqual((a.current, a.fixed), ("4.1.0", "4.1.2"))
        out = cat.categorize([], mine[:1], [], {}, set())
        self.assertEqual(
            [(i["current"], i["wanted"], i["bump"]) for i in out.securityFixes], [("4.1.0", "4.1.2", "patch")]
        )
        self.assertEqual(out.skipped, [])

    def test_every_fix_below_current_is_planned_with_a_note(self):
        """Constructed: no recording has an advisory whose every fix is below the installed version."""
        doc = {
            "dependencies": [
                {
                    "name": "pkg",
                    "version": "6.0.0",
                    "vulns": [{"id": "X-1", "fix_versions": ["4.2.16", "5.0.9"], "aliases": [], "description": "d"}],
                }
            ]
        }
        (a,) = py.parse_audit(json.dumps(doc))
        self.assertEqual(a.fixed, "")
        note = "pip-audit lists no fix at or above 6.0.0; highest listed fix 5.0.9"
        self.assertEqual(a.meta["fixNote"], note)
        out = cat.categorize([], [a], [], {}, set())
        self.assertEqual(len(out.needsPlan), 1)
        self.assertEqual(out.needsPlan[0]["reason"], note)
        self.assertEqual(out.skipped, [])

    def test_no_recorded_advisory_is_fixed_below_its_current_version(self):
        for a in py.parse_audit((FIX / "pip_audit_release_lines.json").read_text()):
            if a.fixed:
                self.assertGreaterEqual(py.release_key(a.fixed), py.release_key(a.current), a.ids)

    def test_a_skipped_dependency_warns_and_is_not_an_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            advs = py.parse_audit((FIX / "pip_audit_skipped.json").read_text())
        self.assertEqual(advs, [])
        self.assertEqual(
            err.getvalue(),
            "warning: pip-audit skipped internal-lib: Dependency not found on PyPI and could not be audited: "
            "internal-lib (1.0.0)\n",
        )

    def test_many_skipped_dependencies_warn_once(self):
        deps = [{"name": f"p{i}", "skip_reason": "path"} for i in range(4)]
        with contextlib.redirect_stderr(io.StringIO()) as err:
            py.parse_audit(json.dumps({"dependencies": deps}))
        self.assertEqual(err.getvalue(), "warning: pip-audit skipped 4 dependencies (first 3: p0, p1, p2)\n")

    def test_audit_missing_binary_pip(self):
        """Regression test: audit verb should return [] when pip-audit binary is missing (pip manager)."""
        with (
            mock.patch("bumplib.ecosystems.python.shutil.which", return_value=None),
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip"}),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(py.handle("audit", []), [])
        self.assertIn("warning: pip-audit not found; python audit skipped", err.getvalue())


class TestPickFix(unittest.TestCase):
    def test_table(self):
        for current, fixes, want in [
            ("4.1.0", ["3.2.16", "4.0.8", "4.1.2"], "4.1.2"),
            ("4.1.0", ["4.2.16", "5.0.9", "5.1.1"], "4.2.16"),
            ("3.1.2", ["3.1.3"], "3.1.3"),
            ("4.1.0", ["4.1.0"], "4.1.0"),
            ("6.0.0", ["4.2.16", "5.0.9"], ""),
            ("4.1.0", ["4.1.2", "3.2.16"], "4.1.2"),
            ("4.1.0", ["abc", "4.1.2"], "4.1.2"),
            ("4.1.0", ["abc", "def"], "abc"),
            ("abc", ["3.2.16", "4.1.2"], "4.1.2"),
            ("4.1.0", [], ""),
            ("2.0.0rc1", ["2.0.0"], "2.0.0"),
        ]:
            with self.subTest(current=current, fixes=fixes):
                self.assertEqual(py.pick_fix(current, fixes), want)

    def test_pick_fix_ignores_entries_that_are_not_strings(self):
        for fixes, want in (([None], ""), ([None, "4.1.2"], "4.1.2"), ([4.2, 7], ""), ([None, "abc"], "abc")):
            with self.subTest(fixes=fixes):
                self.assertEqual(py.pick_fix("4.1.0", fixes), want)

    def test_parse_audit_never_stringifies_a_non_string_fix(self):
        text = json.dumps(
            {"dependencies": [{"name": "d", "version": "1.0", "vulns": [{"id": "X", "fix_versions": [None]}]}]}
        )
        (adv,) = py.parse_audit(text)
        self.assertEqual(adv.fixed, "")

    def test_parse_audit_rejects_a_vulns_that_is_not_a_list_of_objects(self):
        for vulns in ("x", None, ["x"], [None], {"id": "X"}, 3):
            text = json.dumps({"dependencies": [{"name": "d", "version": "1.0", "vulns": vulns}]})
            with self.subTest(vulns=vulns), self.assertRaises(ValueError):
                py.parse_audit(text)

    def test_parse_audit_rejects_fix_versions_that_is_not_a_list(self):
        text = json.dumps(
            {"dependencies": [{"name": "d", "version": "1.0", "vulns": [{"id": "X", "fix_versions": "1.2.3"}]}]}
        )
        with self.assertRaises(ValueError):
            py.parse_audit(text)

    def test_parse_audit_accepts_a_missing_vulns_key(self):
        self.assertEqual(py.parse_audit(json.dumps({"dependencies": [{"name": "d", "version": "1.0"}]})), [])


class TestParseTreeOutdated(unittest.TestCase):
    """`uv tree --outdated --frozen --all-groups` text, recorded from this repo's two
    projects (root, and writing/skills/boring) on 2026-10-18; the synthetic file is
    hand-built for shapes the real trees do not currently contain."""

    def _recs(self, name, location="uv.lock"):
        return {r.name: r for r in py.parse_tree_outdated((FIX / f"uv_tree_outdated_{name}.txt").read_text(), location)}

    def test_depth_one_is_direct_deeper_is_transitive(self):
        recs = self._recs("boring")
        self.assertEqual((recs["spacy"].current, recs["spacy"].latest), ("3.8.14", "3.8.16"))
        self.assertEqual(recs["spacy"].kind, "direct")
        self.assertEqual(recs["lxml"].kind, "transitive")  # depth 2
        self.assertEqual(recs["markupsafe"].kind, "transitive")  # depth 3

    def test_project_itself_and_legend_are_not_records(self):
        recs = self._recs("boring")
        self.assertNotIn("boring-analyzer", recs)
        self.assertEqual(len(recs), 26)
        for r in recs.values():
            self.assertEqual((r.location, r.ecosystem, r.wanted), ("uv.lock", "python", r.latest))

    def test_only_latest_annotated_lines_make_records(self):
        """pytest/ruff carry `(group: dev)` but no `(latest: ...)`: up to date."""
        recs = self._recs("root")
        self.assertNotIn("pytest", recs)
        self.assertNotIn("ruff", recs)
        self.assertEqual(len(recs), 19)

    def test_versions_differ_per_project(self):
        self.assertEqual(self._recs("root")["srsly"].current, "2.5.3")
        self.assertEqual(self._recs("boring")["typing-extensions"].current, "4.15.0")
        self.assertNotIn("typing-extensions", self._recs("root"))

    def test_nested_location_is_passed_through(self):
        recs = self._recs("boring", f"{NESTED}/uv.lock")
        self.assertEqual({r.location for r in recs.values()}, {f"{NESTED}/uv.lock"})

    def test_shallowest_appearance_wins_even_when_it_has_no_latest(self):
        """uv prints `(latest: ...)` on the first appearance only; `shared` first shows
        at depth 2 (annotated), then at depth 1 (not annotated): it is direct."""
        self.assertEqual(self._recs("synthetic")["shared"].kind, "direct")

    def test_combined_annotations(self):
        recs = self._recs("synthetic")
        self.assertEqual((recs["c"].latest, recs["c"].bump, recs["c"].kind), ("2.0.0", "major", "direct"))
        self.assertEqual((recs["d"].latest, recs["d"].bump), ("3.2.0", "minor"))
        self.assertEqual(recs["e"].kind, "transitive")

    def test_extras_suffix_is_stripped_and_repeats_are_ignored(self):
        recs = self._recs("synthetic")
        self.assertIn("httpx", recs)
        self.assertEqual(len(recs), 5)  # `a ... (*)` adds nothing

    def test_empty_and_garbage_output(self):
        self.assertEqual(py.parse_tree_outdated(""), [])
        self.assertEqual(py.parse_tree_outdated("error: no lockfile\n"), [])


def _run_dirs():
    root = runfiles.default_root()
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_dir() and runfiles.is_run_id(p.name))


def _export_path(call):
    return Path(call[call.index("-o") + 1])


CLEAN_AUDIT = '{"dependencies": [], "fixes": []}'


class _Repo(unittest.TestCase):
    """A real temp directory as cwd, with the subprocess boundary faked."""

    manager = UV

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old)
        self.calls = []
        self.responses = {}  # marker in argv -> (returncode, stdout)
        self.cwds = []
        self.on_lock = None  # called when `uv lock` runs, to rewrite uv.lock
        self.enterContext(mock.patch("bumplib.ecosystems.python._run", side_effect=self._record))
        self.enterContext(mock.patch("bumplib.ecosystems.python._run_shell", side_effect=self._shell))
        self.enterContext(mock.patch("bumplib.ecosystems.python.shutil.which", return_value="/bin/uv"))
        self.enterContext(mock.patch("bumplib.ecosystems.python.detect", return_value=self.manager))

    def _record(self, args, env=None, cwd=None):
        args = list(args)
        self.calls.append(args)
        if self.on_lock and args[:2] == ["uv", "lock"]:
            self.on_lock()
        for marker, (rc, out) in self.responses.items():
            if marker in args:
                return mock.Mock(returncode=rc, stdout=out, stderr="boom" if rc else "")
        return mock.Mock(returncode=0, stdout=CLEAN_AUDIT if "pip-audit" in args else "{}", stderr="")

    def _shell(self, cmd, cwd=None):
        self.calls.append(cmd)
        self.cwds.append(cwd)
        return mock.Mock(returncode=0, stdout="", stderr="")


def lock_text(*pkgs):
    """A uv.lock with one `[[package]]` block per (name, version)."""
    head = 'version = 1\nrequires-python = ">=3.10"\n'
    return head + "".join(
        f'\n[[package]]\nname = "{n}"\nversion = "{v}"\nsource = {{ registry = "x" }}\n' for n, v in pkgs
    )


class _LockRepo(_Repo):
    """uv.lock is written before `uv lock` and rewritten by it."""

    def set_locks(self, before, after, project="."):
        lock = self.root / project / "uv.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(lock_text(*before))
        self.on_lock = lambda: lock.write_text(lock_text(*after) if after is not None else "not toml [")

    def apply(self, *specs, changed=("uv.lock",)):
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=list(changed)):
            return py.handle("apply", list(specs))


class TestOutdatedFromLockfile(_Repo):
    """outdated reads each project's uv.lock through `uv tree`; no venv, no sync."""

    manager = TWO

    def setUp(self):
        super().setUp()
        self.responses["tree"] = (0, (FIX / "uv_tree_outdated_boring.txt").read_text())

    def test_one_frozen_tree_call_per_project(self):
        py.handle("outdated", [])
        trees = [c for c in self.calls if c[:2] == ["uv", "tree"]]
        self.assertEqual([t[t.index("--project") + 1] for t in trees], [str(self.root), str(self.root / NESTED)])
        for t in trees:
            self.assertEqual(t[:5], ["uv", "tree", "--outdated", "--frozen", "--all-groups"])

    def test_never_syncs_or_lists_the_environment(self):
        """#28/#37: no venv is created, read or reconciled."""
        py.handle("outdated", [])
        self.assertFalse(any(c[:2] in (["uv", "sync"], ["uv", "pip"]) for c in self.calls))

    def test_locations_are_each_projects_lockfile(self):
        recs = py.handle("outdated", [])
        self.assertEqual({r.location for r in recs}, {"uv.lock", f"{NESTED}/uv.lock"})
        self.assertEqual(sum(r.location == f"{NESTED}/uv.lock" for r in recs), 26)

    def test_failed_tree_warns_and_only_drops_that_project(self):
        calls = iter([(1, ""), (0, (FIX / "uv_tree_outdated_boring.txt").read_text())])

        def record(args, env=None, cwd=None):
            rc, out = next(calls)
            return mock.Mock(returncode=rc, stdout=out, stderr="no lock")

        with (
            mock.patch("bumplib.ecosystems.python._run", side_effect=record),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            recs = py.handle("outdated", [])
        self.assertEqual({r.location for r in recs}, {f"{NESTED}/uv.lock"})
        self.assertIn("uv tree --outdated", err.getvalue())

    def test_failed_tree_warning_masks_a_url_credential(self):
        def record(args, env=None, cwd=None):
            return mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@idx.example/simple failed")

        with (
            mock.patch("bumplib.ecosystems.python._run", side_effect=record),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            py.handle("outdated", [])
        self.assertIn("://***@idx.example", err.getvalue())
        self.assertNotIn("pw@", err.getvalue())

    def test_pip_failure_warns_and_returns_empty(self):
        self.responses["pip"] = (1, "")
        with (
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(py.handle("outdated", []), [])
        self.assertIn("warning: `pip list --outdated` failed", err.getvalue())

    def test_pip_manager_path_unchanged(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}):
            py.handle("outdated", [])
        self.assertEqual(self.calls, [["pip", "list", "--outdated", "--format", "json"]])


class TestDetectProjects(unittest.TestCase):
    """detect lists one project per tracked uv.lock."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _touch(self, *rels):
        for rel in rels:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("")

    def _detect(self, git_files):
        with (
            mock.patch("bumplib.ecosystems.python.shutil.which", return_value="/bin/uv"),
            mock.patch(
                "bumplib.ecosystems.python._run", return_value=mock.Mock(returncode=0, stdout=git_files, stderr="")
            ),
        ):
            return py.detect(self.root)

    def test_one_project_per_tracked_lockfile_root_first(self):
        self._touch("pyproject.toml", "uv.lock", f"{NESTED}/uv.lock")
        got = self._detect(f"{NESTED}/uv.lock\nuv.lock\n")
        self.assertEqual(got["projects"], [{"dir": ".", "members": ["."]}, {"dir": NESTED, "members": [NESTED]}])

    def test_untracked_or_deleted_lockfiles_are_not_projects(self):
        self._touch("pyproject.toml", "uv.lock")
        got = self._detect("uv.lock\ngone/uv.lock\nxuv.lock\n")  # gone/ absent, xuv.lock a name clash
        self.assertEqual(got["projects"], [{"dir": ".", "members": ["."]}])

    def test_git_unavailable_falls_back_to_root_lock(self):
        self._touch("pyproject.toml", "uv.lock", f"{NESTED}/uv.lock")
        with (
            mock.patch("bumplib.ecosystems.python.shutil.which", return_value="/bin/uv"),
            mock.patch("bumplib.ecosystems.python._run", side_effect=OSError("no git")),
        ):
            got = py.detect(self.root)
        self.assertEqual(got["projects"], [{"dir": ".", "members": ["."]}])

    def test_pyproject_without_lock_is_a_root_project(self):
        self._touch("pyproject.toml")
        self.assertEqual(self._detect("")["projects"], [{"dir": ".", "members": ["."]}])

    def test_pip_mode_has_the_root_project(self):
        self._touch("requirements.txt")
        with mock.patch("bumplib.ecosystems.python.shutil.which", return_value=None):
            got = py.detect(self.root)
        self.assertEqual((got["packageManager"], got["projects"]), ("pip", [{"dir": ".", "members": ["."]}]))


class TestApplyReportsOnlyRealChanges(_LockRepo):
    """#37: `uv lock --upgrade-package X` is a no-op when the lock already holds the
    target, yet apply echoed every spec back in `applied`. For uv the lockfile IS the
    evidence, so an empty git-verified `filesModified` means nothing was applied."""

    def test_uv_noop_apply_reports_nothing_applied(self):
        self.set_locks([("charset-normalizer", "3.5.1")], [("charset-normalizer", "3.5.1")])
        result = self.apply("charset-normalizer==3.5.1", changed=())
        self.assertEqual(result, {"applied": [], "notApplied": [], "filesModified": []})

    def test_uv_apply_with_lock_change_reports_specs(self):
        self.set_locks([("requests", "2.31.0")], [("requests", "2.32.4")])
        result = self.apply("requests==2.32.4")
        self.assertEqual(result, {"applied": ["requests==2.32.4"], "notApplied": [], "filesModified": ["uv.lock"]})

    def test_pip_apply_is_read_back(self):
        """pip install never edits requirements.txt, so the installed set is the evidence."""
        self.responses["list"] = (0, json.dumps([{"name": "requests", "version": "2.32.4"}]))
        with (
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}),
            mock.patch("bumplib.ecosystems.python.changed_files", return_value=[]),
        ):
            result = py.handle("apply", ["requests==2.32.4"])
        self.assertEqual(result, {"applied": ["requests==2.32.4"], "notApplied": [], "filesModified": []})


class TestApplyPerProject(_LockRepo):
    manager = TWO

    def test_default_project_is_the_root(self):
        self.set_locks([("requests", "2.31.0")], [("requests", "2.32.4")])
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=["uv.lock"]) as cf:
            py.handle("apply", ["requests==2.32.4"])
        self.assertEqual(self.calls[0], ["uv", "lock", "--project", str(self.root), "--upgrade-package", "requests"])
        self.assertEqual(self.calls[1], ["uv", "sync", "--project", str(self.root)])
        self.assertEqual(cf.call_args.args[0], ["pyproject.toml", "uv.lock"])

    def test_nested_project_locks_there_and_reports_repo_relative_files(self):
        locked = [f"{NESTED}/uv.lock"]
        self.set_locks([("spacy", "3.8.0")], [("spacy", "3.8.16")], project=NESTED)
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=locked) as cf:
            res = py.handle("apply", ["--project", NESTED, "spacy==3.8.16"])
        where = str(self.root / NESTED)
        self.assertEqual(self.calls[0], ["uv", "lock", "--project", where, "--upgrade-package", "spacy"])
        self.assertEqual(self.calls[1], ["uv", "sync", "--project", where])
        self.assertEqual(cf.call_args.args[0], [f"{NESTED}/pyproject.toml", f"{NESTED}/uv.lock"])
        self.assertEqual(res, {"applied": ["spacy==3.8.16"], "notApplied": [], "filesModified": locked})

    def test_flag_may_follow_the_specs_and_is_not_passed_on_as_a_spec(self):
        self.set_locks([("spacy", "3.8.0")], [("spacy", "3.8.16")], project=NESTED)
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=["x"]):
            res = py.handle("apply", ["spacy==3.8.16", "--project", f"{NESTED}/"])
        self.assertEqual(res["applied"], ["spacy==3.8.16"])
        self.assertIn(str(self.root / NESTED), self.calls[0])

    def test_unknown_project_is_rejected_before_anything_runs(self):
        for bad in ("elsewhere", "../x", "/etc", NESTED + "/sub"):
            with self.subTest(bad), self.assertRaises(ValueError):
                py.handle("apply", ["--project", bad, "x==1"])
        with self.assertRaises(ValueError):
            py.handle("validate", ["--project", "elsewhere"])
        self.assertEqual(self.calls, [])

    def test_malformed_project_flag_is_rejected(self):
        with self.assertRaises(ValueError):
            py.handle("apply", ["x==1", "--project"])
        with self.assertRaises(ValueError):
            py.handle("apply", ["--project", ".", "--project", NESTED])

    def test_pip_accepts_only_the_root(self):
        self.responses["list"] = (0, json.dumps([{"name": "x", "version": "1"}]))
        with (
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}),
            mock.patch("bumplib.ecosystems.python.changed_files", return_value=[]),
        ):
            self.assertEqual(py.handle("apply", ["--project", ".", "x==1"])["applied"], ["x==1"])
            with self.assertRaises(ValueError):
                py.handle("apply", ["--project", NESTED, "x==1"])


class TestValidateRunsWhatIsDeclared(_Repo):
    manager = TWO

    def _pyproject(self, rel, text):
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_text(text)

    def test_declared_tools_run_in_the_projects_directory(self):
        self._pyproject(
            f"{NESTED}/pyproject.toml", "[project]\nname='b'\n[dependency-groups]\ndev=['pytest>=8','ruff']\n"
        )
        res = py.handle("validate", ["--project", NESTED])
        self.assertEqual((res["test"], res["lint"]), ("pass", "pass"))
        self.assertEqual(self.calls, ["uv run pytest", "uv run ruff check ."])
        self.assertEqual(self.cwds, [self.root / NESTED] * 2)

    def test_undeclared_pytest_is_skipped_not_failed(self):
        """boring declares ruff (a [tool.ruff] table) but no pytest."""
        self._pyproject(f"{NESTED}/pyproject.toml", "[project]\nname='b'\n[tool.ruff]\nline-length=99\n")
        res = py.handle("validate", ["--project", NESTED])
        self.assertEqual((res["test"], res["lint"]), ("skipped", "pass"))
        self.assertIn("no pytest declared", res["test_output"])
        self.assertIn(f"{NESTED}/pyproject.toml", res["test_output"])
        self.assertEqual(self.calls, ["uv run ruff check ."])

    def test_missing_pyproject_skips_everything(self):
        res = py.handle("validate", [])
        self.assertEqual((res["test"], res["lint"]), ("skipped", "skipped"))
        self.assertEqual(self.calls, [])

    def test_failed_step_and_validate_tails_mask_a_url_credential(self):
        self._pyproject("pyproject.toml", "[tool.pytest.ini_options]\n[tool.ruff]\n")
        leak = mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@idx.example/x failed")
        with mock.patch("bumplib.ecosystems.python._run", return_value=leak):
            res = py.handle("apply", ["requests@2.0.0"])
        with mock.patch("bumplib.ecosystems.python._run_shell", return_value=leak):
            val = py.handle("validate", [])
        for text in (res["error"], val["test_output"]):
            self.assertIn("://***@idx.example", text)
            self.assertNotIn("pw@", text)

    def test_failure_is_still_fail(self):
        self._pyproject("pyproject.toml", "[tool.pytest.ini_options]\n[tool.ruff]\n")
        with mock.patch(
            "bumplib.ecosystems.python._run_shell", return_value=mock.Mock(returncode=1, stdout="x", stderr="")
        ):
            res = py.handle("validate", [])
        self.assertEqual((res["test"], res["lint"]), ("fail", "fail"))

    def test_pip_validate_keeps_running_both(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}):
            res = py.handle("validate", [])
        self.assertEqual((res["test"], res["lint"]), ("pass", "pass"))
        self.assertEqual(self.calls, ["pytest", "ruff check ."])


class TestDeclared(unittest.TestCase):
    def _declared(self, text, tool):
        with TemporaryDirectory() as td:
            p = Path(td) / "pyproject.toml"
            p.write_text(text)
            return py.declared(p, tool)

    def test_every_place_a_requirement_can_live(self):
        for text in (
            "[project]\ndependencies=['pytest>=8']\n",
            "[project.optional-dependencies]\ntest=['PyTest']\n",
            "[dependency-groups]\ndev=['pytest']\n",
            "[tool.uv]\ndev-dependencies=['pytest[x]>=8; python_version>\"3\"']\n",
            "[tool.pytest.ini_options]\naddopts='-q'\n",
        ):
            with self.subTest(text):
                self.assertTrue(self._declared(text, "pytest"))

    def test_lookalikes_and_absence(self):
        for text in (
            "[project]\ndependencies=['pytest-cov','mypytest']\n",
            "[dependency-groups]\ndev=[{include-group='lint'}]\n",
            "# pytest\n[project]\nname='pytest-fan'\n",
            "not toml [",
        ):
            with self.subTest(text):
                self.assertFalse(self._declared(text, "pytest"))
        self.assertFalse(py.declared(Path("/nonexistent/pyproject.toml"), "ruff"))

    def test_text_fallback_without_tomllib(self):
        with mock.patch("bumplib.ecosystems.python.tomllib", None):
            self.assertTrue(self._declared("[tool.ruff.lint]\nx=1\n", "ruff"))
            self.assertTrue(self._declared("[dependency-groups]\ndev=['pytest>=8']\n", "pytest"))
            self.assertFalse(self._declared("[project]\ndependencies=['pytest-cov']\n", "pytest"))


class TestAuditAgainstLockfile(_Repo):
    """audit must read the LOCKFILE, never the installed environment.

    pip-audit's environment mode asks pip to enumerate installed distributions. In a
    uv-created venv pip enumerates nothing -- measured here: 0 from `pip list` against 33
    dist-info directories on disk and 33 from importlib.metadata -- so pip-audit scanned
    an empty set and reported "No known vulnerabilities found". A security check that
    silently passes because it saw nothing is the failure mode worth engineering against.
    """

    def _export_call(self, n=0):
        return [c for c in self.calls if "export" in c][n]

    def _audit_call(self, n=0):
        return [c for c in self.calls if "pip-audit" in c][n]

    def test_exports_lockfile_to_pylock(self):
        py.handle("audit", [])
        exp = self._export_call()
        self.assertEqual(exp[:2], ["uv", "export"])
        self.assertIn("--frozen", exp)  # never re-resolve to audit
        self.assertEqual(exp[exp.index("--format") + 1], "pylock.toml")
        self.assertEqual(exp[exp.index("--project") + 1], str(self.root))

    def test_export_includes_every_extra_and_group(self):
        """A package reached only through an optional extra (nltk via `boring`) is
        still in uv.lock and still ships to whoever installs the extra; the default
        export leaves it out, so its advisories were never seen."""
        py.handle("audit", [])
        exp = self._export_call()
        self.assertIn("--all-extras", exp)
        self.assertIn("--all-groups", exp)

    def test_lockfile_advisories_are_located_at_uv_lock(self):
        self.responses["pip-audit"] = (1, (FIX / "pip_audit.json").read_text())
        advs = py.handle("audit", [])
        self.assertTrue(advs)
        self.assertEqual({a.location for a in advs}, {"uv.lock"})

    def test_audits_the_exported_file_not_the_environment(self):
        py.handle("audit", [])
        exp, aud = self._export_call(), self._audit_call()
        written = Path(exp[exp.index("-o") + 1])
        self.assertEqual(written.name, "pylock.toml")
        self.assertIn("--locked", aud)
        self.assertEqual(aud[aud.index("--locked") + 1], str(written.parent))

    def test_export_is_temporary_not_written_into_the_project(self):
        """uv ignores a pylock.toml and silently re-resolves, so it must never land
        beside uv.lock where it could be mistaken for the source of truth."""
        py.handle("audit", [])
        written = Path(self._export_call()[self._export_call().index("-o") + 1])
        self.assertNotIn(str(self.root), str(written.resolve()))
        self.assertFalse((self.root / "pylock.toml").exists())

    def test_the_export_is_in_the_runs_scratch(self):
        py.handle("audit", [])
        written = _export_path(self._export_call())
        run_dir = written.parents[3]
        self.assertEqual(written.relative_to(run_dir), Path("work/bump/0/pylock.toml"))
        self.assertTrue(runfiles.is_run_id(run_dir.name))
        manifest = json.loads((run_dir / f"run.{run_dir.name}.json").read_text())
        self.assertEqual(manifest["opened_by"], "dependencies:bump")
        self.assertEqual(manifest["target"], str(self.root))
        self.assertTrue((run_dir / f"plugin.dependencies.{run_dir.name}.json").is_file())

    def test_a_second_audit_is_a_new_run(self):
        py.handle("audit", [])
        py.handle("audit", [])
        self.assertEqual(len(_run_dirs()), 2)

    def test_an_audit_that_cannot_open_a_run_fails(self):
        with (
            mock.patch("runfiles.open_run", side_effect=runfiles.RunFilesError("temp directory unusable")),
            self.assertRaises(runfiles.RunFilesError),
        ):
            py.handle("audit", [])
        self.assertFalse(any("export" in c for c in self.calls))

    def test_an_audit_that_cannot_open_a_run_is_exit_1_through_the_cli(self):
        err = io.StringIO()
        with (
            mock.patch("runfiles.open_run", side_effect=runfiles.RunFilesError("temp directory unusable")),
            contextlib.redirect_stderr(err),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = bump.main(["ecosystem", "python", "audit"])
        self.assertEqual(code, 1)
        self.assertIn("temp directory unusable", err.getvalue())

    def test_pip_audit_opens_no_run(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}):
            py.handle("audit", [])
        self.assertEqual(_run_dirs(), [])

    def test_advisories_parsed_from_audit_output(self):
        self.responses["pip-audit"] = (1, (FIX / "pip_audit.json").read_text())
        advs = py.handle("audit", [])
        self.assertTrue(any("PYSEC" in (a.ids[0] if a.ids else "") for a in advs))

    def _fail_with(self, rc_by_marker):
        """Fake `_run` giving each marker (rc, stdout, stderr)."""

        def record(args, env=None, cwd=None):
            for marker, (rc, out, err) in rc_by_marker.items():
                if marker in args:
                    return mock.Mock(returncode=rc, stdout=out, stderr=err)
            return mock.Mock(returncode=0, stdout=CLEAN_AUDIT, stderr="")

        return mock.patch("bumplib.ecosystems.python._run", side_effect=record)

    def test_a_failed_uv_export_is_an_error(self):
        err = (FIX / "uv_export_fail_no_lockfile.stderr.txt").read_text()
        with self._fail_with({"export": (2, "", err)}), self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        self.assertIn("uv export failed in .", str(cm.exception))
        self.assertIn("Unable to find lockfile", str(cm.exception))

    def test_unusable_pip_audit_output_is_an_error(self):
        err = (FIX / "pip_audit_fail_no_lockfiles.stderr.txt").read_text()
        with self._fail_with({"pip-audit": (1, "", err)}), self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        self.assertIn("pip-audit failed in .", str(cm.exception))
        self.assertIn("no lockfiles found", str(cm.exception))

    def test_a_rejected_report_names_the_reason_and_the_unrelated_stderr(self):
        report = json.dumps({"dependencies": [{"name": "d", "version": "1", "vulns": ["x"]}]})
        with self._fail_with({"pip-audit": (1, report, "Collecting data")}), self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        self.assertIn("pip-audit failed in .", str(cm.exception))
        self.assertIn("not a list of objects", str(cm.exception))
        self.assertIn("Collecting data", str(cm.exception))

    def test_a_banner_is_an_error_not_a_clean_audit(self):
        """Offline, or pip-audit unavailable: a banner is not a clean result."""
        self.responses["pip-audit"] = (1, "error: failed to fetch pip-audit\n")
        with self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        self.assertIn("pip-audit failed in .", str(cm.exception))

    def test_pip_manager_path_unchanged(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}):
            py.handle("audit", [])
        self.assertEqual(self.calls, [["pip-audit", "--format", "json"]])


class TestAuditOpensNoUselessRun(_Repo):
    def test_audit_tool_missing_opens_no_run(self):
        with (
            mock.patch("bumplib.ecosystems.python.shutil.which", return_value=None),
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}),
        ):
            self.assertEqual(py.handle("audit", []), [])
        self.assertEqual(_run_dirs(), [])
        self.assertEqual(self.calls, [])

    def test_no_projects_opens_no_run(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={**UV, "projects": []}):
            self.assertEqual(py.handle("audit", []), [])
        self.assertEqual(_run_dirs(), [])


class TestRootIsTheGitTopLevel(_Repo):
    """From a subdirectory every verb covers the whole repository, as every other plugin's default target does."""

    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        sub = self.root / "docs" / "deep"
        sub.mkdir(parents=True)
        os.chdir(sub)

    def test_detect_reads_the_top_level_and_the_verbs_run_there(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value=UV) as detect:
            py.handle("detect", [])
        detect.assert_called_with(self.root)
        self.assertEqual(Path.cwd().resolve(), self.root)

    def test_the_audit_run_targets_the_top_level(self):
        py.handle("audit", [])
        (run_dir,) = _run_dirs()
        manifest = json.loads((run_dir / f"run.{run_dir.name}.json").read_text())
        self.assertEqual(manifest["target"], str(self.root))

    def test_apply_names_the_top_level_project(self):
        py.handle("apply", ["requests==2.32.4"])
        lock = next(c for c in self.calls if c[:2] == ["uv", "lock"])
        self.assertEqual(lock[lock.index("--project") + 1], str(self.root / "."))


class TestAuditEveryProject(_Repo):
    manager = TWO

    def test_each_project_is_exported_and_located_at_its_own_lockfile(self):
        self.responses["pip-audit"] = (1, (FIX / "pip_audit.json").read_text())
        advs = py.handle("audit", [])
        exports = [c for c in self.calls if "export" in c]
        self.assertEqual([e[e.index("--project") + 1] for e in exports], [str(self.root), str(self.root / NESTED)])
        per = len(advs) // 2
        self.assertTrue(per)
        self.assertEqual([a.location for a in advs], ["uv.lock"] * per + [f"{NESTED}/uv.lock"] * per)

    def test_one_run_per_audit_however_many_projects(self):
        py.handle("audit", [])
        exports = [_export_path(c) for c in self.calls if "export" in c]
        run_dir = exports[0].parents[3]
        self.assertEqual(exports[0].relative_to(run_dir), Path("work/bump/0/pylock.toml"))
        self.assertEqual(exports[1].relative_to(run_dir), Path("work/bump/1/pylock.toml"))
        self.assertEqual(len(_run_dirs()), 1)

    def test_one_projects_failed_export_fails_the_audit_after_trying_both(self):
        err = (FIX / "uv_export_fail_no_lockfile.stderr.txt").read_text()
        results = iter([(0, ""), (1, (FIX / "pip_audit.json").read_text()), (2, "")])
        log = []

        def record(args, env=None, cwd=None):
            log.append(list(args))
            rc, out = next(results)
            return mock.Mock(returncode=rc, stdout=out, stderr=err if rc == 2 else "")

        with mock.patch("bumplib.ecosystems.python._run", side_effect=record), self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        msg = str(cm.exception)
        self.assertIn(f"uv export failed in {NESTED}", msg)
        self.assertNotIn("failed in .", msg)
        self.assertEqual(len([c for c in log if "export" in c]), 2)  # both were tried


class TestPipAuditFailure(_Repo):
    manager = PIP

    def _run_with(self, rc, out, err):
        return mock.patch(
            "bumplib.ecosystems.python._run", return_value=mock.Mock(returncode=rc, stdout=out, stderr=err)
        )

    def test_failed_run_with_no_output_is_an_error(self):
        err = (FIX / "pip_audit_fail_invalid_requirements.stderr.txt").read_text()
        with self._run_with(1, "", err), self.assertRaises(RuntimeError) as cm:
            py.handle("audit", [])
        self.assertIn("pip-audit failed (exit 1)", str(cm.exception))
        self.assertIn("invalid requirements input", str(cm.exception))

    def test_exit_1_with_findings_still_gives_them(self):
        with self._run_with(1, (FIX / "pip_audit.json").read_text(), ""):
            self.assertTrue(py.handle("audit", []))

    def test_a_credential_in_the_failure_is_masked(self):
        with (
            self._run_with(1, "", "ERROR: https://user:pw@idx.example/simple unreachable"),
            self.assertRaises(RuntimeError) as cm,
        ):
            py.handle("audit", [])
        self.assertNotIn("pw@", str(cm.exception))


class TestParseAuditIsStrict(unittest.TestCase):
    def test_non_audit_documents_are_rejected(self):
        for text in ("", "{}", "[]", "null", '{"dependencies": "x"}', "not json"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                py.parse_audit(text)

    def test_an_empty_dependency_list_is_a_clean_audit(self):
        self.assertEqual(py.parse_audit(CLEAN_AUDIT), [])


class TestApplyReportsFailure(_LockRepo):
    """apply must surface a failed package-manager command, never report success (#32)."""

    def setUp(self):
        super().setUp()
        self.set_locks([("tqdm", "4.60.0")], [("tqdm", "4.70.0")])
        self.enterContext(
            mock.patch(
                "bumplib.ecosystems.python.changed_files", side_effect=lambda cands, cwd=None, context="": list(cands)
            )
        )

    def test_uv_lock_failure_surfaces_error(self):
        self.responses["lock"] = (1, "")
        res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["filesModified"], ["pyproject.toml", "uv.lock"])  # the stub echoes the candidates
        self.assertIn("error", res)
        self.assertFalse(any("sync" in c for c in self.calls))  # stops at first failure

    def test_error_names_the_files_the_failed_step_left_changed(self):
        self.responses["sync"] = (1, "")
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=["uv.lock"]) as cf:
            res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertEqual(res["applied"], [])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], ["uv.lock"])
        self.assertEqual(cf.call_args.args[0], ["pyproject.toml", "uv.lock"])

    def test_error_on_a_clean_tree_lists_nothing(self):
        self.responses["lock"] = (1, "")
        with mock.patch("bumplib.ecosystems.python.changed_files", return_value=[]):
            res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], [])

    def test_error_return_has_no_notapplied(self):
        self.responses["lock"] = (1, "")
        res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertIn("error", res)
        self.assertNotIn("notApplied", res)

    def test_uv_sync_failure_surfaces_error(self):
        self.responses["sync"] = (1, "")
        res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertEqual(res["applied"], [])
        self.assertIn("error", res)

    def test_success_reports_git_verified_files(self):
        res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertEqual(res["applied"], ["tqdm==4.70.0"])
        self.assertEqual(res["filesModified"], ["pyproject.toml", "uv.lock"])
        self.assertNotIn("error", res)

    def test_pip_install_failure_surfaces_error(self):
        with mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}):
            self.responses["install"] = (1, "")
            res = py.handle("apply", ["tqdm==4.70.0"])
        self.assertEqual(res["applied"], [])
        self.assertIn("error", res)


class TestReleaseKey(unittest.TestCase):
    def test_ordering(self):
        k = py.release_key
        self.assertGreater(k("2.32.4"), k("2.31.0"))
        self.assertGreater(k("26.3"), k("26.2"))
        self.assertLess(k("2.0.0rc1"), k("2.0.0"))
        self.assertGreaterEqual(k("2.0.0.post1"), k("2.0.0"))
        self.assertLess(k("1.0.dev1"), k("1.0"))
        self.assertLess(k("1.0-Beta2"), k("1.0"))
        self.assertEqual(k("2.0"), k("2.0.0"))
        self.assertIsNone(k("abc"))

    def test_a_word_after_the_release_is_not_a_pre_release(self):
        k = py.release_key
        self.assertEqual(k("1.0.0.build5"), k("1.0.0"))
        self.assertEqual(k("1.0.0-abc"), k("1.0.0"))

    def test_pre_release_stages_order(self):
        k = py.release_key
        self.assertLess(k("2.0.0a1"), k("2.0.0b1"))
        self.assertLess(k("2.0.0b1"), k("2.0.0rc1"))
        self.assertLess(k("2.0.0rc1"), k("2.0.0rc2"))
        self.assertLess(k("2.0.0rc2"), k("2.0.0"))
        self.assertLess(k("1.0.dev1"), k("1.0a1"))
        self.assertEqual(k("2.0.0c1"), k("2.0.0rc1"))
        self.assertEqual(k("2.0.0preview1"), k("2.0.0rc1"))

    def test_an_epoch_leads(self):
        k = py.release_key
        self.assertGreater(k("1!1.0"), k("2.0"))
        self.assertEqual(k("0!1.0"), k("1.0"))
        self.assertIsNone(k("1!abc"))


class TestLockedVersions(unittest.TestCase):
    TEXT = lock_text(("Requests", "2.31.0"), ("typing_extensions", "4.1"), ("typing-extensions", "4.12"))

    def test_every_block_and_every_fork_is_kept(self):
        want = {"requests": {"2.31.0"}, "typing-extensions": {"4.1", "4.12"}}
        self.assertEqual(py.locked_versions(self.TEXT), want)

    def test_line_scan_without_tomllib_gives_the_same_result(self):
        with mock.patch("bumplib.ecosystems.python.tomllib", None):
            got = py.locked_versions(self.TEXT)
        self.assertEqual(got, py.locked_versions(self.TEXT))

    def test_not_a_lock_is_none(self):
        for text in ("not toml [", "version = 1\n", ""):
            for scan in (False, True):
                patch = mock.patch("bumplib.ecosystems.python.tomllib", None) if scan else mock.patch.dict({})
                with self.subTest(text=text, scan=scan), patch:
                    self.assertIsNone(py.locked_versions(text))


class TestUvApplyReadsBack(_LockRepo):
    def test_uv_is_given_the_package_name_only(self):
        # An exact pin makes uv fail the whole batch when a target is capped (#162).
        self.set_locks([("requests", "2.31.0")], [("requests", "2.32.4")])
        self.apply("requests==2.32.4")
        self.assertIn(["--upgrade-package", "requests"], [c[-2:] for c in self.calls if c[:2] == ["uv", "lock"]])
        self.assertFalse(any("requests==2.32.4" in c for c in self.calls if c[:2] == ["uv", "lock"]))

    def test_a_batch_reports_only_the_spec_that_moved(self):
        self.set_locks([("requests", "2.31.0"), ("urllib3", "2.0.0")], [("requests", "2.32.4"), ("urllib3", "2.0.0")])
        res = self.apply("requests==2.32.4", "urllib3==2.2.0")
        self.assertEqual(res["applied"], ["requests==2.32.4"])
        self.assertEqual(
            res["notApplied"], [{"spec": "urllib3==2.2.0", "installed": ["2.0.0"], "reason": "below target"}]
        )

    def test_a_target_already_locked_is_in_neither_list(self):
        self.set_locks([("requests", "2.32.4"), ("x", "1")], [("requests", "2.32.4"), ("x", "2")])
        res = self.apply("requests==2.32.4")
        self.assertEqual((res["applied"], res["notApplied"]), ([], []))

    def test_a_package_missing_from_the_lock_is_not_installed(self):
        self.set_locks([("requests", "2.31.0")], [("requests", "2.31.0")])
        res = self.apply("idna==3.6")
        self.assertEqual(res["notApplied"], [{"spec": "idna==3.6", "installed": [], "reason": "not installed"}])

    def test_a_forked_package_is_applied_when_any_fork_reached_the_target(self):
        self.set_locks([("numpy", "1.26.0"), ("numpy", "2.0.0")], [("numpy", "1.26.4"), ("numpy", "2.1.0")])
        self.assertEqual(self.apply("numpy==2.1.0")["applied"], ["numpy==2.1.0"])

    def test_a_forked_package_lists_every_locked_version_when_none_reached(self):
        self.set_locks([("numpy", "1.26.0"), ("numpy", "2.0.0")], [("numpy", "1.26.4"), ("numpy", "2.0.1")])
        res = self.apply("numpy==2.1.0")
        self.assertEqual(res["applied"], [])
        self.assertEqual(
            res["notApplied"],
            [{"spec": "numpy==2.1.0", "installed": ["1.26.4", "2.0.1"], "reason": "below target"}],
        )

    def test_an_unreadable_lock_after_apply_is_not_applied(self):
        self.set_locks([("requests", "2.31.0")], None)
        res = self.apply("requests==2.32.4")
        self.assertEqual(
            res["notApplied"],
            [{"spec": "requests==2.32.4", "installed": [], "reason": "installed versions unreadable"}],
        )
        self.assertEqual(res["applied"], [])

    def test_a_missing_lock_before_reads_as_empty(self):
        self.on_lock = lambda: (self.root / "uv.lock").write_text(lock_text(("requests", "2.32.4")))
        self.assertEqual(self.apply("requests==2.32.4")["applied"], ["requests==2.32.4"])

    def test_a_lock_at_an_earlier_pre_release_is_below_target(self):
        self.set_locks([("x", "1.0.0")], [("x", "2.0.0rc1")])
        res = self.apply("x==2.0.0rc2")
        self.assertEqual(res["applied"], [])
        self.assertEqual(
            res["notApplied"], [{"spec": "x==2.0.0rc2", "installed": ["2.0.0rc1"], "reason": "below target"}]
        )

    def test_a_fork_with_an_unreadable_version_below_target_is_unreadable(self):
        self.set_locks([("x", "1.0")], [("x", "weird"), ("x", "1.0")])
        res = self.apply("x==2.0")
        self.assertEqual(res["applied"], [])
        self.assertEqual(
            res["notApplied"],
            [{"spec": "x==2.0", "installed": ["1.0", "weird"], "reason": "installed versions unreadable"}],
        )

    def test_a_spec_that_is_not_pinned_stays_applied(self):
        self.set_locks([("requests", "2.31.0")], [("requests", "2.32.4")])
        res = self.apply("requests", "requests>=2")
        self.assertEqual((res["applied"], res["notApplied"]), (["requests", "requests>=2"], []))


class TestPipApplyReadsBack(_Repo):
    def _apply(self, listing, spec="requests==2.32.4"):
        self.responses["list"] = (0, listing)
        with (
            mock.patch("bumplib.ecosystems.python.detect", return_value={"packageManager": "pip", "present": True}),
            mock.patch("bumplib.ecosystems.python.changed_files", return_value=[]),
        ):
            return py.handle("apply", [spec])

    def _listing(self, name, version):
        return json.dumps([{"name": name, "version": version}])

    def test_below_equal_above_and_missing_the_target(self):
        below = self._apply(self._listing("requests", "2.31.0"))
        self.assertEqual(
            below["notApplied"], [{"spec": "requests==2.32.4", "installed": ["2.31.0"], "reason": "below target"}]
        )
        self.assertEqual(below["applied"], [])
        for have in ("2.32.4", "2.33.0"):
            with self.subTest(have=have):
                self.assertEqual(self._apply(self._listing("requests", have))["applied"], ["requests==2.32.4"])
        missing = self._apply(self._listing("idna", "3.6"))
        self.assertEqual(
            missing["notApplied"], [{"spec": "requests==2.32.4", "installed": [], "reason": "not installed"}]
        )

    def test_unparseable_output_is_unreadable(self):
        res = self._apply("WARNING: not json")
        self.assertEqual(
            res["notApplied"],
            [{"spec": "requests==2.32.4", "installed": [], "reason": "installed versions unreadable"}],
        )

    def test_names_compare_normalized(self):
        res = self._apply(self._listing("Typing_Extensions", "4.12.0"), "typing-extensions==4.12.0")
        self.assertEqual((res["applied"], res["notApplied"]), (["typing-extensions==4.12.0"], []))

    def test_the_readback_command(self):
        self._apply(self._listing("requests", "2.32.4"))
        self.assertEqual(self.calls[-1], ["pip", "list", "--format", "json"])

    def test_an_installed_version_without_a_release_is_unreadable(self):
        res = self._apply(self._listing("requests", "weird"))
        self.assertEqual(
            res["notApplied"],
            [{"spec": "requests==2.32.4", "installed": ["weird"], "reason": "installed versions unreadable"}],
        )


class TestRecordedReadback(unittest.TestCase):
    """uv.lock and `pip list --format json` as recorded (uv.lock revision 3 from uv 0.11.x, pip 26.3)."""

    LOCK = (FIX / "uv_lock_readback.lock").read_text()
    LISTING = (FIX / "pip_list.json").read_text()

    def test_locked_versions_reads_the_recorded_lock(self):
        got = py.locked_versions(self.LOCK)
        self.assertEqual(set(got), {"idna", "probe", "typing-extensions"})
        self.assertEqual(got["idna"], {"3.21"})

    def test_the_line_scan_fallback_agrees_without_tomllib(self):
        want = py.locked_versions(self.LOCK)
        with mock.patch.object(py, "tomllib", None):
            self.assertEqual(py.locked_versions(self.LOCK), want)

    def test_listed_versions_reads_the_recording_with_normalized_names(self):
        got = py.listed_versions(self.LISTING)
        self.assertEqual(got, {"idna": {"3.21"}, "pip": {"26.3"}, "typing-extensions": {"4.16.0"}})


if __name__ == "__main__":
    unittest.main()
