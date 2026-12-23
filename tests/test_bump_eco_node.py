import contextlib
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bumplib import categorize as cat
from bumplib.ecosystems import node

BASE = Path(__file__).resolve().parents[1]
FIX = BASE / "tests" / "fixtures" / "bump"


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def _ls_json(installed):
    """`npm ls --json`-shaped output reporting each name at one installed version."""
    return json.dumps({"name": "fixture", "dependencies": {n: {"version": v} for n, v in installed.items()}})


# What the apply fixtures' package manager reports as installed after the commands ran.
_REACHED = {"eslint": "10.8.0", "three": "0.185.1", "@types/three": "0.185.4", "undici": "7.29.0"}


class TestNode(unittest.TestCase):
    def test_parse_pnpm_outdated(self):
        recs = {r.name: r for r in node.parse_outdated((FIX / "pnpm_outdated.json").read_text(), "pnpm")}
        self.assertEqual(recs["eslint"].current, "9.38.0")
        self.assertEqual(recs["eslint"].latest, "9.39.2")
        self.assertEqual(recs["eslint"].bump, "minor")

    def test_parse_audit(self):
        advs = node.parse_audit((FIX / "npm_audit.json").read_text(), "npm")
        self.assertTrue(any(a.package == "qs" for a in advs))

    def test_parse_audit_pnpm(self):
        advs = node.parse_audit((FIX / "pnpm_audit.json").read_text(), "pnpm")
        self.assertEqual(len(advs), 1)
        adv = advs[0]
        self.assertEqual(adv.package, "qs")
        self.assertEqual(adv.severity, "HIGH")
        self.assertEqual(adv.fixed, "6.14.2")
        self.assertEqual(adv.ids, ["CVE-2022-24999"])

    def test_audit_missing_binary(self):
        """Regression test: audit verb should return [] when binary is missing."""
        err = io.StringIO()
        with (
            mock.patch("bumplib.ecosystems.node.shutil.which", return_value=None),
            mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": "npm"}),
            contextlib.redirect_stderr(err),
        ):
            result = node.handle("audit", [])
        self.assertEqual(result, [])
        self.assertIn("warning: npm not found; node audit skipped", err.getvalue())

    def test_audit_missing_pnpm_warns_naming_pnpm(self):
        err = io.StringIO()
        with (
            mock.patch("bumplib.ecosystems.node.shutil.which", return_value=None),
            mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": "pnpm"}),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(node.handle("audit", []), [])
        self.assertIn("warning: pnpm not found; node audit skipped", err.getvalue())

    def test_audit_failure_detail_includes_the_pnpm_error_message(self):
        data = {"error": {"code": "ERR_PNPM_AUDIT_BAD_RESPONSE", "message": "The audit endpoint responded 500"}}
        detail = node._failure_detail(data)
        self.assertIn("ERR_PNPM_AUDIT_BAD_RESPONSE", detail)
        self.assertIn("The audit endpoint responded 500", detail)

    def test_a_pnpm_error_object_reaches_the_audit_error(self):
        text = json.dumps({"error": {"code": "ERR_PNPM_X", "message": "registry unreachable"}})
        with TemporaryDirectory() as tmp, self.assertRaises(RuntimeError) as cm:
            root = Path(tmp).resolve()
            (root / "package.json").write_text("{}")
            with (
                contextlib.chdir(root),
                mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/x"),
                mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": "pnpm"}),
                mock.patch(
                    "bumplib.ecosystems.node._run",
                    return_value=subprocess.CompletedProcess([], 1, text, ""),
                ),
            ):
                node.handle("audit", [])
        self.assertIn("audit failed: ERR_PNPM_X; registry unreachable (exit 1)", str(cm.exception))

    def test_outdated_missing_binary(self):
        """Regression test: outdated verb should return [] when binary is missing."""
        with mock.patch("bumplib.ecosystems.node.shutil.which", return_value=None):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                result = node.handle("outdated", [])
            self.assertEqual(result, [])
            self.assertIn("warning: ", err.getvalue())

    def test_outdated_failure_warns_with_a_masked_tail_and_returns_empty(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@reg.example/x failed")
        with (
            mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/npm"),
            mock.patch("bumplib.ecosystems.node._run", return_value=failed),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(node.handle("outdated", []), [])
        self.assertIn("warning: `npm outdated` failed", err.getvalue())
        self.assertNotIn("pw@", err.getvalue())

    def _outdated(self, stdout):
        done = mock.Mock(returncode=1, stdout=stdout, stderr="")
        with (
            mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/npm"),
            mock.patch("bumplib.ecosystems.node._run", return_value=done),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            return node.handle("outdated", []), err.getvalue()

    def test_outdated_error_object_on_stdout_is_a_failure_not_a_package(self):
        recs, err = self._outdated('{"error": {"code": "E401", "summary": "bad _authToken=hunter2", "detail": ""}}')
        self.assertEqual(recs, [])
        self.assertIn("warning: `npm outdated` failed; no records (exit 1): E401; bad _authToken=***", err)

    def test_outdated_package_named_error_is_still_a_package(self):
        recs, err = self._outdated('{"error": {"current": "7.0.0", "wanted": "7.0.2", "latest": "10.4.0"}}')
        self.assertEqual([(r.name, r.latest) for r in recs], [("error", "10.4.0")])
        self.assertEqual(err, "")


class TestParseOutdatedShapes(unittest.TestCase):
    """`npm outdated --json` maps a name to a dict OR a list of per-dependent entries."""

    def setUp(self):
        self.text = (FIX / "npm_outdated_workspaces.json").read_text()

    def test_list_valued_entry_does_not_raise(self):
        """Regression: the list shape used to raise AttributeError: 'list' object has no
        attribute 'get'."""
        recs = {r.name: r for r in node.parse_outdated(self.text, "npm")}
        self.assertEqual(recs["js-yaml"].current, "4.3.0")
        self.assertEqual(recs["js-yaml"].latest, "5.2.3")
        self.assertEqual(recs["js-yaml"].bump, "major")

    def test_dict_and_list_shapes_both_parsed(self):
        names = {r.name for r in node.parse_outdated(self.text, "npm")}
        self.assertEqual(names, {"eslint", "js-yaml", "three", "undici"})

    def test_duplicate_dependents_collapse_to_one_record(self):
        """js-yaml is listed twice (core + server) at the same versions -> one record."""
        recs = [r for r in node.parse_outdated(self.text, "npm") if r.name == "js-yaml"]
        self.assertEqual(len(recs), 1)

    def test_non_dict_entries_skipped(self):
        recs = node.parse_outdated('{"a": [null, "junk"], "b": {"current": "1.0.0", "latest": "1.0.1"}}', "npm")
        self.assertEqual([r.name for r in recs], ["b"])

    def test_empty_input(self):
        self.assertEqual(node.parse_outdated("", "npm"), [])


class TestDepIndex(unittest.TestCase):
    """Direct-vs-transitive classification reads the real workspace manifests."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        _write(
            self.root / "package.json",
            {"name": "monorepo", "workspaces": ["packages/*"], "devDependencies": {"eslint": "^10.3.0"}},
        )
        _write(
            self.root / "packages" / "viewer" / "package.json",
            {"name": "@mono/viewer", "dependencies": {"three": "^0.184.0"}, "devDependencies": {"jsdom": "^29.0.0"}},
        )
        # must be ignored: vendored copies are not declarations
        _write(
            self.root / "node_modules" / "undici" / "package.json",
            {"name": "undici", "dependencies": {"never-declared": "^1.0.0"}},
        )

    def test_indexes_root_and_workspace_manifests(self):
        idx = node.dep_index(self.root)
        self.assertEqual(idx["eslint"]["location"], "package.json")
        self.assertEqual(idx["eslint"]["type"], "dev")
        self.assertEqual(idx["three"]["location"], "packages/viewer/package.json")
        self.assertEqual(idx["three"]["range"], "^0.184.0")
        self.assertEqual(idx["three"]["workspaceDir"], "packages/viewer")
        self.assertEqual(idx["three"]["workspaceName"], "@mono/viewer")

    def test_node_modules_not_walked(self):
        self.assertNotIn("never-declared", node.dep_index(self.root))

    def test_unreadable_manifest_is_skipped(self):
        (self.root / "packages" / "broken").mkdir(parents=True)
        (self.root / "packages" / "broken" / "package.json").write_text("{not json")
        self.assertIn("eslint", node.dep_index(self.root))

    def test_kind_and_location_from_index(self):
        recs = {
            r.name: r
            for r in node.parse_outdated(
                (FIX / "npm_outdated_workspaces.json").read_text(), "npm", node.dep_index(self.root)
            )
        }
        self.assertEqual(recs["three"].kind, "direct")
        self.assertEqual(recs["three"].location, "packages/viewer/package.json")
        self.assertEqual(recs["three"].meta["declaredRange"], "^0.184.0")
        # undici is only ever a transitive dep here
        self.assertEqual(recs["undici"].kind, "transitive")
        self.assertEqual(recs["undici"].location, "package.json")

    def test_no_index_keeps_legacy_direct_assumption(self):
        recs = {r.name: r for r in node.parse_outdated((FIX / "npm_outdated_workspaces.json").read_text(), "npm")}
        self.assertEqual(recs["undici"].kind, "direct")


class TestSemverRange(unittest.TestCase):
    def test_caret(self):
        self.assertTrue(node.satisfies("1.9.0", "^1.2.3"))
        self.assertFalse(node.satisfies("2.0.0", "^1.2.3"))
        self.assertFalse(node.satisfies("1.2.2", "^1.2.3"))

    def test_caret_zero_major_pins_minor(self):
        """^0.184.0 admits 0.184.x but not 0.185.0 -- the case `npm update` cannot cross."""
        self.assertTrue(node.satisfies("0.184.9", "^0.184.0"))
        self.assertFalse(node.satisfies("0.185.1", "^0.184.0"))

    def test_caret_zero_minor_pins_patch(self):
        self.assertTrue(node.satisfies("0.0.3", "^0.0.3"))
        self.assertFalse(node.satisfies("0.0.4", "^0.0.3"))

    def test_tilde(self):
        self.assertTrue(node.satisfies("1.2.9", "~1.2.3"))
        self.assertFalse(node.satisfies("1.3.0", "~1.2.3"))

    def test_exact_pin(self):
        self.assertTrue(node.satisfies("1.2.3", "1.2.3"))
        self.assertFalse(node.satisfies("1.2.4", "1.2.3"))

    def test_unknown_forms_are_none_not_false(self):
        """None means 'cannot prove' -- callers must stay conservative, never guess."""
        for rng in (
            "*",
            "1.x",
            "latest",
            ">=1.2.3",
            "^1 || ^2",
            "workspace:*",
            "file:../local",
            "github:o/r",
            "",
            "1.2.3-beta.1",
        ):
            self.assertIsNone(node.satisfies("2.0.0", rng), rng)
        self.assertIsNone(node.satisfies("not-a-version", "^1.0.0"))

    def test_widen_preserves_operator(self):
        self.assertEqual(node._widen("^0.184.0", "0.185.1"), "^0.185.1")
        self.assertEqual(node._widen("~1.2.3", "1.3.0"), "~1.3.0")
        self.assertEqual(node._widen("1.2.3", "1.2.4"), "1.2.4")


class TestSplitSpec(unittest.TestCase):
    def test_plain_scoped_and_bare(self):
        self.assertEqual(node.split_spec("eslint@9.1.0"), ("eslint", "9.1.0"))
        self.assertEqual(node.split_spec("@angular/core@20.0.0"), ("@angular/core", "20.0.0"))
        self.assertEqual(node.split_spec("eslint"), ("eslint", ""))
        self.assertEqual(node.split_spec("@angular/core"), ("@angular/core", ""))

    def test_pkg_name_wrapper_unchanged(self):
        self.assertEqual(node._pkg_name("@angular/core@20"), "@angular/core")


class TestApply(unittest.TestCase):
    """apply() must honor the version in a `name@X.Y.Z` spec, which it previously discarded."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        _write(self.root / "package.json", {"name": "monorepo", "devDependencies": {"eslint": "^10.3.0"}})
        _write(
            self.root / "packages" / "viewer" / "package.json",
            {
                "name": "@mono/viewer",
                "dependencies": {"three": "^0.184.0"},
                "devDependencies": {"@types/three": "^0.184.0"},
            },
        )
        (self.root / "package-lock.json").write_text("{}")
        self.calls = []
        self.enterContext(mock.patch("bumplib.ecosystems.node.proj.enter_root", return_value=self.root))
        self.enterContext(mock.patch("bumplib.ecosystems.node._run", side_effect=self._record))
        self.enterContext(
            mock.patch(
                "bumplib.ecosystems.node.changed_files", side_effect=lambda cands, cwd=None, context="": list(cands)
            )
        )

    def _record(self, args):
        self.calls.append(list(args))
        if "ls" in args:
            return mock.Mock(returncode=0, stdout=_ls_json(_REACHED), stderr="")
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_failed_step_and_validate_tails_mask_a_url_credential(self):
        leak = mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@reg.example/x failed")
        with mock.patch("bumplib.ecosystems.node._run", return_value=leak):
            res = node.handle("apply", ["eslint@10.8.0"])
        with mock.patch("bumplib.ecosystems.node._run_shell", return_value=leak):
            val = node.handle("validate", [])
        for text in (res["error"], val["test_output"]):
            self.assertIn("://***@reg.example", text)
            self.assertNotIn("pw@", text)

    def test_in_range_target_uses_update_only(self):
        node.handle("apply", ["eslint@10.8.0"])
        self.assertIn(["npm", "update", "eslint"], self.calls)
        self.assertFalse(any("install" in cmd and len(cmd) > 2 for cmd in self.calls))

    def test_out_of_range_target_installs_into_its_workspace(self):
        """three@0.185.1 is outside ^0.184.0, so the manifest range must be rewritten."""
        node.handle("apply", ["three@0.185.1"])
        self.assertIn(["npm", "install", "-w", "packages/viewer", "three@^0.185.1"], self.calls)
        self.assertNotIn(["npm", "update", "three"], self.calls)

    def test_dev_dependency_keeps_its_save_flag(self):
        node.handle("apply", ["@types/three@0.185.4"])
        self.assertIn(["npm", "install", "-w", "packages/viewer", "-D", "@types/three@^0.185.4"], self.calls)

    def test_transitive_and_bare_specs_stay_on_update(self):
        node.handle("apply", ["undici@7.29.0", "eslint"])
        self.assertIn(["npm", "update", "undici", "eslint"], self.calls)

    def test_files_modified_reports_real_manifests(self):
        res = node.handle("apply", ["three@0.185.1", "eslint@10.8.0"])
        self.assertEqual(res["filesModified"], ["package-lock.json", "package.json", "packages/viewer/package.json"])
        self.assertEqual(res["applied"], ["three@0.185.1", "eslint@10.8.0"])

    def test_mixed_batch_splits_between_install_and_update(self):
        node.handle("apply", ["three@0.185.1", "eslint@10.8.0", "undici@7.29.0"])
        self.assertIn(["npm", "install", "-w", "packages/viewer", "three@^0.185.1"], self.calls)
        self.assertIn(["npm", "update", "eslint", "undici"], self.calls)

    def test_pnpm_targets_workspace_by_name(self):
        """pnpm's -w means 'the workspace root', so a workspace is selected with --filter."""
        (self.root / "pnpm-lock.yaml").write_text("")
        res = node.handle("apply", ["three@0.185.1"])
        self.assertIn(["pnpm", "add", "--filter", "@mono/viewer", "three@^0.185.1"], self.calls)
        self.assertIn("pnpm-lock.yaml", res["filesModified"])

    def test_pnpm_plain_repo_omits_workspace_flag(self):
        """A single-package pnpm repo has no workspace, so `-w` is rejected by pnpm (#40)."""
        (self.root / "pnpm-lock.yaml").write_text("")
        node.handle("apply", ["eslint@11.0.0"])
        self.assertIn(["pnpm", "add", "-D", "eslint@^11.0.0"], self.calls)
        self.assertFalse(any("-w" in cmd for cmd in self.calls))

    def test_pnpm_workspace_root_keeps_w_flag(self):
        """At a real workspace root, plain `pnpm add` fails with ERR_PNPM_ADDING_TO_ROOT."""
        (self.root / "pnpm-lock.yaml").write_text("")
        (self.root / "pnpm-workspace.yaml").write_text("packages:\n  - packages/*\n")
        node.handle("apply", ["eslint@11.0.0"])
        self.assertIn(["pnpm", "add", "-w", "-D", "eslint@^11.0.0"], self.calls)


class TestApplyReportsFailure(unittest.TestCase):
    """apply must surface a failed npm/pnpm command, never report success (#32)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        _write(self.root / "package.json", {"name": "monorepo", "devDependencies": {"eslint": "^10.3.0"}})
        (self.root / "package-lock.json").write_text("{}")
        self.calls = []
        self.fail_on = None
        self.enterContext(mock.patch("bumplib.ecosystems.node.proj.enter_root", return_value=self.root))
        self.enterContext(mock.patch("bumplib.ecosystems.node._run", side_effect=self._record))
        self.enterContext(
            mock.patch(
                "bumplib.ecosystems.node.changed_files", side_effect=lambda cands, cwd=None, context="": list(cands)
            )
        )

    def _record(self, args):
        args = list(args)
        self.calls.append(args)
        if self.fail_on and self.fail_on in args:
            return mock.Mock(returncode=1, stdout="", stderr="ERESOLVE unable to resolve")
        if "ls" in args:
            return mock.Mock(returncode=0, stdout=_ls_json(_REACHED), stderr="")
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_update_failure_surfaces_error(self):
        self.fail_on = "update"
        res = node.handle("apply", ["eslint@10.8.0"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["filesModified"], ["package-lock.json", "package.json"])  # the stub echoes the candidates
        self.assertIn("ERESOLVE", res["error"])
        self.assertFalse(any(c[-1:] == ["install"] for c in self.calls))  # stops before final install

    def test_error_names_the_files_the_failed_step_left_changed(self):
        self.fail_on = "install"
        with mock.patch("bumplib.ecosystems.node.changed_files", return_value=["package-lock.json"]) as cf:
            res = node.handle("apply", ["eslint@10.8.0"])
        self.assertEqual(res["applied"], [])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], ["package-lock.json"])
        self.assertEqual(cf.call_args.args[0], ["package-lock.json", "package.json"])

    def test_error_candidates_are_the_manifests_of_the_specs_reached_not_later_ones(self):
        _write(
            self.root / "package.json",
            {"name": "monorepo", "workspaces": ["packages/*"], "devDependencies": {"eslint": "^10.3.0"}},
        )
        _write(
            self.root / "packages" / "viewer" / "package.json",
            {"name": "@mono/viewer", "dependencies": {"three": "^0.184.0"}},
        )
        _write(
            self.root / "packages" / "other" / "package.json",
            {"name": "@mono/other", "dependencies": {"left-pad": "^1.0.0"}},
        )
        self.fail_on = "install"  # spec 2 (three, out of range) is installed, and fails
        with mock.patch("bumplib.ecosystems.node.changed_files", return_value=[]) as cf:
            res = node.handle("apply", ["eslint@10.8.0", "three@0.185.1", "left-pad@1.3.0"])
        self.assertIn("error", res)
        self.assertEqual(cf.call_args.args[0], ["package-lock.json", "package.json", "packages/viewer/package.json"])

    def test_error_on_a_clean_tree_lists_nothing(self):
        self.fail_on = "update"
        with mock.patch("bumplib.ecosystems.node.changed_files", return_value=[]):
            res = node.handle("apply", ["eslint@10.8.0"])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], [])

    def test_error_return_has_no_notapplied(self):
        self.fail_on = "update"
        res = node.handle("apply", ["eslint@10.8.0"])
        self.assertIn("error", res)
        self.assertNotIn("notApplied", res)

    def test_install_failure_surfaces_error(self):
        self.fail_on = "install"
        res = node.handle("apply", ["eslint@10.8.0"])
        self.assertIn("error", res)

    def test_success_shape_unchanged(self):
        res = node.handle("apply", ["eslint@10.8.0"])
        self.assertEqual(res["applied"], ["eslint@10.8.0"])
        # eslint is declared in the root manifest, so its location joins the lockfile
        self.assertEqual(res["filesModified"], ["package-lock.json", "package.json"])
        self.assertNotIn("error", res)


class TestInstalledVersions(unittest.TestCase):
    """Reading `pnpm ls -r --json` / `npm ls --all --json` output, recorded from real runs (#138)."""

    def test_pnpm10_after_a_mixed_update_still_holds_the_old_transitive(self):
        found = node.installed_versions((FIX / "pnpm10_ls_transitive_stale.json").read_text(), "pnpm")
        self.assertEqual(found["cross-spawn"], {"7.0.6"})
        self.assertEqual(found["ms"], {"2.1.3"})

    def test_pnpm10_and_pnpm12_after_a_transitive_update(self):
        for fixture in ("pnpm10_ls_transitive_moved.json", "pnpm12_ls_transitive_moved.json"):
            with self.subTest(fixture=fixture):
                found = node.installed_versions((FIX / fixture).read_text(), "pnpm")
                self.assertEqual(found["cross-spawn"], {"7.1.2"})
                self.assertEqual(found["ms"], {"2.1.3"})

    def test_npm_shape(self):
        found = node.installed_versions((FIX / "npm_ls_transitive.json").read_text(), "npm")
        self.assertEqual(found["cross-spawn"], {"7.1.2"})
        self.assertEqual(found["ms"], {"2.1.1"})

    def test_dev_and_optional_dependencies_are_walked(self):
        text = json.dumps(
            [{"devDependencies": {"a": {"version": "1.0.0"}}, "optionalDependencies": {"b": {"version": "2.0.0"}}}]
        )
        self.assertEqual(node.installed_versions(text, "pnpm"), {"a": {"1.0.0"}, "b": {"2.0.0"}})

    def test_a_pnpm_alias_counts_under_its_real_name(self):
        text = json.dumps(
            [
                {
                    "dependencies": {
                        "sem-old": {"from": "semver", "version": "6.3.0"},
                        "semver": {"from": "semver", "version": "7.6.0"},
                    }
                }
            ]
        )
        found = node.installed_versions(text, "pnpm")
        self.assertEqual(found, {"semver": {"6.3.0", "7.6.0"}})
        self.assertNotIn("sem-old", found)

    def test_npm_ignores_a_from_field(self):
        text = json.dumps(
            {
                "dependencies": {
                    "semver": {
                        "from": "bogus@^1",
                        "version": "7.6.0",
                        "resolved": "https://registry.npmjs.org/semver/-/semver-7.6.0.tgz",
                    },
                    "other": {"from": "bogus", "version": "1.0.0"},
                }
            }
        )
        found = node.installed_versions(text, "npm")
        self.assertEqual(found, {"semver": {"7.6.0"}, "other": {"1.0.0"}})

    def test_an_npm_alias_counts_under_the_name_in_resolved(self):
        def one(key, version, resolved):
            return node.installed_versions(
                json.dumps({"dependencies": {key: {"version": version, "resolved": resolved}}}), "npm"
            )

        self.assertEqual(
            one("sem-old", "6.3.0", "https://registry.npmjs.org/semver/-/semver-6.3.0.tgz"), {"semver": {"6.3.0"}}
        )
        self.assertEqual(
            one("alias", "1.0.0", "https://registry.npmjs.org/@scope/pkg/-/pkg-1.0.0.tgz"), {"@scope/pkg": {"1.0.0"}}
        )
        self.assertEqual(
            one("a", "6.3.0", "https://host/artifactory/api/npm/npm-remote/semver/-/semver-6.3.0.tgz"),
            {"semver": {"6.3.0"}},
        )
        self.assertEqual(
            one("a", "1.0.0", "https://host/repository/npm/@scope/pkg/-/pkg-1.0.0.tgz"), {"@scope/pkg": {"1.0.0"}}
        )
        self.assertEqual(one("local", "1.0.0", "file:../local"), {"local": {"1.0.0"}})
        self.assertEqual(one("g", "1.0.0", "git+ssh://git@github.com/o/g.git#abc"), {"g": {"1.0.0"}})

    def test_the_manager_is_required_and_must_be_pnpm_or_npm(self):
        with self.assertRaises(TypeError):
            node.installed_versions("{}")
        for mgr in ("yarn", "", None):
            with self.subTest(mgr=mgr), self.assertRaisesRegex(ValueError, "yarn|''|None"):
                node.installed_versions("{}", mgr)

    def test_unreadable_output_is_none(self):
        for text in ("", "not json", "42", '"x"'):
            with self.subTest(text=text):
                self.assertIsNone(node.installed_versions(text, "pnpm"))


class TestReached(unittest.TestCase):
    def test_reached_when_every_copy_in_the_target_line_is_at_or_past_it(self):
        self.assertTrue(node.reached("7.1.0", {"7.1.2"}))
        self.assertTrue(node.reached("7.1.0", {"7.1.0"}))

    def test_not_reached_when_a_copy_in_the_line_stays_below(self):
        self.assertFalse(node.reached("7.1.0", {"7.0.6"}))
        self.assertFalse(node.reached("7.1.0", {"7.1.2", "7.0.6"}))

    def test_copies_on_other_major_lines_are_out_of_scope(self):
        self.assertTrue(node.reached("7.1.0", {"6.0.5", "7.1.2"}))
        self.assertFalse(node.reached("7.1.0", {"6.0.5"}))  # nothing on the target's line

    def test_zero_major_lines_follow_caret_rules(self):
        self.assertTrue(node.reached("0.185.1", {"0.184.0", "0.185.1"}))
        self.assertFalse(node.reached("0.185.1", {"0.185.0"}))

    def test_absent_package_is_not_reached(self):
        self.assertFalse(node.reached("7.1.0", set()))


class TestApplyTransitive(unittest.TestCase):
    """A transitive spec must really move, and is never reported applied when it did not (#138)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        _write(self.root / "package.json", {"name": "app", "dependencies": {"ms": "^2.1.0", "cross-env": "10.1.0"}})
        (self.root / "pnpm-lock.yaml").write_text("")
        self.calls = []
        self.ls_stdout = (FIX / "pnpm10_ls_transitive_moved.json").read_text()
        self.enterContext(mock.patch("bumplib.ecosystems.node.proj.enter_root", return_value=self.root))
        self.enterContext(mock.patch("bumplib.ecosystems.node._run", side_effect=self._record))
        self.enterContext(
            mock.patch(
                "bumplib.ecosystems.node.changed_files", side_effect=lambda cands, cwd=None, context="": list(cands)
            )
        )

    def _record(self, args):
        self.calls.append(list(args))
        return mock.Mock(returncode=0, stdout=self.ls_stdout if "ls" in args else "", stderr="")

    def test_pnpm_updates_transitive_names_in_their_own_call(self):
        """pnpm 10 leaves a transitive name unmoved when one `update` also names a direct one."""
        node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        self.assertIn(["pnpm", "update", "ms"], self.calls)
        self.assertIn(["pnpm", "update", "cross-spawn"], self.calls)
        self.assertNotIn(["pnpm", "update", "ms", "cross-spawn"], self.calls)
        updates = [i for i, c in enumerate(self.calls) if c[:2] == ["pnpm", "update"]]
        self.assertLess(max(updates), self.calls.index(["pnpm", "install"]))

    def test_npm_keeps_one_update_call(self):
        (self.root / "pnpm-lock.yaml").unlink()
        (self.root / "package-lock.json").write_text("{}")
        self.ls_stdout = (FIX / "npm_ls_transitive.json").read_text()
        node.handle("apply", ["ms@2.1.1", "cross-spawn@7.1.0"])
        self.assertIn(["npm", "update", "ms", "cross-spawn"], self.calls)

    def test_readback_commands(self):
        node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        self.assertEqual(self.calls[-1], ["pnpm", "ls", "-r", "--json", "--depth", "99", "cross-spawn", "ms"])
        (self.root / "pnpm-lock.yaml").unlink()
        (self.root / "package-lock.json").write_text("{}")
        node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        self.assertEqual(self.calls[-1], ["npm", "ls", "--all", "--json"])

    def test_an_alias_copy_below_the_target_blocks_the_spec(self):
        self.ls_stdout = json.dumps(
            [
                {
                    "dependencies": {
                        "semver": {"from": "semver", "version": "6.3.1"},
                        "sem-old": {"from": "semver", "version": "6.3.0"},
                    }
                }
            ]
        )
        res = node.handle("apply", ["semver@6.3.1"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(
            res["notApplied"], [{"spec": "semver@6.3.1", "installed": ["6.3.0", "6.3.1"], "reason": "below target"}]
        )

    def test_npm_reads_back_the_whole_tree(self):
        (self.root / "pnpm-lock.yaml").unlink()
        (self.root / "package-lock.json").write_text("{}")
        node.handle("apply", ["ms@2.1.3"])
        self.assertEqual(self.calls[-1], ["npm", "ls", "--all", "--json"])

    def test_pnpm_updates_recursively_in_a_workspace(self):
        node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        self.assertIn(["pnpm", "update", "ms"], self.calls)
        self.assertFalse(any("-r" in c for c in self.calls if "update" in c))
        self.calls.clear()
        (self.root / "pnpm-workspace.yaml").write_text("packages:\n  - 'packages/*'\n")
        node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        updates = [c for c in self.calls if "update" in c]
        self.assertEqual(updates, [["pnpm", "-r", "update", "ms"], ["pnpm", "-r", "update", "cross-spawn"]])

    def test_moved_transitive_is_applied(self):
        for fixture in ("pnpm10_ls_transitive_moved.json", "pnpm12_ls_transitive_moved.json"):
            with self.subTest(fixture=fixture):
                self.ls_stdout = (FIX / fixture).read_text()
                res = node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
                self.assertEqual(res["applied"], ["ms@2.1.3", "cross-spawn@7.1.0"])
                self.assertEqual(res["notApplied"], [])

    def test_unmoved_transitive_is_not_applied(self):
        """The tmi-ux case: the lockfile kept cross-spawn 7.0.6, so the fix did not land."""
        self.ls_stdout = (FIX / "pnpm10_ls_transitive_stale.json").read_text()
        res = node.handle("apply", ["ms@2.1.3", "cross-spawn@7.1.0"])
        self.assertEqual(res["applied"], ["ms@2.1.3"])
        self.assertEqual(
            res["notApplied"], [{"spec": "cross-spawn@7.1.0", "installed": ["7.0.6"], "reason": "below target"}]
        )
        self.assertNotIn("error", res)

    def test_absent_package_is_not_applied(self):
        res = node.handle("apply", ["left-pad@1.3.0"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["notApplied"], [{"spec": "left-pad@1.3.0", "installed": [], "reason": "not installed"}])

    def test_unreadable_listing_applies_nothing_versioned(self):
        self.ls_stdout = "ERR_PNPM_SOMETHING"
        res = node.handle("apply", ["cross-spawn@7.1.0", "ms"])
        self.assertEqual(res["applied"], ["ms"])
        self.assertEqual(
            res["notApplied"],
            [{"spec": "cross-spawn@7.1.0", "installed": [], "reason": "installed versions unreadable"}],
        )

    def test_bare_names_skip_the_readback(self):
        res = node.handle("apply", ["ms", "cross-spawn"])
        self.assertEqual(res["applied"], ["ms", "cross-spawn"])
        self.assertFalse(any("ls" in c for c in self.calls))


class TestPnpmMetadataCache(unittest.TestCase):
    """Issue #87: cache-clear must remove pnpm's registry metadata cache."""

    def _cache(self, tmp):
        cache = Path(tmp) / "pnpm"
        for name in ("metadata-v1.3", "metadata-full-v1.3", "store"):
            (cache / name / "registry.npmjs.org").mkdir(parents=True)
            (cache / name / "registry.npmjs.org" / "marked.json").write_text("{}")
        return cache

    def test_clear_removes_metadata_dirs_only(self):
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            removed = node.clear_pnpm_metadata(cache)
            self.assertEqual(sorted(removed), ["metadata-full-v1.3", "metadata-v1.3"])
            self.assertFalse((cache / "metadata-v1.3").exists())
            self.assertFalse((cache / "metadata-full-v1.3").exists())
            self.assertTrue((cache / "store" / "registry.npmjs.org" / "marked.json").exists())

    def test_clear_ignores_metadata_named_file(self):
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            (cache / "metadata-note.txt").write_text("keep")
            node.clear_pnpm_metadata(cache)
            self.assertTrue((cache / "metadata-note.txt").exists())

    def test_clear_does_not_follow_symlink(self):
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "f").write_text("keep")
            (cache / "metadata-evil").symlink_to(outside, target_is_directory=True)
            node.clear_pnpm_metadata(cache)
            self.assertTrue((outside / "f").exists())

    def test_clear_missing_cache_dir_is_noop(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(node.clear_pnpm_metadata(Path(tmp) / "nope"), [])

    def test_clear_rejects_bad_paths(self):
        for bad in (None, "", Path(""), Path("relative/pnpm"), Path("/")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                node.clear_pnpm_metadata(bad)

    def test_default_dir_linux_xdg_and_home(self):
        self.assertEqual(node.pnpm_cache_dir({"XDG_CACHE_HOME": "/x"}, "linux", Path("/h")), Path("/x/pnpm"))
        self.assertEqual(node.pnpm_cache_dir({}, "linux", Path("/h")), Path("/h/.cache/pnpm"))

    def test_default_dir_macos(self):
        self.assertEqual(node.pnpm_cache_dir({}, "darwin", Path("/h")), Path("/h/Library/Caches/pnpm"))

    def test_handle_cache_clear_clears_metadata_and_runs_clis(self):
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            with (
                mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/x"),
                mock.patch("bumplib.ecosystems.node._run") as run,
                mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": "pnpm"}),
                mock.patch("bumplib.ecosystems.node.pnpm_cache_dir", return_value=cache),
            ):
                out = node.handle("cache-clear", [])
            self.assertEqual(out, {"warnings": []})
            self.assertFalse((cache / "metadata-v1.3").exists())
            self.assertTrue((cache / "store").exists())
            cmds = [c.args[0] for c in run.call_args_list]
            self.assertIn(["pnpm", "store", "prune"], cmds)
            self.assertIn(["npm", "cache", "clean", "--force"], cmds)

    def test_handle_cache_clear_bad_dir_warns_and_deletes_nothing(self):
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            with (
                mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/x"),
                mock.patch("bumplib.ecosystems.node._run"),
                mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": "pnpm"}),
                mock.patch("bumplib.ecosystems.node.pnpm_cache_dir", return_value=Path("relative")),
            ):
                out = node.handle("cache-clear", [])
            self.assertEqual(len(out["warnings"]), 1)
            self.assertTrue((cache / "metadata-v1.3").exists())


class TestNodeFromASubdirectory(unittest.TestCase):
    def test_detect_covers_the_whole_repository(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            _write(root / "package.json", {"name": "mono"})
            (root / "packages" / "viewer").mkdir(parents=True)
            old = os.getcwd()
            os.chdir(root / "packages" / "viewer")
            try:
                self.assertTrue(node.handle("detect", [])["present"])
                self.assertEqual(Path.cwd().resolve(), root)
            finally:
                os.chdir(old)


class TestNodeProjects(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old)

    def test_detect_has_one_root_project_with_the_walked_workspaces(self):
        _write(self.root / "package.json", {"name": "mono"})
        _write(self.root / "packages" / "viewer" / "package.json", {"name": "viewer"})
        _write(self.root / "node_modules" / "x" / "package.json", {"name": "x"})
        self.assertEqual(node.handle("detect", [])["projects"], [{"dir": ".", "members": [".", "packages/viewer"]}])

    def test_single_package_root(self):
        _write(self.root / "package.json", {"name": "solo"})
        self.assertEqual(node.handle("detect", [])["projects"], [{"dir": ".", "members": ["."]}])

    def test_absent_node_has_no_projects(self):
        self.assertNotIn("projects", node.handle("detect", []))

    def test_other_projects_are_rejected_before_anything_runs(self):
        _write(self.root / "package.json", {"name": "mono"})
        with (
            mock.patch("bumplib.ecosystems.node._run") as run,
            mock.patch("bumplib.ecosystems.node._run_shell") as shell,
        ):
            for verb in ("apply", "validate"):
                for bad in ("packages/viewer", "..", "/tmp"):
                    with self.subTest(verb=verb, bad=bad), self.assertRaises(ValueError):
                        node.handle(verb, ["--project", bad, "eslint@10.8.0"])
            run.assert_not_called()
            shell.assert_not_called()

    def test_project_dot_is_accepted_and_is_not_a_spec(self):
        _write(self.root / "package.json", {"name": "mono", "devDependencies": {"eslint": "^10.3.0"}})
        (self.root / "package-lock.json").write_text("{}")
        with (
            mock.patch(
                "bumplib.ecosystems.node._run",
                side_effect=lambda args: mock.Mock(
                    returncode=0, stdout=_ls_json(_REACHED) if "ls" in args else "", stderr=""
                ),
            ) as run,
            mock.patch("bumplib.ecosystems.node.changed_files", return_value=[]),
        ):
            res = node.handle("apply", ["--project", ".", "eslint@10.8.0"])
        self.assertEqual(res["applied"], ["eslint@10.8.0"])
        self.assertIn(["npm", "update", "eslint"], [c.args[0] for c in run.call_args_list])


def _v7(stem):
    return (FIX / f"{stem}.json").read_text(), (FIX / f"{stem}.lock.json").read_text()


class TestNpmAuditV7(unittest.TestCase):
    EXPRESS = "npm_audit_v7_express_lodash"
    PARSER = "npm_audit_v7_cookie_parser"

    def _advs(self, stem):
        audit, lock = _v7(stem)
        return {a.package: a for a in node.parse_audit(audit, "npm", node.lock_versions(lock))}

    def _alone(self, adv):
        return cat.categorize([], [adv], [], {}, set())

    def test_each_package_gets_its_own_fix_and_installed_version(self):
        got = {n: (a.current, a.fixed) for n, a in self._advs(self.EXPRESS).items()}
        self.assertEqual(
            got,
            {
                "body-parser": ("1.19.0", "1.20.9"),
                "cookie": ("0.4.0", "0.7.0"),
                "express": ("4.17.1", "4.20.0"),
                "lodash": ("4.17.15", ""),
                "path-to-regexp": ("0.1.7", "0.1.13"),
                "qs": ("6.7.0", ""),
                "send": ("0.17.1", "0.19.0"),
                "serve-static": ("1.14.1", "1.16.0"),
            },
        )

    def test_a_fix_in_another_package_is_never_this_packages_fixed(self):
        advs = self._advs(self.EXPRESS)
        self.assertFalse([a for a in advs.values() if a.fixed == "4.22.3"])
        for n in ("qs", "cookie", "send", "body-parser", "path-to-regexp", "serve-static"):
            self.assertEqual(advs[n].meta["fixVia"], "express@4.22.3", n)
        for n in ("express", "lodash"):
            self.assertNotIn("fixVia", advs[n].meta, n)

    def test_fix_available_true_is_not_no_fix(self):
        advs = self._advs(self.EXPRESS)
        note = "fix exists above 4.17.23; npm audit does not name the version"
        self.assertEqual(advs["lodash"].meta["fixNote"], note)
        out = self._alone(advs["lodash"])
        self.assertEqual(len(out.needsPlan), 1)
        self.assertEqual(out.needsPlan[0]["reason"], note)
        self.assertIn("6.16.0", advs["qs"].meta["fixNote"])

    def test_a_transitive_package_with_an_exact_fix_is_a_security_fix(self):
        out = self._alone(self._advs(self.EXPRESS)["cookie"])
        self.assertEqual(len(out.securityFixes), 1)
        item = out.securityFixes[0]
        self.assertEqual((item["current"], item["latest"], item["bump"]), ("0.4.0", "0.7.0", "minor"))

    def test_a_package_vulnerable_only_through_a_dependency(self):
        advs = self._advs(self.PARSER)
        self.assertEqual((advs["cookie"].current, advs["cookie"].fixed), ("0.4.1", "0.7.0"))
        self.assertEqual(advs["cookie"].meta["fixVia"], "cookie-parser@1.4.7")
        self.assertEqual((advs["cookie-parser"].current, advs["cookie-parser"].fixed), ("1.4.6", "1.4.7"))
        self.assertEqual(advs["cookie-parser"].ids, [])
        audit, lock = _v7(self.PARSER)
        data = json.loads(audit)
        data["vulnerabilities"]["cookie-parser"]["fixAvailable"] = True
        out = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        self.assertNotIn("cookie-parser", [a.package for a in out])

    def test_without_a_lockfile_current_is_unknown_and_single_ranges_still_resolve(self):
        audit, _ = _v7(self.EXPRESS)
        advs = {a.package: a for a in node.parse_audit(audit, "npm", None)}
        self.assertEqual({a.current for a in advs.values()}, {""})
        self.assertEqual(advs["cookie"].fixed, "0.7.0")
        self.assertEqual(advs["send"].fixed, "0.19.0")

    def test_fix_available_false_with_no_bound_is_the_real_no_fix(self):
        audit, lock = _v7(self.PARSER)
        data = json.loads(audit)
        entry = data["vulnerabilities"]["cookie"]
        entry["fixAvailable"] = False
        entry["via"][0]["range"] = ">=0.1.0"
        data["vulnerabilities"] = {"cookie": entry}
        (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        self.assertEqual(adv.fixed, "")
        self.assertNotIn("fixNote", adv.meta)

    def test_fix_available_true_with_no_bound_says_a_fix_is_available(self):
        audit, lock = _v7(self.PARSER)
        data = json.loads(audit)
        entry = data["vulnerabilities"]["cookie"]
        entry["fixAvailable"] = True
        entry["via"][0]["range"] = ">=0.1.0"
        data["vulnerabilities"] = {"cookie": entry}
        (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        self.assertEqual(adv.meta["fixNote"], "fix available; npm audit does not name the version")

    def test_fix_available_other_than_true_or_an_object_is_absent(self):
        audit, lock = _v7(self.PARSER)
        for odd in ("yes", 1, [], None):
            data = json.loads(audit)
            entry = data["vulnerabilities"]["cookie"]
            entry["fixAvailable"] = odd
            entry["via"][0]["range"] = "<=0.7.0"
            data["vulnerabilities"] = {"cookie": entry}
            with self.subTest(odd=odd):
                (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
                self.assertEqual(adv.meta, {})  # no fix on offer: no "fix exists above" claim
                entry["via"][0]["range"] = ">=0.1.0"
                (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
                self.assertEqual(adv.meta, {})

    def test_fix_exists_above_is_claimed_only_when_npm_offers_a_fix(self):
        audit, lock = _v7(self.PARSER)
        want = "fix exists above 0.7.0; npm audit does not name the version"
        for offer, note in ((True, want), (False, None), ("absent", None)):
            data = json.loads(audit)
            entry = data["vulnerabilities"]["cookie"]
            if offer == "absent":
                entry.pop("fixAvailable", None)
            else:
                entry["fixAvailable"] = offer
            entry["via"][0]["range"] = "<=0.7.0"
            data["vulnerabilities"] = {"cookie": entry}
            with self.subTest(offer=offer):
                (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
                self.assertEqual(adv.fixed, "")
                self.assertEqual(adv.meta.get("fixNote"), note)
        data = json.loads(audit)
        entry = data["vulnerabilities"]["cookie"]
        entry["fixAvailable"] = False
        entry["via"][0]["range"] = "<=0.7.0"
        data["vulnerabilities"] = {"cookie": entry}
        (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        out = self._alone(adv)
        self.assertEqual(out.needsPlan[0]["reason"], "security advisory with no fixed version")

    def test_an_own_fix_not_above_the_installed_version_is_not_a_fix(self):
        # Constructed in the recorded npm v7 shape (no recording of a downgrade offer exists).
        lock = json.dumps({"packages": {"": {}, "node_modules/selfdown": {"version": "5.0.1"}}})
        installed = node.lock_versions(lock)
        own_range = {"name": "selfdown", "range": ">=2.0.0 <=5.0.1", "url": "https://example.test/GHSA-xxxx"}
        for label, via, offer in (
            ("own advisory, downgrade", [own_range], {"name": "selfdown", "version": "1.9.0"}),
            ("own advisory, same version", [own_range], {"name": "selfdown", "version": "5.0.1"}),
            (
                "own advisory, no upper bound",
                [{**own_range, "range": ">=2.0.0"}],
                {"name": "selfdown", "version": "1.9.0"},
            ),
            ("only through a dependency", ["nth-check"], {"name": "selfdown", "version": "0.0.0"}),
        ):
            data = {
                "vulnerabilities": {
                    "selfdown": {
                        "name": "selfdown",
                        "severity": "high",
                        "via": via,
                        "nodes": ["node_modules/selfdown"],
                        "fixAvailable": offer,
                        "range": ">=2.0.0",
                    }
                }
            }
            with self.subTest(label):
                (adv,) = node.parse_audit(json.dumps(data), "npm", installed)
                self.assertEqual(adv.fixed, "")
                self.assertEqual(
                    adv.meta["fixNote"],
                    f"npm audit offers selfdown@{offer['version']}, not above the installed 5.0.1",
                )
                out = self._alone(adv)
                self.assertEqual(out.skipped, [])
                self.assertEqual(len(out.needsPlan), 1)
                self.assertEqual(out.needsPlan[0]["reason"], adv.meta["fixNote"])

    def test_an_own_fix_above_the_installed_version_is_still_used(self):
        lock = json.dumps({"packages": {"": {}, "node_modules/selfup": {"version": "5.0.1"}}})
        data = {
            "vulnerabilities": {
                "selfup": {
                    "name": "selfup",
                    "severity": "high",
                    "via": [{"name": "selfup", "range": ">=2.0.0 <=5.0.1", "url": "u"}],
                    "nodes": ["node_modules/selfup"],
                    "fixAvailable": {"name": "selfup", "version": "5.0.2"},
                }
            }
        }
        (adv,) = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        self.assertEqual(adv.fixed, "5.0.2")
        self.assertNotIn("fixNote", adv.meta)

    def test_fix_via_needs_a_name_and_a_version(self):
        audit, lock = _v7(self.PARSER)
        for odd in ({"name": "x"}, {"version": "1.0.0"}, {"name": 5, "version": "1"}, {"name": "x", "version": ""}):
            data = json.loads(audit)
            data["vulnerabilities"]["cookie"]["fixAvailable"] = odd
            with self.subTest(odd=odd):
                advs = {a.package: a for a in node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))}
                self.assertNotIn("fixVia", advs["cookie"].meta)

    def test_a_package_with_no_advisory_of_its_own_and_a_fix_elsewhere_is_not_emitted(self):
        advs = self._advs(self.PARSER)
        audit, lock = _v7(self.PARSER)
        data = json.loads(audit)
        data["vulnerabilities"]["cookie-parser"]["fixAvailable"] = {"name": "other", "version": "9.9.9"}
        out = node.parse_audit(json.dumps(data), "npm", node.lock_versions(lock))
        self.assertNotIn("cookie-parser", [a.package for a in out])
        self.assertIn("cookie-parser", advs)


class TestRangeFix(unittest.TestCase):
    def test_cases(self):
        cases = [
            ("<4.17.21", "4.17.15", ("4.17.21", "")),
            (">=3.7.0 <4.17.19", "4.17.15", ("4.17.19", "")),
            (">=4.0.0 <=4.17.23", "4.17.15", ("", "4.17.23")),
            (">=5.0.0 <5.0.1", "4.17.1", ("", "")),
            ("<4.19.2 || >=5.0.0 <5.0.1", "4.17.1", ("4.19.2", "")),
            ("<4.19.2 || >=5.0.0 <5.0.1", "", ("", "")),
            ("<0.7.0", "", ("0.7.0", "")),
            ("1.0.1 - 1.4.6", "1.4.6", ("", "")),
            ("", "1.0.0", ("", "")),
            (">=1.0.0", "1.2.0", ("", "")),
            ("<5.0.0-beta.3", "4.17.1", ("5.0.0-beta.3", "")),
            ("<v1.2.3", "1.0.0", ("1.2.3", "")),
            (">=v1.0.0 <=v1.2.3", "1.0.0", ("", "1.2.3")),
        ]
        for rng, current, want in cases:
            with self.subTest(rng=rng, current=current):
                self.assertEqual(node.range_fix(rng, current), want)

    def test_a_non_string_range_is_unrecognized(self):
        for rng in (5, ["<1.0.0"], {"a": 1}, None):
            with self.subTest(rng=rng):
                self.assertEqual(node.range_fix(rng, "0.5.0"), ("", ""))
                self.assertEqual(node.range_fix(rng, ""), ("", ""))

    def test_an_unrecognized_token_makes_the_alternative_unrecognized(self):
        for rng in ("^1.0.0", "<1.x", ">= 1.0.0 <2.0.0", "<~1.0.0"):
            with self.subTest(rng=rng):
                self.assertEqual(node.range_fix(rng, "1.0.5"), ("", ""))


class TestLockVersions(unittest.TestCase):
    def test_recorded_lock(self):
        got = node.lock_versions((FIX / "npm_audit_v7_express_lodash.lock.json").read_text())
        self.assertEqual(got["node_modules/qs"], "6.7.0")
        self.assertNotIn("", got)

    def test_unreadable_shapes_give_nothing(self):
        for text in ('{"lockfileVersion": 1, "dependencies": {}}', "not json", "[]", '{"packages": []}'):
            with self.subTest(text=text):
                self.assertEqual(node.lock_versions(text), {})

    def test_entries_without_a_string_version_are_dropped(self):
        text = json.dumps(
            {
                "packages": {
                    "": {"version": "1.0.0"},
                    "node_modules/a": {},
                    "node_modules/b": {"version": 2},
                    "node_modules/c": {"version": "3.0.0"},
                }
            }
        )
        self.assertEqual(node.lock_versions(text), {"node_modules/c": "3.0.0"})


class TestNpmAuditVerbReadsTheLockfile(unittest.TestCase):
    def test_npm_audit_reads_the_lockfile(self):
        audit, lock = _v7("npm_audit_v7_express_lodash")
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            _write(root / "package.json", {"name": "fixture"})
            (root / "package-lock.json").write_text(lock)
            old = os.getcwd()
            os.chdir(root)
            try:
                with (
                    mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/npm"),
                    mock.patch(
                        "bumplib.ecosystems.node._run",
                        return_value=subprocess.CompletedProcess([], 1, audit, ""),
                    ),
                ):
                    advs = {a.package: a for a in node.handle("audit", [])}
                    self.assertEqual(advs["qs"].current, "6.7.0")
                    (root / "package-lock.json").unlink()
                    advs = {a.package: a for a in node.handle("audit", [])}
                    self.assertEqual(advs["qs"].current, "")
                    for bad in (b"\xff\xfe{", b"{not json"):
                        (root / "package-lock.json").write_bytes(bad)
                        advs = {a.package: a for a in node.handle("audit", [])}
                        self.assertEqual(advs["qs"].current, "")
            finally:
                os.chdir(old)


class TestNodeAuditFailure(unittest.TestCase):
    def _audit(self, mgr, stdout, stderr="", rc=1):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            _write(root / "package.json", {"name": "fixture"})
            if mgr == "pnpm":
                (root / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
            else:
                (root / "package-lock.json").write_text("{}")
            old = os.getcwd()
            os.chdir(root)
            try:
                with (
                    mock.patch("bumplib.ecosystems.node.shutil.which", return_value="/bin/x"),
                    mock.patch("bumplib.ecosystems.node.detect", return_value={"packageManager": mgr}),
                    mock.patch(
                        "bumplib.ecosystems.node._run",
                        return_value=subprocess.CompletedProcess([], rc, stdout, stderr),
                    ),
                ):
                    return node.handle("audit", [])
            finally:
                os.chdir(old)

    def test_npm_enolock_is_an_error(self):
        with self.assertRaises(RuntimeError) as cm:
            self._audit("npm", (FIX / "npm_audit_fail_enolock.json").read_text())
        for part in ("npm audit failed", "ENOLOCK", "(exit 1)"):
            self.assertIn(part, str(cm.exception))

    def test_the_tool_error_text_is_masked(self):
        doc = json.dumps({"error": {"code": "E401", "summary": "GET https://user:hunter2@host/pkg?token=abc failed"}})
        with self.assertRaises(RuntimeError) as cm:
            self._audit("npm", doc)
        self.assertNotIn("hunter2", str(cm.exception))
        self.assertNotIn("token=abc", str(cm.exception))
        self.assertIn("://***@host", str(cm.exception))

    def test_an_error_object_beside_empty_vulnerabilities_is_an_error(self):
        doc = json.dumps({"error": {"code": "EAUDIT", "summary": "bad"}, "vulnerabilities": {}})
        with self.assertRaises(RuntimeError) as cm:
            self._audit("npm", doc)
        self.assertIn("EAUDIT", str(cm.exception))

    def test_the_exit_format_has_no_dangling_colon(self):
        with self.assertRaises(RuntimeError) as cm:
            self._audit("npm", "", "", rc=2)
        self.assertTrue(str(cm.exception).endswith("(exit 2)"), str(cm.exception))

    def test_npm_endpoint_failure_is_an_error(self):
        with self.assertRaises(RuntimeError) as cm:
            self._audit("npm", (FIX / "npm_audit_fail_endpoint.json").read_text())
        self.assertIn("npm audit failed", str(cm.exception))
        self.assertIn("ECONNREFUSED", str(cm.exception))

    def test_pnpm_empty_stdout_is_an_error(self):
        err = (FIX / "pnpm_audit_fail_no_lockfile.stderr.txt").read_text()
        with self.assertRaises(RuntimeError) as cm:
            self._audit("pnpm", "", err)
        self.assertIn("pnpm audit failed", str(cm.exception))
        self.assertIn("ERR_PNPM_AUDIT_NO_LOCKFILE", str(cm.exception))

    def test_empty_stdout_with_exit_zero_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self._audit("npm", "", rc=0)

    def test_a_pnpm_project_with_no_dependencies_is_clean(self):
        out = self._audit("pnpm", (FIX / "pnpm_audit_empty_project.json").read_text(), rc=0)
        self.assertEqual(out, [])

    def test_an_audit_with_findings_still_parses_at_exit_one(self):
        audit, _ = _v7("npm_audit_v7_express_lodash")
        self.assertTrue(self._audit("npm", audit))
        self.assertTrue(self._audit("pnpm", (FIX / "pnpm_audit.json").read_text()))

    def test_parse_audit_rejects_documents_that_are_not_audits(self):
        for bad in ("", "   ", "[]", "{}", '{"metadata": {}}', "{not json", '"x"'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                node.parse_audit(bad, "npm")


if __name__ == "__main__":
    unittest.main()
