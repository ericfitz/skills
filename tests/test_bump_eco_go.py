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
from bumplib.ecosystems import go

BASE = Path(__file__).resolve().parents[1]
FIX = BASE / "tests" / "fixtures" / "bump"


class TestGoOutdated(unittest.TestCase):
    def test_parses_bracketed_updates_only(self):
        recs = go.parse_outdated((FIX / "go_list.txt").read_text())
        names = {r.name: r for r in recs}
        self.assertIn("github.com/gin-gonic/gin", names)
        self.assertEqual(names["github.com/gin-gonic/gin"].current, "v1.10.0")
        self.assertEqual(names["github.com/gin-gonic/gin"].latest, "v1.11.0")
        self.assertEqual(names["github.com/gin-gonic/gin"].bump, "minor")
        # up-to-date line must be excluded
        self.assertNotIn("golang.org/x/sys", names)

    def test_a_pseudo_version_update_is_a_patch_not_up_to_date(self):
        line = "golang.org/x/sys v0.0.0-20200116001909-b77594299b42 [v0.0.0-20220412211240-33da011f77ad]\n"
        [r] = go.parse_outdated(line, {"golang.org/x/sys": "indirect"})
        self.assertEqual(r.bump, "patch")
        out = cat.categorize([r], [], [], {}, set())
        [item] = out.safe
        self.assertEqual(item["reason"], "patch update")
        self.assertEqual(out.skipped, [])

    def test_replace_and_pinned(self):
        gomod = (
            "module x\nrequire (\n\tgithub.com/foo/bar v1.2.3 // pinned: compat\n)\n"
            "replace github.com/foo/bar => ./local\n"
        )
        self.assertIn("github.com/foo/bar", go.replace_targets(gomod))
        self.assertIn("github.com/foo/bar", go.pinned_names(gomod))

    def test_replace_targets_block_form_two_entries(self):
        gomod = (
            "module x\n"
            "replace (\n"
            "\tgithub.com/foo/bar => ./local\n"
            "\tgithub.com/baz/qux v1.0.0 => github.com/baz/qux v1.0.1\n"
            ")\n"
        )
        targets = go.replace_targets(gomod)
        self.assertEqual({"github.com/foo/bar", "github.com/baz/qux"}, targets)
        self.assertNotIn("(", targets)

    def test_replace_targets_single_line(self):
        gomod = "module x\nreplace github.com/foo/bar => ./local\n"
        targets = go.replace_targets(gomod)
        self.assertEqual({"github.com/foo/bar"}, targets)
        self.assertNotIn("(", targets)

    def test_pinned_names_single_line_require(self):
        gomod = "module x\nrequire github.com/foo/bar v1.2.3 // pinned: compat\n"
        names = go.pinned_names(gomod)
        self.assertIn("github.com/foo/bar", names)
        self.assertNotIn("require", names)

    def test_pinned_names_block_form_require(self):
        gomod = "module x\nrequire (\n\tgithub.com/foo/bar v1.2.3 // pinned: compat\n\tgithub.com/other/pkg v2.0.0\n)\n"
        names = go.pinned_names(gomod)
        self.assertIn("github.com/foo/bar", names)
        self.assertNotIn("github.com/other/pkg", names)
        self.assertNotIn("require", names)

    def test_required_filters_graph_only_modules_and_labels_kind(self):
        gomod = (
            "module x\nrequire github.com/gin-gonic/gin v1.10.0\nrequire (\n\tgolang.org/x/sys v0.21.0 // indirect\n)\n"
        )
        required = go.required_modules(gomod)
        self.assertEqual({"github.com/gin-gonic/gin": "direct", "golang.org/x/sys": "indirect"}, required)
        text = (
            "github.com/gin-gonic/gin v1.10.0 [v1.11.0]\n"
            "golang.org/x/sys v0.21.0 [v0.22.0]\n"
            "github.com/graph/only v1.0.0 [v1.1.0]\n"
        )
        recs = {r.name: r for r in go.parse_outdated(text, required)}
        self.assertEqual({"github.com/gin-gonic/gin", "golang.org/x/sys"}, set(recs))
        self.assertEqual(recs["github.com/gin-gonic/gin"].kind, "direct")
        self.assertEqual(recs["golang.org/x/sys"].kind, "indirect")

    def test_workspace_gomods_reads_go_work_use_dirs(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "go.mod").write_text("module x\n")
            (root / "svc").mkdir()
            (root / "svc" / "go.mod").write_text("module svc\n")
            (root / "go.work").write_text("go 1.22\nuse (\n\t.\n\t./svc\n\t./missing\n)\n")
            mods = go._workspace_gomods(root)
            self.assertEqual([root / "go.mod", root / "go.mod", root / "svc" / "go.mod"], mods)


NO_FIX_REASON = "security advisory with no fixed version"
GIN = "github.com/gin-gonic/gin"


def _cat(advs):
    return cat.categorize([], advs, [], {}, set())


def _names(items):
    return sorted(i["name"] for i in items)


def _fx(name):
    return go.parse_vuln((FIX / name).read_text())


class TestGoParseVuln(unittest.TestCase):
    def test_catalog_records_without_a_finding_are_not_advisories(self):
        # Trimmed from a real run: 11 `osv` records, no `finding`.
        advs = _fx("govulncheck_osv_only_no_findings.json")
        self.assertEqual(advs, [])
        out = _cat(advs)
        self.assertEqual(out.needsPlan, [])
        self.assertEqual(out.securityFixes, [])

    def test_a_finding_supplies_module_current_and_fixed(self):
        advs = _fx("govulncheck_findings_gin.json")
        got = {(a.package, a.ids[0]): (a.current, a.fixed) for a in advs}
        self.assertEqual(
            got,
            {
                (GIN, "GO-2021-0052"): ("v1.6.3", "v1.7.7"),
                (GIN, "GO-2023-1737"): ("v1.6.3", "v1.9.1"),
                ("golang.org/x/sys", "GO-2022-0493"): (
                    "v0.0.0-20200116001909-b77594299b42",
                    "v0.0.0-20220412211240-33da011f77ad",
                ),
                ("golang.org/x/sys", "GO-2026-5024"): ("v0.0.0-20200116001909-b77594299b42", "v0.44.0"),
            },
        )
        for a in advs:
            self.assertEqual((a.source, a.ecosystem), ("govulncheck", "go"))
            self.assertTrue(a.summary)

    def test_real_findings_are_security_fixes(self):
        out = _cat(_fx("govulncheck_findings_gin.json"))
        self.assertEqual([i for i in out.needsPlan if i["reason"] == NO_FIX_REASON], [])
        self.assertEqual(_names(out.securityFixes), [GIN, "golang.org/x/sys"])
        gin = next(i for i in out.securityFixes if i["name"] == GIN)
        self.assertEqual((gin["current"], gin["latest"], gin["bump"]), ("v1.6.3", "v1.9.1", "minor"))
        self.assertEqual(gin["advisory"]["ids"], ["GO-2021-0052", "GO-2023-1737"])

    def test_a_finding_without_a_fixed_version_is_the_no_fix_plan(self):
        advs = _fx("govulncheck_finding_no_fix.json")
        self.assertEqual(
            [(a.package, a.current, a.fixed, a.ids) for a in advs],
            [("gopkg.in/square/go-jose.v2", "v2.6.0", "", ["GO-2024-2631"])],
        )
        out = _cat(advs)
        self.assertEqual(
            [(i["name"], i["reason"]) for i in out.needsPlan], [("gopkg.in/square/go-jose.v2", NO_FIX_REASON)]
        )

    def test_a_stdlib_finding_is_planned_never_applied(self):
        advs = _fx("govulncheck_findings_stdlib.json")
        self.assertEqual({a.package for a in advs}, {"stdlib"})
        self.assertEqual({a.current for a in advs}, {"v1.26.4"})
        for a in advs:
            self.assertTrue(a.meta["needsPlan"].startswith("Go toolchain advisory"))
        out = _cat(advs)
        self.assertEqual(out.securityFixes, [])
        self.assertEqual(out.safe, [])
        self.assertEqual(len(out.needsPlan), 1)
        item = out.needsPlan[0]
        self.assertEqual((item["current"], item["latest"]), ("v1.26.4", "v1.26.6"))
        self.assertEqual(
            item["reason"],
            "Go toolchain advisory; raise the go or toolchain directive (v1.26.4 -> v1.26.6)",
        )

    def test_a_pseudo_version_fix_is_not_reported_as_already_fixed(self):
        advs = [a for a in _fx("govulncheck_findings_gin.json") if a.ids == ["GO-2022-0493"]]
        self.assertEqual(len(advs), 1)
        out = _cat(advs)
        self.assertEqual(out.skipped, [])
        self.assertEqual(_names(out.needsPlan), ["golang.org/x/sys"])
        self.assertTrue(out.needsPlan[0]["reason"].startswith("cannot order"))

    def test_level_is_the_highest_reported_for_the_module(self):
        for a in _fx("govulncheck_findings_gin.json"):
            self.assertEqual(a.meta["level"], "symbol" if a.package == GIN else "package")
        for a in _fx("govulncheck_findings_stdlib.json"):
            self.assertEqual(a.meta["level"], "symbol")

    def test_a_module_level_finding_takes_the_modules_highest_level(self):
        def msg(osv, trace):
            return json.dumps({"finding": {"osv": osv, "fixed_version": "v2", "trace": [trace]}})

        text = "\n".join(
            [
                msg("GO-A", {"module": "m", "version": "v1"}),
                msg("GO-B", {"module": "m", "version": "v1", "package": "m/p", "function": "F"}),
            ]
        )
        self.assertEqual([a.meta["level"] for a in go.parse_vuln(text)], ["symbol", "symbol"])
        text = msg("GO-C", {"module": "n", "version": "v1", "package": "n/p"})
        self.assertEqual(go.parse_vuln(text)[0].meta["level"], "package")
        text = msg("GO-D", {"module": "o", "version": "v1"})
        self.assertEqual(go.parse_vuln(text)[0].meta["level"], "module")

    def test_a_finding_before_its_osv_record_still_joins(self):
        text = (FIX / "govulncheck_finding_no_fix.json").read_text()
        objs = list(go._json_stream(text))
        base = go.parse_vuln(text)
        self.assertTrue(base[0].summary)
        rev = "\n".join(json.dumps(o) for o in reversed(objs))
        self.assertEqual(go.parse_vuln(rev), base)
        no_osv = "\n".join(json.dumps(o) for o in objs if "osv" not in o)
        got = go.parse_vuln(no_osv)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].summary, "")

    def test_a_finding_without_a_module_is_an_error(self):
        for text in ('{"finding": {"osv": "GO-1", "trace": [{}]}}', '{"finding": {"osv": "GO-1"}}'):
            with self.assertRaisesRegex(ValueError, "GO-1"):
                go.parse_vuln(text)

    def test_a_null_fixed_version_is_an_empty_string(self):
        # Constructed: no recording has a null fixed_version.
        text = json.dumps(
            {"finding": {"osv": "GO-3", "fixed_version": None, "trace": [{"module": "m", "version": "v1"}]}}
        )
        self.assertEqual(go.parse_vuln(text)[0].fixed, "")

    def test_a_finding_that_is_not_an_object_is_an_error(self):
        # Constructed: malformed streams.
        for text in ('{"finding": []}', '{"finding": null}', '{"finding": "GO-1"}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "not an object"):
                go.parse_vuln(text)

    def test_a_finding_osv_that_is_not_a_string_is_an_error(self):
        for text in ('{"finding": {"osv": ["GO-1"], "trace": [{"module": "m"}]}}', '{"finding": {"osv": 7}}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "osv id is not a string"):
                go.parse_vuln(text)

    def test_a_finding_without_an_osv_id_is_an_error(self):
        for text in (
            '{"finding": {"trace": [{"module": "m"}]}}',
            '{"finding": {"osv": "", "trace": [{"module": "m"}]}}',
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, r"\(no id\)"):
                go.parse_vuln(text)

    def test_toolchain_module_is_routed_like_stdlib(self):
        # Hand-written: no recording has a toolchain finding.
        text = json.dumps(
            {
                "finding": {
                    "osv": "GO-2",
                    "fixed_version": "v1.26.6",
                    "trace": [{"module": "toolchain", "version": "v1.26.4"}],
                }
            }
        )
        self.assertTrue(go.parse_vuln(text)[0].meta["needsPlan"])

    def test_audit_returns_empty_when_govulncheck_missing(self):
        err = io.StringIO()
        with mock.patch.object(go.shutil, "which", return_value=None), contextlib.redirect_stderr(err):
            self.assertEqual(go.handle("audit", []), [])
        self.assertIn("warning: govulncheck not found; go audit skipped", err.getvalue())


class TestGoOutdatedFailure(unittest.TestCase):
    def test_failed_list_warns_and_returns_empty(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@proxy.example/x failed")
        with (
            mock.patch("bumplib.ecosystems.go._run", return_value=failed),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(go.handle("outdated", []), [])
        self.assertIn("warning: `go list -m -u all` failed", err.getvalue())
        self.assertNotIn("pw@", err.getvalue())


class TestGoOutdatedVendored(unittest.TestCase):
    def test_the_upgrade_listing_bypasses_the_vendor_directory(self):
        # Recorded: a vendored module fails a plain `go list -m -u all` with "can't determine
        # available upgrades using the vendor directory (Use -mod=mod or -mod=readonly ...)".
        calls = []

        def fake(cmd):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="example.com/m\nexample.com/dep v1.0.0 [v1.1.0]\n", stderr="")

        with mock.patch("bumplib.ecosystems.go._run", side_effect=fake):
            go.handle("outdated", [])
        self.assertEqual(calls[0], ["go", "list", "-mod=readonly", "-m", "-u", "all"])


class _ApplyBase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        (self.root / "go.mod").write_text("module x\n")
        self.calls = []
        self.fail_on = None
        self.list_stdout = '{"Path": "github.com/foo/bar", "Version": "v1.2.3"}\n'
        self.enterContext(mock.patch("bumplib.ecosystems.go.Path", side_effect=self._path))
        self.enterContext(mock.patch("bumplib.ecosystems.go._run", side_effect=self._record))
        self.enterContext(
            mock.patch(
                "bumplib.ecosystems.go.changed_files", side_effect=lambda cands, cwd=None, context="": list(cands)
            )
        )

    def _path(self, p):
        return self.root if str(p) == "." else Path(p)

    def _record(self, args):
        args = list(args)
        self.calls.append(args)
        if self.fail_on and self.fail_on in args:
            return mock.Mock(returncode=1, stdout="", stderr="invalid version: unknown revision")
        if args[:2] == ["go", "list"]:
            return mock.Mock(returncode=0, stdout=self.list_stdout, stderr="")
        return mock.Mock(returncode=0, stdout="", stderr="")


class TestApplyReportsFailure(_ApplyBase):
    """apply must surface a failed go command, never report success (#32)."""

    def test_failed_step_and_validate_tails_mask_a_url_credential(self):
        leak = mock.Mock(returncode=1, stdout="", stderr="fetch https://user:pw@proxy.example/x failed")
        with mock.patch("bumplib.ecosystems.go._run", return_value=leak):
            res = go.handle("apply", ["github.com/foo/bar@v9.9.9"])
        with mock.patch("bumplib.ecosystems.go._run_shell", return_value=leak):
            val = go.handle("validate", [])
        for text in (res["error"], val["build_output"]):
            self.assertIn("://***@proxy.example", text)
            self.assertNotIn("pw@", text)

    def test_go_get_failure_surfaces_error(self):
        self.fail_on = "get"
        res = go.handle("apply", ["github.com/foo/bar@v9.9.9"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["filesModified"], ["go.mod", "go.sum"])  # the stub echoes the candidates
        self.assertIn("unknown revision", res["error"])
        self.assertFalse(any("tidy" in c for c in self.calls))

    def test_error_names_the_files_the_failed_step_left_changed(self):
        self.fail_on = "tidy"
        with mock.patch("bumplib.ecosystems.go.changed_files", return_value=["go.mod"]) as cf:
            res = go.handle("apply", ["github.com/foo/bar@v1.2.3"])
        self.assertEqual(res["applied"], [])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], ["go.mod"])
        self.assertEqual(cf.call_args.args[0], ["go.mod", "go.sum"])

    def test_error_on_a_clean_tree_lists_nothing(self):
        self.fail_on = "get"
        with mock.patch("bumplib.ecosystems.go.changed_files", return_value=[]):
            res = go.handle("apply", ["github.com/foo/bar@v9.9.9"])
        self.assertIn("error", res)
        self.assertEqual(res["filesModified"], [])

    def test_error_in_a_vendored_module_considers_vendor(self):
        (self.root / "vendor").mkdir()
        (self.root / "vendor" / "modules.txt").write_text("")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=self.root))
        self.fail_on = "vendor"
        with mock.patch("bumplib.ecosystems.go.changed_files", return_value=["vendor/"]) as cf:
            res = go.handle("apply", ["github.com/foo/bar@v1.2.3"])
        self.assertEqual(res["filesModified"], ["vendor/"])
        self.assertEqual(cf.call_args.args[0], ["go.mod", "go.sum", "vendor/"])

    def test_error_return_has_no_notapplied(self):
        self.fail_on = "get"
        res = go.handle("apply", ["github.com/foo/bar@v9.9.9"])
        self.assertIn("error", res)
        self.assertNotIn("notApplied", res)

    def test_go_mod_tidy_failure_surfaces_error(self):
        self.fail_on = "tidy"
        res = go.handle("apply", ["github.com/foo/bar@v1.2.3"])
        self.assertIn("error", res)
        self.assertEqual(res["applied"], [])

    def test_success_reports_git_verified_files(self):
        res = go.handle("apply", ["github.com/foo/bar@v1.2.3"])
        self.assertEqual(res["applied"], ["github.com/foo/bar@v1.2.3"])
        self.assertEqual(res["notApplied"], [])
        self.assertEqual(res["filesModified"], ["go.mod", "go.sum"])
        self.assertNotIn("error", res)


def _stream(*recs):
    return "".join(json.dumps(r, indent=1) + "\n" for r in recs)


NET = "golang.org/x/net@v0.20.0"
TEXT = "golang.org/x/text@v0.13.0"
WORKSPACE_CANDIDATES = ["go.mod", "go.sum", "go.work", "go.work.sum", "mod/a/go.mod", "mod/a/go.sum"]


class TestApplyReadsBack(_ApplyBase):
    def _apply(self, specs, *recs, stdout=None):
        self.list_stdout = _stream(*recs) if stdout is None else stdout
        return go.handle("apply", specs)

    def test_a_spec_another_go_get_downgraded_is_not_applied(self):
        res = self._apply(
            [NET, TEXT],
            {"Path": "golang.org/x/net", "Version": "v0.17.0"},
            {"Path": "golang.org/x/text", "Version": "v0.13.0"},
        )
        self.assertEqual(res["applied"], [TEXT])
        self.assertEqual(res["notApplied"], [{"spec": NET, "installed": ["v0.17.0"], "reason": "below target"}])

    def test_a_version_above_the_target_is_applied(self):
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.14.0"})
        self.assertEqual(res["applied"], [TEXT])
        self.assertEqual(res["notApplied"], [])

    def test_a_replaced_module_is_not_applied(self):
        res = self._apply(
            [TEXT],
            {"Path": "golang.org/x/text", "Version": "v0.14.0", "Replace": {"Path": "x", "Version": "v0.12.0"}},
        )
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["notApplied"], [{"spec": TEXT, "installed": ["v0.12.0"], "reason": "replaced"}])
        res = self._apply(
            [TEXT], {"Path": "golang.org/x/text", "Version": "v0.14.0", "Replace": {"Path": "../local/text"}}
        )
        self.assertEqual(res["notApplied"], [{"spec": TEXT, "installed": ["../local/text"], "reason": "replaced"}])

    def test_a_replace_with_neither_version_nor_path_is_replaced(self):
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v1.0.0", "Replace": {"Dir": "../x"}})
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["notApplied"], [{"spec": TEXT, "installed": [""], "reason": "replaced"}])

    def test_an_error_record_or_a_missing_record_is_not_installed(self):
        res = self._apply(
            [NET, TEXT],
            {"Path": "golang.org/x/net", "Error": {"Err": "not a known dependency"}},
        )
        self.assertEqual(res["applied"], [])
        self.assertEqual(
            res["notApplied"],
            [
                {"spec": NET, "installed": [], "reason": "not installed"},
                {"spec": TEXT, "installed": [], "reason": "not installed"},
            ],
        )

    def test_unreadable_output_is_not_applied(self):
        for out in ("", "not json"):
            with self.subTest(out=out):
                res = self._apply([NET, TEXT], stdout=out)
                self.assertEqual(res["applied"], [])
                self.assertEqual(
                    res["notApplied"],
                    [{"spec": s, "installed": [], "reason": "installed versions unreadable"} for s in (NET, TEXT)],
                )

    def test_an_unparseable_version_is_unreadable(self):
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "latest"})
        self.assertEqual(
            res["notApplied"], [{"spec": TEXT, "installed": ["latest"], "reason": "installed versions unreadable"}]
        )

    def test_readback_runs_once_after_the_last_step(self):
        (self.root / "go.work").write_text("go 1.22\n")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=self.root))
        self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        lists = [c for c in self.calls if c[:2] == ["go", "list"]]
        self.assertEqual(len(lists), 1)
        self.assertEqual(self.calls[-1], lists[0])
        self.assertIn("-mod=readonly", lists[0])
        self.assertIn("golang.org/x/text", lists[0])
        self.assertEqual(self.calls[-3:-1], [["go", "mod", "tidy"], ["go", "work", "sync"]])

    def _vendored(self, workspace=False):
        (self.root / "vendor").mkdir()
        (self.root / "vendor" / "modules.txt").write_text("# x\n")
        if workspace:
            (self.root / "go.work").write_text("go 1.22\n")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=self.root))

    def _vendored_root_only(self):
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=self.root))

    def test_a_vendored_module_is_revendored(self):
        self._vendored()
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        self.assertEqual(
            [c for c in self.calls if c[:2] != ["go", "list"]],
            [["go", "get", TEXT], ["go", "mod", "tidy"], ["go", "mod", "vendor"]],
        )
        self.assertEqual(self.calls[-1][:2], ["go", "list"])
        self.assertEqual(res["filesModified"], ["go.mod", "go.sum", "vendor/"])

    def test_a_vendored_workspace_uses_go_work_vendor(self):
        self._vendored(workspace=True)
        self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        self.assertEqual(
            [c for c in self.calls if c[:2] != ["go", "list"]],
            [["go", "get", TEXT], ["go", "mod", "tidy"], ["go", "work", "sync"], ["go", "work", "vendor"]],
        )

    def test_no_vendor_directory_no_vendor_step(self):
        self._vendored_root_only()
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        self.assertFalse(any("vendor" in c for c in self.calls))
        self.assertEqual(res["filesModified"], ["go.mod", "go.sum"])

    def test_a_vendor_directory_without_modules_txt_is_not_vendored(self):
        (self.root / "vendor").mkdir()
        self._vendored_root_only()
        self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        self.assertFalse(any("vendor" in c for c in self.calls))

    def test_a_failed_vendor_step_is_an_error_result(self):
        self._vendored()
        self.fail_on = "vendor"
        res = self._apply([TEXT], {"Path": "golang.org/x/text", "Version": "v0.13.0"})
        self.assertTrue(res["error"].startswith("go mod vendor: "), res["error"])
        self.assertEqual(res["applied"], [])

    def _workspace_with_member(self):
        (self.root / "go.work").write_text("go 1.22\n\nuse (\n\t.\n\t./mod/a\n)\n")
        (self.root / "go.mod").write_text("module root\n")
        (self.root / "mod" / "a").mkdir(parents=True)
        (self.root / "mod" / "a" / "go.mod").write_text("module a\n")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=self.root))

    def test_workspace_candidates_include_go_work_and_each_member_on_success(self):
        self._workspace_with_member()
        with mock.patch(
            "bumplib.ecosystems.go.changed_files", side_effect=lambda c, cwd=None, context="": list(c)
        ) as cf:
            go.handle("apply", [TEXT])
        self.assertEqual(cf.call_args.args[0], WORKSPACE_CANDIDATES)

    def test_workspace_candidates_include_go_work_and_each_member_on_error(self):
        self._workspace_with_member()
        self.fail_on = "sync"
        with mock.patch(
            "bumplib.ecosystems.go.changed_files", side_effect=lambda c, cwd=None, context="": list(c)
        ) as cf:
            res = go.handle("apply", [TEXT])
        self.assertIn("error", res)
        self.assertEqual(cf.call_args.args[0], WORKSPACE_CANDIDATES)
        self.assertEqual(res["filesModified"], WORKSPACE_CANDIDATES)

    def test_a_workspace_member_outside_the_repo_is_not_a_candidate(self):
        import subprocess

        outer = self.root / "outer"
        repo = outer / "repo"
        (outer / "outside").mkdir(parents=True)
        (outer / "outside" / "go.mod").write_text("module outside\n")
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        (repo / "go.work").write_text("go 1.22\n\nuse (\n\t.\n\t../outside\n)\n")
        (repo / "go.mod").write_text("module root\n")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=repo))
        with mock.patch(
            "bumplib.ecosystems.go.changed_files", side_effect=lambda c, cwd=None, context="": list(c)
        ) as cf:
            go.handle("apply", [TEXT])
        self.assertEqual(cf.call_args.args[0], ["go.mod", "go.sum", "go.work", "go.work.sum"])

    def test_a_dropped_workspace_member_is_warned_about(self):
        import subprocess

        outer = self.root / "outer"
        repo = outer / "repo"
        (outer / "outside").mkdir(parents=True)
        (outer / "outside" / "go.mod").write_text("module outside\n")
        (repo / "sub").mkdir(parents=True)
        (repo / "sub" / "go.mod").write_text("module sub\n")
        for d in (repo, repo / "sub"):  # `sub` is a nested repository, as a submodule is
            subprocess.run(["git", "init", "-q"], cwd=d, check=True, capture_output=True)
        (repo / "go.work").write_text("go 1.22\n\nuse (\n\t.\n\t../outside\n\t./sub\n)\n")
        (repo / "go.mod").write_text("module root\n")
        self.enterContext(mock.patch("bumplib.ecosystems.go.proj.enter_root", return_value=repo))
        err = io.StringIO()
        with (
            mock.patch(
                "bumplib.ecosystems.go.changed_files", side_effect=lambda c, cwd=None, context="": list(c)
            ) as cf,
            contextlib.redirect_stderr(err),
        ):
            go.handle("apply", [TEXT])
        self.assertEqual(cf.call_args.args[0], ["go.mod", "go.sum", "go.work", "go.work.sum"])
        self.assertIn("go.work member ../outside is outside the repository", err.getvalue())
        self.assertIn("go.work member sub is in a submodule or nested repository", err.getvalue())

    def test_a_failed_go_work_vendor_is_an_error_result_listing_its_files(self):
        self._vendored(workspace=True)
        self.fail_on = "vendor"
        with mock.patch("bumplib.ecosystems.go.changed_files", return_value=["vendor/"]) as cf:
            res = go.handle("apply", [TEXT])
        self.assertTrue(res["error"].startswith("go work vendor: "), res["error"])
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["filesModified"], ["vendor/"])
        self.assertEqual(cf.call_args.args[0], ["go.mod", "go.sum", "go.work", "go.work.sum", "vendor/"])

    def test_a_bare_module_path_stays_applied(self):
        res = self._apply(["golang.org/x/text"], stdout="")
        self.assertEqual(res["applied"], ["golang.org/x/text"])
        self.assertEqual(res["notApplied"], [])
        self.assertFalse(any(c[:2] == ["go", "list"] for c in self.calls))


class TestVersionKey(unittest.TestCase):
    def test_precedence(self):
        key = go.version_key
        self.assertGreater(key("v0.14.0"), key("v0.13.0"))
        self.assertGreater(key("v1.2.3"), key("v1.2.3-rc.1"))
        self.assertGreater(key("v1.2.3-rc.10"), key("v1.2.3-rc.9"))
        self.assertLess(key("v0.0.0-20240101000000-abcdef123456"), key("v0.0.0-20240201000000-abcdef123456"))
        self.assertEqual(key("v2.0.0+incompatible"), key("v2.0.0"))

    def test_rejects_non_semver(self):
        for bad in ("latest", "", "1.2.3", "v1.2", "v1.2.3.4", "vx.y.z"):
            with self.subTest(bad=bad):
                self.assertIsNone(go.version_key(bad))


class _InTempDir(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old)

    def _write(self, rel, text=""):
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_text(text)


class TestGoFromASubdirectory(_InTempDir):
    def test_detect_covers_the_whole_repository(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self._write("go.mod", "module x\n")
        (self.root / "cmd" / "tool").mkdir(parents=True)
        os.chdir(self.root / "cmd" / "tool")
        self.assertTrue(go.handle("detect", [])["present"])
        self.assertEqual(Path.cwd().resolve(), self.root)


class TestGoProjects(_InTempDir):
    def test_detect_reports_one_root_project(self):
        self._write("go.mod", "module x\n")
        self.assertEqual(go.handle("detect", [])["projects"], [{"dir": ".", "members": ["."]}])

    def test_workspace_use_dirs_are_members(self):
        self._write("go.mod", "module x\n")
        self._write("go.work", "go 1.22\nuse (\n\t./svc\n\t./lib/util\n)\n")
        self._write("svc/go.mod", "module y\n")
        self._write("lib/util/go.mod", "module z\n")
        self.assertEqual(go.handle("detect", [])["projects"], [{"dir": ".", "members": [".", "svc", "lib/util"]}])

    def test_absent_go_has_no_projects(self):
        self.assertNotIn("projects", go.handle("detect", []))

    def test_other_projects_are_rejected_before_anything_runs(self):
        self._write("go.mod", "module x\n")
        with mock.patch("bumplib.ecosystems.go._run") as run, mock.patch("bumplib.ecosystems.go._run_shell") as shell:
            for verb in ("apply", "validate"):
                for bad in ("svc", "..", "/tmp"):
                    with self.subTest(verb=verb, bad=bad), self.assertRaises(ValueError):
                        go.handle(verb, ["--project", bad, "github.com/foo/bar@v1.2.3"])
            run.assert_not_called()
            shell.assert_not_called()

    def test_project_dot_is_accepted_and_is_not_a_spec(self):
        self._write("go.mod", "module x\n")
        with (
            mock.patch(
                "bumplib.ecosystems.go._run",
                return_value=mock.Mock(
                    returncode=0, stdout='{"Path": "github.com/foo/bar", "Version": "v1.2.3"}', stderr=""
                ),
            ) as run,
            mock.patch("bumplib.ecosystems.go.changed_files", return_value=["go.mod"]),
        ):
            res = go.handle("apply", ["github.com/foo/bar@v1.2.3", "--project", "."])
        self.assertEqual(res["applied"], ["github.com/foo/bar@v1.2.3"])
        self.assertEqual(run.call_args_list[0].args[0], ["go", "get", "github.com/foo/bar@v1.2.3"])


class TestGoRenames(unittest.TestCase):
    def test_parse_list_stream_maps_specs_to_gomod_and_drops_errors(self):
        got = go.parse_list_stream((FIX / "go_list_json_stream.txt").read_text())
        self.assertEqual(set(got), {"github.com/google/cel-go@v0.32.0", "github.com/ThalesGroup/crypto11@v1.6.8"})
        self.assertTrue(got["github.com/google/cel-go@v0.32.0"].endswith("v0.32.0.mod"))

    def test_parse_list_stream_of_nothing_is_empty_and_garbage_is_an_error(self):
        self.assertEqual(go.parse_list_stream(""), {})
        with self.assertRaisesRegex(ValueError, "go list output"):
            go.parse_list_stream("not json")

    def test_a_cut_go_list_stream_is_an_error(self):
        text = (FIX / "go_list_json_stream.txt").read_text()
        cut = text[: text.index("{", 1) + 20]
        with self.assertRaises(ValueError) as cm:
            go.parse_list_stream(cut)
        self.assertIn("go list output", str(cm.exception))
        self.assertIn("offset", str(cm.exception))

    def test_a_non_object_value_in_the_go_list_stream_is_an_error(self):
        for bad in ("[]", "3", '{"Path": "a", "Version": "v1", "GoMod": "x"}\n[]'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "go list output"):
                go.parse_list_stream(bad)

    def test_a_failed_go_list_with_no_output_warns_and_degrades(self):
        err = io.StringIO()
        res = mock.Mock(stdout="", stderr="go: https://u:secret@example.invalid/x: timeout\n", returncode=1)
        with mock.patch.object(go, "_run", return_value=res), contextlib.redirect_stderr(err):
            got = go._declared_paths(["a@v1.0.0"])
        self.assertEqual(got, {})
        self.assertIn("warning: go list failed with no output (exit 1)", err.getvalue())
        self.assertIn("rename detection skipped for 1 module(s)", err.getvalue())
        self.assertIn("://***@", err.getvalue())
        self.assertNotIn("secret", err.getvalue())

    def test_declared_paths_degrades_with_a_warning(self):
        text = (FIX / "go_list_json_stream.txt").read_text()
        cut = text[: text.index("{", 1) + 20]
        err = io.StringIO()
        with (
            mock.patch.object(go, "_run", return_value=mock.Mock(stdout=cut, stderr="", returncode=0)),
            contextlib.redirect_stderr(err),
        ):
            got = go._declared_paths(["a@v1.0.0", "b@v1.0.0"])
        self.assertEqual(got, {})
        self.assertIn("warning: go list output is unusable (", err.getvalue())
        self.assertIn("rename detection skipped for 2 module(s)", err.getvalue())

    def test_module_line(self):
        self.assertEqual(go.module_line((FIX / "go_mod_renamed.mod").read_text()), "cel.dev/cel-go")
        self.assertEqual(go.module_line('// c\nmodule "a/b" // x\n'), "a/b")
        self.assertEqual(go.module_line("go 1.20\n"), "")

    def test_last_version_with_path(self):
        declared = {"v0.30.0": "a/b", "v0.31.0": "a/b", "v0.32.0": "c/d", "v0.31.1-rc1": "a/b"}
        cands = list(declared)
        self.assertEqual(go.last_version_with_path("v0.29.0", "v0.32.0", cands, declared, "a/b"), "v0.31.0")
        self.assertEqual(go.last_version_with_path("v0.31.0", "v0.32.0", cands, declared, "a/b"), "")

    def _rec(self, name, cur, lat):
        return go.parse_outdated(f"{name} {cur} [{lat}]\n")[0]

    def _stub(self, declared_by_spec, versions):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def run(args):
            if "-versions" in args:
                return mock.Mock(returncode=0, stdout=f"{args[-1]} {' '.join(versions)}\n", stderr="")
            out = []
            for spec in args[args.index("-json=Path,Version,GoMod,Error") + 1 :]:
                if spec in declared_by_spec:
                    f = Path(tmp.name) / (spec.replace("/", "_") + ".mod")
                    f.write_text(f"module {declared_by_spec[spec]}\n")
                    path, ver = spec.split("@")
                    out.append(json.dumps({"Path": path, "Version": ver, "GoMod": str(f)}))
            return mock.Mock(returncode=0, stdout="\n".join(out), stderr="")

        return mock.patch("bumplib.ecosystems.go._run", side_effect=run)

    def test_rename_sets_meta_with_last_version_under_old_path(self):
        rec = self._rec("github.com/google/cel-go", "v0.29.2", "v0.32.0")
        declared = {
            "github.com/google/cel-go@v0.32.0": "cel.dev/cel-go",
            "github.com/google/cel-go@v0.30.0": "github.com/google/cel-go",
            "github.com/google/cel-go@v0.31.0": "github.com/google/cel-go",
        }
        with self._stub(declared, ["v0.29.2", "v0.30.0", "v0.31.0", "v0.32.0"]):
            go.detect_renames([rec])
        self.assertEqual(rec.meta, {"renamedTo": "cel.dev/cel-go", "lastVersionWithPath": "v0.31.0"})

    def test_rename_with_no_version_under_old_path(self):
        rec = self._rec("github.com/google/cel-go", "v0.31.0", "v0.32.0")
        with self._stub({"github.com/google/cel-go@v0.32.0": "cel.dev/cel-go"}, ["v0.31.0", "v0.32.0"]):
            go.detect_renames([rec])
        self.assertEqual(rec.meta["lastVersionWithPath"], "")

    def test_same_path_and_lookup_failure_leave_record_unchanged(self):
        same = self._rec("a/b", "v1.0.0", "v1.1.0")
        unknown = self._rec("c/d", "v1.0.0", "v1.1.0")
        with self._stub({"a/b@v1.1.0": "a/b"}, []):
            go.detect_renames([same, unknown])
        self.assertEqual(same.meta, {})
        self.assertEqual(unknown.meta, {})

    def test_go_list_failure_and_up_to_date_records_are_not_marked(self):
        rec = self._rec("a/b", "v1.0.0", "v1.1.0")
        done = self._rec("c/d", "v1.0.0", "v1.0.0")
        with mock.patch(
            "bumplib.ecosystems.go._run", return_value=mock.Mock(returncode=1, stdout="", stderr="boom")
        ) as run:
            go.detect_renames([rec, done])
        self.assertEqual(rec.meta, {})
        self.assertNotIn("c/d@v1.0.0", " ".join(run.call_args.args[0]))

    def test_parse_renamed_from_issue_error(self):
        text = (FIX / "go_get_renamed_error.txt").read_text()
        self.assertEqual(
            go.parse_renamed(text),
            [{"required": "github.com/ThalesGroup/crypto11", "declared": "github.com/eclipse-keypont/crypto11"}],
        )
        self.assertEqual(go.parse_renamed("unknown revision"), [])

    def test_apply_error_carries_renamed(self):
        text = (FIX / "go_get_renamed_error.txt").read_text()
        with (
            mock.patch("bumplib.ecosystems.go._run", return_value=mock.Mock(returncode=1, stdout="", stderr=text)),
        ):
            res = go.handle("apply", ["github.com/ThalesGroup/crypto11@v1.6.8"])
        self.assertEqual(res["renamed"][0]["declared"], "github.com/eclipse-keypont/crypto11")
        self.assertEqual(res["applied"], [])


class TestGoAuditFailure(unittest.TestCase):
    STDERR = 'govulncheck: fetching vulnerabilities: Get "https://vuln.go.dev/index/modules.json.gz": dial tcp: i/o timeout\n'

    def _audit(self, returncode, fixture=None, stdout="", stderr=""):
        if fixture:
            stdout = (FIX / fixture).read_text()
        done = subprocess.CompletedProcess(["govulncheck"], returncode, stdout, stderr)
        with (
            mock.patch.object(go.shutil, "which", return_value="/usr/bin/govulncheck"),
            mock.patch.object(go, "_run", return_value=done),
        ):
            return go.handle("audit", [])

    def test_a_nonzero_exit_with_no_findings_raises(self):
        with self.assertRaises(RuntimeError) as cm:
            self._audit(1, "govulncheck_db_unreachable.json", stderr=self.STDERR)
        self.assertIn("govulncheck failed with no findings (exit 1)", str(cm.exception))
        self.assertIn("i/o timeout", str(cm.exception))

    def test_the_error_masks_a_url_credential(self):
        stderr = 'Get "https://user:hunter2@mirror.example/index": 401'
        with self.assertRaises(RuntimeError) as cm:
            self._audit(1, "govulncheck_db_unreachable.json", stderr=stderr)
        self.assertIn("https://***@mirror.example", str(cm.exception))
        self.assertNotIn("hunter2", str(cm.exception))

    def test_the_tail_is_the_last_300_characters_and_falls_back_to_stdout(self):
        r = subprocess.CompletedProcess([], 1, "OUT" + "o" * 400, "ERR" + "e" * 400)
        self.assertEqual(go._error_tail(r), "e" * 300)
        r = subprocess.CompletedProcess([], 1, "  out text  ", "  \n")
        self.assertEqual(go._error_tail(r), "out text")

    def test_the_tail_masks_every_credential_form(self):
        cases = {
            "Get https://u:p@ss@host/x: 401": ("https://***@host/x", "ss@"),
            "Get https://h/x?token=abc&x=1": ("?token=***&x=1", "abc"),
            "Get https://h/x?a=1&Access_Token=abc": ("Access_Token=***", "abc"),
            "https://h/?key=k1&password=p2&secret=s3": ("key=***&password=***&secret=***", "s3"),
        }
        for text, (want, leak) in cases.items():
            with self.subTest(text=text):
                tail = go._error_tail(subprocess.CompletedProcess([], 1, "", text))
                self.assertIn(want, tail)
                self.assertNotIn(leak, tail)

    def test_a_credential_straddling_the_cut_stays_masked(self):
        text = "x" * 285 + " https://user:hunter2@mirror.example/index"
        tail = go._error_tail(subprocess.CompletedProcess([], 1, "", text))
        self.assertNotIn("hunter2", tail)
        self.assertIn("://***@mirror.example", tail)
        self.assertLessEqual(len(tail), 300)

    def test_a_nonzero_exit_with_findings_returns_them(self):
        self.assertEqual(len(self._audit(3, "govulncheck_findings_gin.json")), 4)

    def test_a_nonzero_exit_with_findings_warns(self):
        err = io.StringIO()
        stderr = "govulncheck: loading packages: https://u:secret@example.invalid/x: timeout\n"
        with contextlib.redirect_stderr(err):
            advs = self._audit(1, "govulncheck_findings_gin.json", stderr=stderr)
        self.assertEqual(len(advs), 4)
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(
            lines[0].startswith("warning: govulncheck reported 4 finding(s); the scan may be incomplete (exit 1): ")
        )
        self.assertIn("://***@", lines[0])
        self.assertNotIn("secret", lines[0])

    def test_a_nonzero_exit_with_findings_and_no_stderr_has_no_dangling_colon(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self._audit(1, "govulncheck_findings_gin.json", stderr="")
        self.assertTrue(err.getvalue().rstrip("\n").endswith("may be incomplete (exit 1)"), err.getvalue())

    def test_exit_zero_with_empty_or_foreign_stdout_is_an_error(self):
        for text in ("", "   \n", '{"error": "boom"}', '[] 3 "x"', "[]"):
            with self.subTest(text=text), self.assertRaises(RuntimeError) as cm:
                self._audit(0, stdout=text)
            self.assertIn("govulncheck output is unusable", str(cm.exception))

    def test_parse_vuln_rejects_non_object_values(self):
        for text in ("[]", "3", '"x"', '{"config": {}} 3'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                go.parse_vuln(text)

    def test_the_unusable_error_masks_the_finding_id(self):
        text = '{"finding": {"osv": "https://u:hunter2@h/x", "trace": [{}]}}'
        with self.assertRaises(RuntimeError) as cm:
            self._audit(3, stdout=text)
        self.assertNotIn("hunter2", str(cm.exception))

    def test_exit_zero_with_findings_does_not_warn(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self._audit(0, "govulncheck_findings_gin.json")
        self.assertEqual(err.getvalue(), "")

    def test_exit_zero_with_no_findings_is_clean(self):
        self.assertEqual(self._audit(0, "govulncheck_osv_only_no_findings.json"), [])

    def test_a_malformed_finding_is_an_audit_failure(self):
        for text in ('{"finding": []}', '{"finding": {"osv": "GO-1", "trace": [{}]}}'):
            with self.subTest(text=text), self.assertRaises(RuntimeError) as cm:
                self._audit(3, stdout=text, stderr="boom")
            self.assertIn("govulncheck output is unusable", str(cm.exception))
            self.assertIn("(exit 3)", str(cm.exception))

    def test_a_truncated_stream_is_an_error_not_a_short_list(self):
        text = (FIX / "govulncheck_findings_gin.json").read_text()
        with self.assertRaisesRegex(ValueError, "undecodable"):
            go.parse_vuln(text[:-40])
        with self.assertRaises(RuntimeError):
            self._audit(3, stdout=text[:-40])

    def test_a_non_string_field_is_an_error(self):
        bad = (
            {"osv": "GO-1", "fixed_version": 5, "trace": [{"module": "m", "version": "v1"}]},
            {"osv": "GO-1", "trace": [{"module": 7, "version": "v1"}]},
            {"osv": "GO-1", "trace": [{"module": "m", "version": 1}]},
            {"osv": "GO-1", "trace": [{"module": "m", "version": None}]},
            {"osv": "GO-1", "fixed_version": 0, "trace": [{"module": "m", "version": "v1"}]},
            {"osv": "GO-1", "fixed_version": False, "trace": [{"module": "m", "version": "v1"}]},
            {"osv": "GO-1", "fixed_version": [], "trace": [{"module": "m", "version": "v1"}]},
        )
        for finding in bad:
            with self.subTest(finding=finding), self.assertRaisesRegex(ValueError, "not a string"):
                go.parse_vuln(json.dumps({"finding": finding}))

    def test_the_cli_reports_the_failure(self):
        import bump

        self.assertEqual(Path(bump.__file__).resolve(), BASE / "dependencies" / "scripts" / "bump.py")
        err = io.StringIO()
        done = subprocess.CompletedProcess(
            ["govulncheck"], 1, (FIX / "govulncheck_db_unreachable.json").read_text(), self.STDERR
        )
        with (
            contextlib.redirect_stderr(err),
            mock.patch.object(go.shutil, "which", return_value="/usr/bin/govulncheck"),
            mock.patch.object(go, "_run", return_value=done),
        ):
            self.assertEqual(bump.main(["ecosystem", "go", "audit"]), 1)
        got = json.loads(err.getvalue().strip().splitlines()[-1])
        self.assertTrue(got["error"].startswith("RuntimeError: govulncheck failed with no findings (exit 1)"))

    def test_the_cli_reports_a_malformed_finding_without_a_traceback(self):
        import bump

        done = subprocess.CompletedProcess(["govulncheck"], 3, '{"finding": []}', "")
        err = io.StringIO()
        with (
            contextlib.redirect_stderr(err),
            mock.patch.object(go.shutil, "which", return_value="/usr/bin/govulncheck"),
            mock.patch.object(go, "_run", return_value=done),
        ):
            self.assertEqual(bump.main(["ecosystem", "go", "audit"]), 1)
        self.assertTrue(json.loads(err.getvalue())["error"].startswith("RuntimeError: govulncheck output is unusable"))


class TestRecordedReadback(unittest.TestCase):
    """`go list -m -e -json=...` as recorded from go 1.27 (paths under the module cache scrubbed)."""

    TEXT = (FIX / "go_list_readback.json").read_text()

    def test_parse_modules_reads_the_recording(self):
        mods = go.parse_modules(self.TEXT)
        self.assertEqual(sorted(mods), ["example.com/not-a-dependency", "golang.org/x/sys", "golang.org/x/text"])
        self.assertEqual(mods["golang.org/x/text"]["Version"], "v0.13.0")
        self.assertEqual(mods["golang.org/x/sys"]["Replace"]["Version"], "v0.20.0")
        self.assertIn("Err", mods["example.com/not-a-dependency"]["Error"])

    def test_verify_classifies_the_three_records(self):
        specs = ["golang.org/x/text@v0.13.0", "golang.org/x/sys@v0.21.0", "example.com/not-a-dependency@v1.0.0"]
        with mock.patch.object(go, "_run", return_value=mock.Mock(returncode=0, stdout=self.TEXT, stderr="")):
            applied, not_applied = go._verify(specs)
        self.assertEqual(applied, ["golang.org/x/text@v0.13.0"])
        self.assertEqual(
            not_applied,
            [
                {"spec": "golang.org/x/sys@v0.21.0", "installed": ["v0.20.0"], "reason": "replaced"},
                {"spec": "example.com/not-a-dependency@v1.0.0", "installed": [], "reason": "not installed"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
