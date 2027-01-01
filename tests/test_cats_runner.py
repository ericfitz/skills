import http.server
import contextlib
import errno
import json
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import runfiles
import yaml
from cats_fixtures import CONFIG, cats_json, hold_lock, make_config, make_db, reap, step_clock
from catslib import parse, results
from catslib import runner as run
from catslib.classify import ClassifyError
from catslib.config import ConfigError


class TestRedact(unittest.TestCase):
    def test_replaces_every_occurrence(self):
        self.assertEqual(run.redact("a tok b tok", "tok"), "a [REDACTED] b [REDACTED]")

    def test_empty_token_is_noop(self):
        self.assertEqual(run.redact("abc", ""), "abc")


class TestResolveToken(unittest.TestCase):
    def test_captures_stdout_trimmed(self):
        c = make_config(self)
        self.assertEqual(run.resolve_token(c.identities["admin"], c.repo_root, {}), "secret-token")

    def test_empty_token_raises(self):
        # `printf ''` (single quotes) rather than `printf ""` — the latter breaks
        # the surrounding double-quoted YAML flow scalar (`{token_cmd: "printf """}`
        # is invalid YAML; PyYAML rejects it before resolve_token ever runs).
        c = make_config(self, CONFIG.replace("printf secret-token", "printf ''"))
        with self.assertRaises(run.HookError):
            run.resolve_token(c.identities["admin"], c.repo_root, {})

    def test_failing_command_raises_with_command_in_message(self):
        c = make_config(self, CONFIG.replace("printf secret-token", "exit 3"))
        with self.assertRaises(run.HookError) as ctx:
            run.resolve_token(c.identities["admin"], c.repo_root, {})
        self.assertIn("exit 3", str(ctx.exception))

    def test_stderr_tail_included_in_failure_message(self):
        # stdout is the token channel; stderr is the diagnostic channel — a
        # failing token_cmd's stderr is safe to surface and makes the error
        # actionable instead of a bare exit code.
        c = make_config(self, CONFIG.replace("printf secret-token", "echo boom-diagnostic >&2; exit 3"))
        with self.assertRaises(run.HookError) as ctx:
            run.resolve_token(c.identities["admin"], c.repo_root, {})
        self.assertIn("boom-diagnostic", str(ctx.exception))


class TestRunHook(unittest.TestCase):
    def test_success_is_silent(self):
        run.run_hook("seed", "true", Path("."), {})

    def test_nonzero_exit_raises_hook_error(self):
        with self.assertRaises(run.HookError) as ctx:
            run.run_hook("seed", "exit 7", Path("."), {})
        self.assertIn("seed", str(ctx.exception))

    def test_env_is_passed_through(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            run.run_hook("seed", f'printf "$CATS_RUN_ID" > {out}', Path(d), {"CATS_RUN_ID": "R9"})
            self.assertEqual(out.read_text(), "R9")


class TestHeadersFile(unittest.TestCase):
    def test_written_with_owner_only_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            p = run.write_headers_file(Path(d), "Authorization", "Bearer tok")
            self.assertEqual(p, Path(d) / "cats-headers.yml")
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertIn("Authorization: Bearer tok", p.read_text())
            self.assertIn("all:", p.read_text())

    def test_a_second_write_into_the_same_directory_is_refused_and_leaves_the_first(self):
        with tempfile.TemporaryDirectory() as d:
            p = run.write_headers_file(Path(d), "Authorization", "Bearer first")
            with self.assertRaises(FileExistsError):
                run.write_headers_file(Path(d), "Authorization", "Bearer second")
            self.assertIn("Bearer first", p.read_text())

    def test_special_characters_in_value_round_trip(self):
        # A value starting with a YAML-special character, or containing ": ",
        # must still produce a file CATS (a YAML parser) can read correctly —
        # an f-string would have broken on input like this.
        with tempfile.TemporaryDirectory() as d:
            value = "*starts-with-star and has: a colon-space"
            p = run.write_headers_file(Path(d), "Authorization", value)
            parsed = yaml.safe_load(p.read_text())
            self.assertEqual(parsed, {"all": {"Authorization": value}})

    def test_extra_headers_merge_into_the_same_all_block(self):
        with tempfile.TemporaryDirectory() as d:
            p = run.write_headers_file(Path(d), "Authorization", "Bearer tok", {"If-Match": "*", "X-Trace": "on"})
            self.assertEqual(
                yaml.safe_load(p.read_text()),
                {"all": {"Authorization": "Bearer tok", "If-Match": "*", "X-Trace": "on"}},
            )

    def test_auth_header_wins_over_a_colliding_extra(self):
        # Config validation rejects this, so it should be unreachable; the
        # write order is the second line of defence, because the failure mode
        # is a silently unauthenticated campaign rather than an error.
        with tempfile.TemporaryDirectory() as d:
            p = run.write_headers_file(Path(d), "Authorization", "Bearer tok", {"Authorization": "Bearer WRONG"})
            self.assertEqual(yaml.safe_load(p.read_text())["all"]["Authorization"], "Bearer tok")

    def test_write_failure_removes_the_partial_file(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(os, "write", side_effect=OSError("disk full")), self.assertRaises(OSError):
                run.write_headers_file(Path(d), "Authorization", "Bearer tok")
            # The exclusively created file must not survive a write failure.
            self.assertEqual(list(Path(d).glob("cats-headers*")), [])


class TestBuildArgv(unittest.TestCase):
    def _argv(self, **kw):
        c = make_config(self)
        return run.build_cats_argv(
            c,
            headers_file=Path("/tmp/h.yml"),
            report_dir=Path("/tmp/rep"),
            path_filter=kw.get("path_filter"),
            rate=kw.get("rate"),
            blackbox=kw.get("blackbox", False),
        )

    def test_core_flags_present(self):
        with mock.patch("shutil.which", return_value=None):
            argv = self._argv()
        self.assertEqual(argv[0], "cats")
        self.assertIn("--server=http://localhost:8080", argv)
        self.assertIn("--headers=/tmp/h.yml", argv)
        self.assertIn("--output=/tmp/rep", argv)
        self.assertIn("--maxRequestsPerMinute=500", argv)

    def test_the_binary_is_the_absolute_path_which_found(self):
        # CATS runs from the run's scratch, so a relative PATH entry must not be left for it to resolve (#160).
        with tempfile.TemporaryDirectory() as caller:
            _with_fake_cats(Path(caller) / ".", "")
            old = Path.cwd()
            os.chdir(caller)
            try:
                with mock.patch.dict(os.environ, {"PATH": "."}):
                    argv = self._argv()
            finally:
                os.chdir(old)
            self.assertEqual(argv[0], str(Path(caller).resolve() / "cats"))

    def test_token_never_appears_in_argv(self):
        self.assertNotIn("secret-token", " ".join(self._argv()))

    def test_skip_options_rendered(self):
        argv = " ".join(self._argv())
        self.assertIn("--skipFuzzers=DuplicateHeaders,EnumCaseVariantFields", argv)
        self.assertIn("--skipFieldFormat=uuid", argv)
        self.assertIn("--skipField=offset", argv)
        self.assertIn("--skipFuzzersForExtension=x-public-endpoint=true:BypassAuthentication", argv)

    def test_extra_args_appended(self):
        self.assertIn("--printExecutionStatistics", self._argv())

    def test_path_filter_and_blackbox_optional(self):
        self.assertNotIn("-b", self._argv())
        argv = self._argv(path_filter="/things", blackbox=True)
        self.assertIn("--paths=/things", argv)
        self.assertIn("-b", argv)

    def test_rate_override_wins_over_config(self):
        self.assertIn("--maxRequestsPerMinute=99", self._argv(rate=99))

    def test_rate_zero_is_respected(self):
        # `rate or opts.max_requests_per_minute` would treat 0 as falsy/unset
        # and silently fall back to the config default — 0 is a legitimate
        # (if extreme) override and must survive.
        self.assertIn("--maxRequestsPerMinute=0", self._argv(rate=0))

    def test_skip_paths_absent_when_unset(self):
        self.assertNotIn("--skipPaths", " ".join(self._argv()))

    def test_skip_paths_rendered_as_one_comma_list(self):
        body = CONFIG.replace("  extra_args:", "  skip_paths: [/me/logout, /me/nuke]\n  extra_args:")
        c = make_config(self, body)
        argv = run.build_cats_argv(
            c, headers_file=Path("/tmp/h.yml"), report_dir=Path("/tmp/rep"), path_filter=None, rate=None, blackbox=False
        )
        self.assertIn("--skipPaths=/me/logout,/me/nuke", argv)

    def test_explicit_path_filter_overrides_skip_paths(self):
        # `run --path /me/logout` exists precisely so a skipped path can be
        # fuzzed on its own; emitting both flags would make CATS test nothing.
        body = CONFIG.replace("  extra_args:", "  skip_paths: [/me/logout]\n  extra_args:")
        c = make_config(self, body)
        argv = run.build_cats_argv(
            c,
            headers_file=Path("/tmp/h.yml"),
            report_dir=Path("/tmp/rep"),
            path_filter="/me/logout",
            rate=None,
            blackbox=False,
        )
        self.assertIn("--paths=/me/logout", argv)
        self.assertNotIn("--skipPaths", " ".join(argv))


class TestValidityGates(unittest.TestCase):
    """RunResult.contamination_reasons is the single source of truth for
    "is this run worth drawing conclusions from" (TMI #578 transport, #591 auth)."""

    def _result(self, **kw):
        return run.RunResult(
            run_id="R",
            db_path=Path("/tmp/x.db"),
            report_dir=Path("/tmp/r"),
            cats_exit_code=0,
            parse_stats=None,
            classify_result=None,
            **kw,
        )

    def test_clean_run_has_no_reasons(self):
        r = self._result(connection_errors=6, unauthenticated=356, total_tests=10000)
        self.assertEqual(r.contamination_reasons, [])
        self.assertFalse(r.contaminated)

    def test_connection_errors_over_threshold(self):
        r = self._result(connection_errors=4600, unauthenticated=0, total_tests=10000)
        self.assertTrue(r.contaminated)
        self.assertIn("connection-error rate", r.contamination_reasons[0])

    def test_lost_credential_over_threshold(self):
        # The shape of TMI #591: a completed 118k-test campaign that silently
        # ran ~44% of itself unauthenticated after fuzzing /me/logout.
        r = self._result(connection_errors=70, unauthenticated=52340, total_tests=118448)
        self.assertTrue(r.contaminated)
        self.assertIn("unauthenticated rate", r.contamination_reasons[0])
        self.assertIn("skip_paths", r.contamination_reasons[0])

    def test_both_gates_reported_together(self):
        r = self._result(connection_errors=5000, unauthenticated=5000, total_tests=10000)
        self.assertEqual(len(r.contamination_reasons), 2)

    def test_no_stats_is_not_contaminated(self):
        # --skip-parse leaves every count None; absence of evidence must not
        # read as evidence of contamination.
        self.assertFalse(self._result().contaminated)

    def test_zero_test_run_is_not_contaminated(self):
        r = self._result(connection_errors=0, unauthenticated=0, total_tests=0)
        self.assertFalse(r.contaminated)

    def _unauthenticated(self, outcomes):
        """What the gate counts for a run whose tests had these (result, expected, response code) outcomes."""
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report"
            report.mkdir()
            for n, (result, expected, code) in enumerate(outcomes, 1):
                response = {**cats_json()["response"], "responseCode": code}
                record = cats_json(testId=f"Test {n}", result=result, expectedResult=expected, response=response)
                (report / f"Test{n}.json").write_text(json.dumps(record))
            parse.parse_report(report, Path(tmp) / "r.db", {"run_id": "R"})
            _, unauthenticated, total = run._validity_stats(Path(tmp) / "r.db")
            self.assertEqual(total, len(outcomes))
            return unauthenticated

    def test_401s_a_fuzzer_provokes_on_purpose_are_not_counted(self):
        # CATS 16's EncodedAuthenticationHeaders: malformed credentials, correct 401s, recorded as success.
        self.assertEqual(self._unauthenticated([("success", "Should return 4XX", 401)] * 3), 0)

    def test_401s_after_a_lost_token_are_counted(self):
        # A test that expects any 4XX passes on the 401 too; the ones that expect something else still show the loss.
        lost = [("success", "Should return 4XX", 401), ("error", "Should return 2XX", 401), ("warn", "2XX", 401)]
        self.assertEqual(self._unauthenticated([("success", "Should return 2XX", 200), *lost]), 2)


# --- preflight -----------------------------------------------------------


class _OKHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):  # param name matches the base class
        pass


class _NotFoundHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):  # param name matches the base class
        pass


class _LiveServer:
    """A throwaway HTTP server for preflight/execute health checks."""

    def __init__(self, handler_cls=_OKHandler):
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _with_fake_cats(bindir: Path, extra_script: str = "", version_output: str = 'echo "CATS 11.0.0-fake"') -> Path:
    """Create a fake `cats` executable on a directory, for PATH injection."""
    script = bindir / "cats"
    script.write_text(f'#!/bin/sh\nif [ "$1" = "--version" ]; then {version_output}; exit 0; fi\n' + extra_script)
    script.chmod(0o755)
    return script


class TestCatsVersion(unittest.TestCase):
    def test_absent_binary_returns_none(self):
        with mock.patch.object(run.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(run._cats_version())

    def test_plain_output_without_digits_uses_first_line(self):
        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(Path(bindir), version_output='echo "cats (dev build)"')
            with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
                self.assertEqual(run._cats_version(), "cats (dev build)")

    def test_banner_output_skips_decoration(self):
        # Reproduces the real CATS binary (verified against the actual `cats`
        # binary, not assumed): an ASCII-art banner precedes the actual
        # "CATS version X.Y.Z" line — naively taking the first non-empty line
        # returns banner noise instead of a version.
        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(
                Path(bindir),
                version_output='printf "# # # # #\\n#  CATS  #\\n# # # # #\\n\\nCATS version 13.8.0\\n"',
            )
            with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
                self.assertEqual(run._cats_version(), "CATS version 13.8.0")


class TestChecksAndPreflightAgree(unittest.TestCase):
    """`checks()` (full report, used by `doctor`) and `preflight()` (fail-fast,
    used by `run`) are built from the same per-check logic on purpose — this
    guards against the two silently drifting in wording the way the hand-written
    duplicates they replaced already had (doctor said "server is not running at
    {url} ({exc})", preflight said "...; start it first ({exc})")."""

    def test_first_failing_check_message_matches_preflight_exactly(self):
        server = _LiveServer()
        self.addCleanup(server.stop)
        c = make_config(self, CONFIG.replace("http://localhost:8080", server.url))
        c.spec.unlink()

        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(Path(bindir))
            with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
                results = run.checks(c)
                failing_details = [detail for _name, ok, detail in results if not ok]
                self.assertEqual(failing_details, [f"OpenAPI spec not found: {c.spec}"])

                with self.assertRaises(run.PreflightError) as ctx:
                    run.preflight(c)
                self.assertEqual(str(ctx.exception), failing_details[0])


class TestPreflight(unittest.TestCase):
    def setUp(self):
        self.server = _LiveServer()
        self.addCleanup(self.server.stop)

    def _config(self, **overrides):
        body = CONFIG.replace("http://localhost:8080", self.server.url)
        for old, new in overrides.items():
            body = body.replace(old, new)
        return make_config(self, body)

    def test_missing_spec_raises(self):
        c = self._config()
        c.spec.unlink()
        with self.assertRaises(run.PreflightError) as ctx:
            run.preflight(c)
        self.assertIn(str(c.spec), str(ctx.exception))

    def test_missing_cats_binary_raises(self):
        c = self._config()
        with mock.patch("shutil.which", return_value=None), self.assertRaises(run.PreflightError) as ctx:
            run.preflight(c)
        self.assertIn("cats", str(ctx.exception).lower())

    def test_invalid_rules_raises(self):
        c = self._config()
        c.false_positives.write_text("not: [valid, rules")
        with self.assertRaises(run.PreflightError):
            run.preflight(c)

    def test_unreachable_server_raises(self):
        # Fake cats on PATH: this test is about server reachability and must
        # not depend on a real cats install (CI runners have none).
        c = self._config()
        self.server.stop()
        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(Path(bindir))
            with (
                mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}),
                self.assertRaises(run.PreflightError) as ctx,
            ):
                run.preflight(c)
        self.assertIn(c.health_url, str(ctx.exception))

    def test_server_error_response_raises_with_distinct_message(self):
        # HTTPError subclasses URLError — a server that IS running but answers
        # health_url with 404/401/500 must not be reported as "not running".
        # Fake cats on PATH for the same reason as above.
        self.server.stop()
        error_server = _LiveServer(_NotFoundHandler)
        self.addCleanup(error_server.stop)
        c = make_config(self, CONFIG.replace("http://localhost:8080", error_server.url))
        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(Path(bindir))
            with (
                mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}),
                self.assertRaises(run.PreflightError) as ctx,
            ):
                run.preflight(c)
        message = str(ctx.exception)
        self.assertIn("404", message)
        self.assertNotIn("not running", message)

    def test_all_checks_pass_is_silent(self):
        c = self._config()
        with tempfile.TemporaryDirectory() as bindir:
            _with_fake_cats(Path(bindir))
            with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
                run.preflight(c)  # must not raise


class TestRelativeExtraArgs(unittest.TestCase):
    """#160: CATS runs in the run's scratch, so a relative file path in `cats.extra_args` is refused up front."""

    def setUp(self):
        self.server = _LiveServer()
        self.addCleanup(self.server.stop)
        self.bindir = tempfile.mkdtemp()
        self._path_patch = mock.patch.dict(os.environ, {"PATH": f"{self.bindir}:{os.environ['PATH']}"})
        self._path_patch.start()
        self.addCleanup(self._path_patch.stop)
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)

    def _config(self, extra_args, hooks=""):
        body = CONFIG.replace("http://localhost:8080", self.server.url)
        body = body.replace('extra_args: ["--printExecutionStatistics"]', f"extra_args: {json.dumps(extra_args)}")
        if hooks:
            body = body.replace("identities:", f"{hooks}identities:")
        return make_config(self, body)

    def _failing(self, c):
        return [(name, detail) for name, ok, detail in run.checks(c) if not ok]

    def test_an_equals_form_path_that_exists_in_the_repository_fails_preflight_before_pre_run(self):
        mark = Path(self.bindir) / "pre-run-ran"
        c = self._config(["--correlations=rel.yml"], f'hooks:\n  pre_run: "touch {mark}"\n')
        (c.repo_root / "rel.yml").write_text("x: 1\n")
        failing = self._failing(c)
        self.assertEqual([name for name, _ in failing], ["extra_args"])
        message = failing[0][1]
        self.assertIn("--correlations=rel.yml", message)
        self.assertIn(str(c.repo_root / "rel.yml"), message)
        with self.assertRaises(run.PreflightError) as ctx:
            run.execute(c)
        self.assertEqual(str(ctx.exception), message)
        self.assertFalse(mark.exists())

    def test_the_two_argument_form_fails_too(self):
        c = self._config(["--correlations", "rel.yml"])
        (c.repo_root / "rel.yml").write_text("x: 1\n")
        failing = self._failing(c)
        self.assertEqual([name for name, _ in failing], ["extra_args"])
        self.assertIn("--correlations rel.yml", failing[0][1])
        self.assertIn(str(c.repo_root / "rel.yml"), failing[0][1])

    def test_an_absolute_path_passes(self):
        c = self._config(["--correlations", "/abs.yml", "--refData=/abs2.yml"])
        (c.repo_root / "abs.yml").write_text("x: 1\n")
        self.assertEqual(self._failing(c), [])
        absolute = c.repo_root / "rel.yml"
        absolute.write_text("x: 1\n")
        c = self._config([f"--correlations={absolute}", "--refData", str(absolute)])
        self.assertEqual(self._failing(c), [])

    def test_a_value_that_is_not_a_file_in_the_repository_passes(self):
        c = self._config(["--max-requests-per-minute=100", "--printExecutionStatistics", "--correlations=missing.yml"])
        self.assertEqual([name for name, _ in self._failing(c)], [])

    def test_a_directory_with_the_value_s_name_passes(self):
        c = self._config(["--mutators=dir"])
        (c.repo_root / "dir").mkdir()
        self.assertEqual(self._failing(c), [])

    def test_a_path_that_cannot_be_checked_fails_preflight_with_a_message_not_a_traceback(self):
        c = self._config(["--correlations=rel.yml"])
        with mock.patch.object(Path, "is_file", side_effect=PermissionError("denied")):
            failing = self._failing(c)
        self.assertEqual([name for name, _ in failing], ["extra_args"])
        self.assertIn("--correlations=rel.yml", failing[0][1])


# --- execute ---------------------------------------------------------------


_FAKE_CATS_RUN = """
OUTPUT=""
for arg in "$@"; do
  case "$arg" in
    --output=*) OUTPUT="${arg#--output=}" ;;
  esac
done
mkdir -p "$OUTPUT"
touch replay.env.example
if [ -n "${FAKE_CATS_CWD_FILE:-}" ]; then pwd -P > "$FAKE_CATS_CWD_FILE"; fi
cat > "$OUTPUT/Test1.json" <<'EOF'
{"testId":"Test 1","traceId":"t1","scenario":"s1","expectedResult":"2XX","result":"success",
 "fuzzer":"FakeFuzzer","path":"/x","server":"http://x","request":{"httpMethod":"GET","url":"http://x/x","headers":[]},
 "response":{"httpMethod":"GET","responseCode":200,"headers":[]}}
EOF
cat > "$OUTPUT/Test2.json" <<'EOF'
{"testId":"Test 2","traceId":"t2","scenario":"s2","expectedResult":"2XX","result":"warn",
 "fuzzer":"FakeFuzzer","path":"/y","server":"http://x","request":{"httpMethod":"GET","url":"http://x/y","headers":[]},
 "response":{"httpMethod":"GET","responseCode":500,"headers":[]}}
EOF
"""
# Callers append their own trailing `exit N` (or rely on the implicit 0 from the
# last heredoc) so the exit code test can override it without dead code after an
# early `exit 0`.

_FAKE_CATS_FAIL = 'echo "boom" >&2\nexit 9\n'


_FAKE_CONTAMINATED = """
OUTPUT=""
for arg in "$@"; do
  case "$arg" in
    --output=*) OUTPUT="${arg#--output=}" ;;
  esac
done
mkdir -p "$OUTPUT"
cat > "$OUTPUT/Test1.json" <<'EOF'
{"testId":"Test 1","traceId":"t1","scenario":"s1","expectedResult":"2XX","result":"error",
 "fuzzer":"FakeFuzzer","path":"/x","server":"http://x","request":{"httpMethod":"GET","url":"http://x/x","headers":[]},
 "response":{"httpMethod":"GET","responseCode":999,"headers":[]}}
EOF
"""


class TestExecute(unittest.TestCase):
    def setUp(self):
        self.server = _LiveServer()
        self.addCleanup(self.server.stop)
        self.bindir = tempfile.mkdtemp()
        self._path_patch = mock.patch.dict(os.environ, {"PATH": f"{self.bindir}:{os.environ['PATH']}"})
        self._path_patch.start()
        self.addCleanup(self._path_patch.stop)

    def _assert_scratch_has_no_headers_file(self, run_id):
        pattern = f"estack-*/runs/{run_id or '*'}/work/run"
        scratch = list(Path(tempfile.gettempdir()).glob(pattern))
        self.assertEqual(len(scratch), 1, "the run's scratch directory must exist, or this check is vacuous")
        self.assertEqual(list(scratch[0].glob("cats-headers*")), [])

    def test_an_unknown_identity_opens_no_run_and_creates_no_results_directory(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        with self.assertRaises(ConfigError):
            run.execute(c, identity_name="nobody")
        self.assertEqual(list(Path(tempfile.gettempdir()).glob("estack-*/runs/*")), [])
        self.assertFalse((c.repo_root / ".local" / "cats" / "results").exists())

    def _config(self, body=CONFIG):
        body = body.replace("http://localhost:8080", self.server.url)
        return make_config(self, body)

    def test_cats_runs_in_the_run_scratch(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        record = Path(self.bindir) / "cwd.txt"
        caller = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, caller, True)
        old = Path.cwd()
        os.chdir(caller)
        self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"FAKE_CATS_CWD_FILE": str(record)}):
            result = run.execute(c)
        scratch = Path(record.read_text().strip())
        self.assertEqual(scratch.parts[-3:], (result.run_id, "work", "run"))
        self.assertEqual(scratch.parts[-4], "runs")
        self.assertTrue((scratch / "replay.env.example").exists())
        self.assertFalse((caller / "replay.env.example").exists())
        self.assertFalse((c.repo_root / "replay.env.example").exists())

    def test_a_relative_path_entry_finds_cats_from_the_scratch(self):
        # `shutil.which` resolves "bin" against the caller's directory; CATS is spawned in the scratch (#160).
        caller = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, caller, True)
        (caller / "bin").mkdir()
        _with_fake_cats(caller / "bin", _FAKE_CATS_RUN)
        c = self._config()
        old = Path.cwd()
        os.chdir(caller)
        self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"PATH": f"bin:{os.environ['PATH']}"}):
            result = run.execute(c)
        self.assertTrue(result.db_path.exists())
        self.assertEqual(result.cats_exit_code, 0)

    def test_successful_run_parses_classifies_and_stamps_finished_at(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()

        result = run.execute(c)

        self.assertTrue(runfiles.is_run_id(result.run_id))
        self.assertEqual(result.cats_exit_code, 0)
        self.assertIsNotNone(result.parse_stats)
        assert result.parse_stats is not None  # narrows for ty
        self.assertEqual(result.parse_stats.processed, 2)
        self.assertIsNotNone(result.classify_result)
        self.assertTrue(result.db_path.exists())

        conn = sqlite3.connect(result.db_path)
        try:
            row = conn.execute("SELECT finished_at FROM run_meta").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row[0])

        latest = c.results_dir / "latest.db"
        self.assertTrue(latest.is_symlink())
        self.assertEqual(os.readlink(latest), result.db_path.name)

        # the headers file must not survive the run
        self._assert_scratch_has_no_headers_file(result.run_id)

        # raw report is removed by default (retain_raw_report defaults to False)
        self.assertFalse(result.report_dir.exists())

    def test_token_never_appears_in_stored_command_line(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        result = run.execute(c)
        conn = sqlite3.connect(result.db_path)
        try:
            cats_args = conn.execute("SELECT cats_args FROM run_meta").fetchone()[0]
        finally:
            conn.close()
        # The token never lands in argv in the first place (it travels via the
        # headers file), so cats_args has nothing to redact — this asserts the
        # stronger property directly rather than asserting redact() ran.
        self.assertNotIn("secret-token", cats_args)

    def test_finished_at_stays_null_when_classify_fails(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        with mock.patch.object(run, "classify_db", side_effect=ClassifyError("boom")), self.assertRaises(ClassifyError):
            run.execute(c)

        db_files = list(c.results_dir.glob("cats-results.*.db"))
        self.assertEqual(len(db_files), 1)
        conn = sqlite3.connect(db_files[0])
        try:
            row = conn.execute("SELECT finished_at FROM run_meta").fetchone()
        finally:
            conn.close()
        self.assertIsNone(row[0])

        # The headers file must not survive even a failed run — pins the
        # `finally` ordering so a future refactor that moves the try below
        # write_headers_file (or drops the finally) fails a test, not just
        # a review.
        self._assert_scratch_has_no_headers_file(None)

    def test_seed_hook_failure_aborts_before_any_db_is_written(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", 'hooks:\n  seed: "exit 5"\nidentities:'))
        with self.assertRaises(run.HookError):
            run.execute(c)
        self.assertEqual(list(c.results_dir.glob("cats-results*.db")), [])

    def test_skip_seed_bypasses_failing_seed_hook(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", 'hooks:\n  seed: "exit 5"\nidentities:'))
        result = run.execute(c, skip_seed=True)
        self.assertEqual(result.cats_exit_code, 0)

    def test_skip_parse_leaves_stats_none_and_no_db(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        result = run.execute(c, skip_parse=True)
        self.assertEqual(result.cats_exit_code, 0)
        self.assertIsNone(result.parse_stats)
        self.assertIsNone(result.classify_result)
        self.assertFalse(result.db_path.exists())

    def test_post_run_hook_failure_warns_but_does_not_raise(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", 'hooks:\n  post_run: "exit 6"\nidentities:'))
        with self.assertLogs(run.__name__, level="WARNING") as ctx:
            result = run.execute(c)
        self.assertTrue(result.db_path.exists())
        self.assertTrue(any("post_run" in m for m in ctx.output))

    def test_nonzero_cats_exit_code_is_still_parsed(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN + "exit 2\n")
        c = self._config()
        result = run.execute(c)
        self.assertEqual(result.cats_exit_code, 2)
        self.assertIsNotNone(result.parse_stats)

    def test_token_never_appears_in_hook_environment(self):
        # The token is a local variable inside execute(); it is never added to
        # hook_env, so a hook that dumps its own environment must not see it —
        # even post_run, which runs after the token has been resolved.
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        with tempfile.TemporaryDirectory() as d:
            env_dump = Path(d) / "post_run_env.txt"
            c = self._config(CONFIG.replace("identities:", f'hooks:\n  post_run: "env > {env_dump}"\nidentities:'))
            run.execute(c)
            self.assertTrue(env_dump.exists())
            self.assertNotIn("secret-token", env_dump.read_text())

    def test_successful_run_prunes_old_dbs_down_to_keep_runs(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "keep_runs: 2\nidentities:"))
        step_clock(self)

        ids = []
        for _ in range(3):
            result = run.execute(c)
            ids.append(result.run_id)

        # only the third (most recent) run should have pruned anything, since
        # keep_runs=2 first gets exceeded on that call
        self.assertEqual(len(result.pruned), 1)
        self.assertEqual(result.pruned[0].name, f"cats-results.{ids[0]}.db")
        remaining = {p.name for p in c.results_dir.glob("cats-results.*.db")}
        self.assertEqual(remaining, {f"cats-results.{ids[1]}.db", f"cats-results.{ids[2]}.db"})

    def _marker_files(self, c):
        return sorted(c.results_dir.glob("*.running"))

    def test_the_in_progress_marker_is_held_until_execute_returns(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        with tempfile.TemporaryDirectory() as d:
            seen = Path(d) / "seen.txt"
            hook = f"ls .local/cats/results > {seen}"  # hooks run in the repo root
            c = self._config(CONFIG.replace("identities:", f'hooks:\n  post_run: "{hook}"\nidentities:'))
            result = run.execute(c)
            # still held, and for this run only, when the post_run hook ran, after the stamp
            self.assertIn(f"cats-results.{result.run_id}.running", seen.read_text().split())
        self.assertEqual(self._marker_files(c), [])

    def test_the_marker_is_gone_after_a_failed_post_run_hook(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", 'hooks:\n  post_run: "exit 6"\nidentities:'))
        with self.assertLogs(run.__name__, level="WARNING"):
            run.execute(c)
        self.assertEqual(self._marker_files(c), [])

    def test_the_marker_is_gone_after_a_run_that_raises(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", 'hooks:\n  pre_run: "exit 5"\nidentities:'))
        with self.assertRaises(run.HookError):
            run.execute(c)
        self.assertEqual(self._marker_files(c), [])

    def test_a_run_started_earlier_and_still_in_progress_is_not_pruned(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "keep_runs: 1\nidentities:"))
        step_clock(self)
        older = "20200101T000000Z-aaaaaa"
        c.results_dir.mkdir(parents=True)
        make_db(c.results_dir / f"cats-results.{older}.db", run_id=older, finished=False)
        stamped = "20200102T000000Z-bbbbbb"
        make_db(c.results_dir / f"cats-results.{stamped}.db", run_id=stamped)
        (c.results_dir / f"cats-results.{stamped}.running").touch()

        result = run.execute(c)

        self.assertEqual(result.pruned, [])
        self.assertEqual(result.pruned_bytes, 0)
        self.assertTrue((c.results_dir / f"cats-results.{older}.db").exists())
        self.assertTrue((c.results_dir / f"cats-results.{stamped}.db").exists())

    def test_the_dry_run_and_the_real_pass_share_one_clock(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "keep_runs: 1\nidentities:"))
        step_clock(self)
        run.execute(c)
        nows = []
        real = run.prune_run_dbs

        def spy(*args, **kwargs):
            nows.append(kwargs.get("now"))
            return real(*args, **kwargs)

        with mock.patch.object(run, "prune_run_dbs", spy):
            result = run.execute(c)
        self.assertEqual(len(nows), 2)
        self.assertIsNotNone(nows[0])
        self.assertEqual(nows[0], nows[1])
        self.assertGreater(result.pruned_bytes, 0)

    def test_a_database_another_prune_removed_first_counts_zero_bytes(self):
        self.assertEqual(run._size_or_zero(Path(tempfile.gettempdir()) / "no-such-file-159"), 0)

    def test_no_prune_flag_skips_pruning_for_this_invocation(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "keep_runs: 1\nidentities:"))
        step_clock(self)
        run.execute(c)

        result = run.execute(c, no_prune=True)

        self.assertEqual(result.pruned, [])
        self.assertEqual(len(list(c.results_dir.glob("cats-results.*.db"))), 2)

    def test_keep_runs_zero_disables_pruning(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "keep_runs: 0\nidentities:"))
        step_clock(self)
        for _ in range(3):
            result = run.execute(c)

        self.assertEqual(result.pruned, [])
        self.assertEqual(len(list(c.results_dir.glob("cats-results.*.db"))), 3)

    def test_run_id_is_the_resolvers_and_names_every_file(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config(CONFIG.replace("identities:", "retain_raw_report: true\nidentities:"))
        result = run.execute(c)
        self.assertTrue(runfiles.is_run_id(result.run_id))
        self.assertEqual(result.db_path, c.results_dir / f"cats-results.{result.run_id}.db")
        self.assertEqual(result.report_dir, c.results_dir / f"cats-report.{result.run_id}.raw")
        self.assertTrue(result.report_dir.is_dir())
        conn = sqlite3.connect(result.db_path)
        try:
            self.assertEqual(conn.execute("SELECT run_id FROM run_meta").fetchone()[0], result.run_id)
        finally:
            conn.close()
        records = list(
            Path(tempfile.gettempdir()).glob(f"estack-*/runs/{result.run_id}/plugin.test-api-fuzzing.*.json")
        )
        self.assertEqual(len(records), 1)

    def test_two_runs_in_one_second_get_different_ids_and_overwrite_nothing(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c = self._config()
        instant = datetime(2026, 7, 26, 22, 0, 0, tzinfo=UTC)
        with mock.patch.object(runfiles, "_now", lambda: instant):
            first = run.execute(c)
            before = first.db_path.read_bytes()
            second = run.execute(c)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(first.db_path.read_bytes(), before)
        self.assertTrue(second.db_path.exists())

    def test_a_failed_preflight_opens_no_run_and_creates_no_results_directory(self):
        c = self._config()  # no fake cats on PATH: preflight fails
        with (
            mock.patch.object(run, "preflight", side_effect=run.PreflightError("not ready")),
            self.assertRaises(run.PreflightError),
        ):
            run.execute(c)
        self.assertEqual(list(Path(tempfile.gettempdir()).glob("estack-*/runs/*")), [])
        self.assertFalse((c.repo_root / ".local" / "cats" / "results").exists())

    def test_headers_file_lives_in_the_run_scratch_and_is_removed(self):
        seen = Path(self.bindir) / "headers-arg"
        script = (
            _FAKE_CATS_RUN
            + f"""
for arg in "$@"; do
  case "$arg" in
    --headers=*) printf '%s' "${{arg#--headers=}}" > {seen} ;;
  esac
done
"""
        )
        _with_fake_cats(Path(self.bindir), script)
        c = self._config()
        result = run.execute(c)
        path = Path(seen.read_text())
        self.assertEqual(path.name, "cats-headers.yml")
        self.assertEqual(path.parent.name, "run")
        self.assertEqual(path.parent.parent.name, "work")
        self.assertEqual(path.parent.parent.parent.name, result.run_id)
        self.assertFalse(path.exists())

    def _latest_after_good_run(self, c):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        step_clock(self)
        good = run.execute(c)
        latest = c.results_dir / "latest.db"
        self.assertEqual(os.readlink(latest), good.db_path.name)
        return good

    def test_contaminated_run_leaves_latest_db_on_the_good_run(self):
        c = self._config()
        good = self._latest_after_good_run(c)
        _with_fake_cats(Path(self.bindir), _FAKE_CONTAMINATED)
        bad = run.execute(c)
        self.assertTrue(bad.contaminated)
        self.assertNotEqual(bad.db_path, good.db_path)
        self.assertTrue(bad.db_path.exists())
        self.assertEqual(os.readlink(c.results_dir / "latest.db"), good.db_path.name)

    def test_classify_failure_leaves_latest_db_on_the_good_run_and_keeps_the_partial_database(self):
        c = self._config()
        good = self._latest_after_good_run(c)
        with mock.patch.object(run, "classify_db", side_effect=ClassifyError("boom")), self.assertRaises(ClassifyError):
            run.execute(c)
        self.assertEqual(os.readlink(c.results_dir / "latest.db"), good.db_path.name)
        partial = [p for p in c.results_dir.glob("cats-results.*.db") if p != good.db_path]
        self.assertEqual(len(partial), 1)

    def test_contaminated_run_does_not_prune(self):
        # A single connection-error (999) test with no other tests puts the
        # connection-error rate at 100%, over the default 1% threshold.
        c = self._config(CONFIG.replace("identities:", "keep_runs: 1\nidentities:"))
        step_clock(self)

        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        run.execute(c)

        _with_fake_cats(Path(self.bindir), _FAKE_CONTAMINATED)
        result = run.execute(c)

        self.assertTrue(result.contaminated)
        self.assertEqual(result.pruned, [])
        # the earlier clean run must survive — a contaminated run must never
        # delete history that might be needed to debug what went wrong
        self.assertEqual(len(list(c.results_dir.glob("cats-results.*.db"))), 2)


class TestOrphanReportPruning(unittest.TestCase):
    """#160: `execute` prunes raw reports of runs without a database, only behind the trust gate."""

    OLD = "20200101T000000Z-aaaaaa"

    def setUp(self):
        self.server = _LiveServer()
        self.addCleanup(self.server.stop)
        self.bindir = tempfile.mkdtemp()
        self._path_patch = mock.patch.dict(os.environ, {"PATH": f"{self.bindir}:{os.environ['PATH']}"})
        self._path_patch.start()
        self.addCleanup(self._path_patch.stop)

    def _config(self):
        body = CONFIG.replace("http://localhost:8080", self.server.url)
        c = make_config(self, body.replace("identities:", "keep_runs: 1\nidentities:"))
        step_clock(self)
        c.results_dir.mkdir(parents=True, exist_ok=True)
        raw = c.results_dir / f"cats-report.{self.OLD}.raw"
        raw.mkdir()
        (raw / "Test1.json").write_text("{}")
        old = time.time() - 25 * 3600
        os.utime(raw / "Test1.json", (old, old))
        os.utime(raw, (old, old))
        return c, raw

    def test_a_clean_run_removes_an_old_orphan_and_reports_it(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c, raw = self._config()
        result = run.execute(c)
        self.assertEqual(result.pruned_reports, [raw])
        self.assertFalse(raw.exists())

    def test_the_database_and_orphan_passes_share_one_clock(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c, _ = self._config()
        with (
            mock.patch.object(run, "prune_run_dbs", wraps=run.prune_run_dbs) as dbs,
            mock.patch.object(run, "prune_orphan_reports", wraps=run.prune_orphan_reports) as orphans,
        ):
            run.execute(c)
        moments = {call.kwargs.get("now") for call in [*dbs.call_args_list, *orphans.call_args_list]}
        self.assertEqual(len(moments), 1)
        self.assertIsNotNone(moments.pop())

    def test_a_contaminated_run_removes_no_orphan(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CONTAMINATED)
        c, raw = self._config()
        result = run.execute(c)
        self.assertTrue(result.contaminated)
        self.assertEqual(result.pruned_reports, [])
        self.assertTrue(raw.is_dir())

    def test_a_skip_parse_run_removes_no_orphan(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c, raw = self._config()
        result = run.execute(c, skip_parse=True)
        self.assertEqual(result.pruned_reports, [])
        self.assertTrue(raw.is_dir())

    def test_no_prune_removes_no_orphan(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        c, raw = self._config()
        self.assertEqual(run.execute(c, no_prune=True).pruned_reports, [])
        self.assertTrue(raw.is_dir())

    def _leftover_calls(self, *, keep_runs=1, **execute_kwargs):
        body = CONFIG.replace("http://localhost:8080", self.server.url)
        c = make_config(self, body.replace("identities:", f"keep_runs: {keep_runs}\nidentities:"))
        step_clock(self)
        with mock.patch.object(run, "prune_leftovers", wraps=run.prune_leftovers) as leftovers:
            run.execute(c, **execute_kwargs)
        return leftovers.call_count

    def test_a_clean_run_prunes_leftovers_once(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        self.assertEqual(self._leftover_calls(), 1)

    def test_no_prune_does_not_prune_leftovers(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        self.assertEqual(self._leftover_calls(no_prune=True), 0)

    def test_keep_runs_zero_does_not_prune_leftovers(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        self.assertEqual(self._leftover_calls(keep_runs=0), 0)

    def test_a_contaminated_run_does_not_prune_leftovers(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CONTAMINATED)
        self.assertEqual(self._leftover_calls(), 0)

    def test_a_skip_parse_run_does_not_prune_leftovers(self):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        self.assertEqual(self._leftover_calls(skip_parse=True), 0)


class TestStaleHeaders(unittest.TestCase):
    """A starting run removes the token-bearing headers files that earlier runs of this target left behind (#160)."""

    def setUp(self):
        self.server = _LiveServer()
        self.addCleanup(self.server.stop)
        self.bindir = tempfile.mkdtemp()
        self._path_patch = mock.patch.dict(os.environ, {"PATH": f"{self.bindir}:{os.environ['PATH']}"})
        self._path_patch.start()
        self.addCleanup(self._path_patch.stop)

    def _config(self):
        return make_config(self, CONFIG.replace("http://localhost:8080", self.server.url))

    SECRET = "Bearer sweep-secret-token"

    def _earlier_run(self, c, *, age_seconds, repo_root=None):
        earlier = runfiles.open_run(
            repo_root or c.repo_root,
            skill="test-api-fuzzing:run",
            script=Path(run.__file__).resolve().parent.parent / "cats_tool.py",
        )
        path = runfiles.scratch(earlier, "run") / "cats-headers.yml"
        path.write_text(f"all:\n  Authorization: {self.SECRET}\n")
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return earlier, path

    def _execute(self, c):
        _with_fake_cats(Path(self.bindir), _FAKE_CATS_RUN)
        return run.execute(c)

    @staticmethod
    def _refuse_unlink_of(path):
        """A replacement for Path.unlink that raises PermissionError for *path* only."""
        real_unlink = Path.unlink

        def refuse(self_path, *args, **kwargs):
            if self_path == path:
                raise PermissionError("denied")
            return real_unlink(self_path, *args, **kwargs)

        return refuse

    def _age(self, path, *, follow_symlinks=True):
        stamp = time.time() - 2 * 86400
        os.utime(path, (stamp, stamp), follow_symlinks=follow_symlinks)

    def test_a_two_day_old_file_with_nothing_in_the_results_directory_is_removed(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        self._execute(c)
        self.assertFalse(path.exists())

    def test_a_file_written_a_minute_ago_is_kept(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=60)
        self._execute(c)
        self.assertTrue(path.exists())

    def test_an_old_file_of_a_run_whose_raw_report_changed_a_minute_ago_is_kept(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=2 * 86400)
        c.results_dir.mkdir(parents=True, exist_ok=True)
        raw = runfiles.sealed_path(earlier, results.RAW_KEY)
        raw.mkdir()
        stamp = time.time() - 60
        os.utime(raw, (stamp, stamp))
        self._execute(c)
        self.assertTrue(path.exists())

    def test_a_file_in_a_run_of_another_target_is_kept(self):
        c = self._config()
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", other], check=True)
            _, path = self._earlier_run(c, age_seconds=2 * 86400, repo_root=Path(other).resolve())
            self._execute(c)
            self.assertTrue(path.exists())

    def test_a_link_named_like_a_headers_file_is_never_followed(self):
        c = self._config()
        earlier, _ = self._earlier_run(c, age_seconds=2 * 86400)
        victim = Path(self.bindir) / "victim"
        victim.write_text("keep")
        link = runfiles.scratch(earlier, "run") / "cats-headers-link.yml"
        link.symlink_to(victim)
        self._age(link, follow_symlinks=False)  # old enough that may_be_running would not spare it
        self._execute(c)
        self.assertTrue(victim.exists())
        self.assertTrue(link.is_symlink())

    def test_an_aged_directory_named_like_a_headers_file_is_left_with_its_contents(self):
        c = self._config()
        earlier, _ = self._earlier_run(c, age_seconds=2 * 86400)
        folder = runfiles.scratch(earlier, "run") / "cats-headers-dir"
        folder.mkdir()
        child = folder / "child"
        child.write_text("keep")
        self._age(child)
        self._age(folder)
        self._execute(c)
        self.assertTrue(folder.is_dir())
        self.assertTrue(child.exists())

    def test_only_cats_headers_names_are_removed(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=2 * 86400)
        other = runfiles.scratch(earlier, "run") / "notes.txt"
        other.write_text("keep")
        self._age(other)
        self._execute(c)
        self.assertFalse(path.exists())
        self.assertTrue(other.exists())

    def test_a_dead_runs_file_changed_a_minute_ago_is_removed_at_once(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=60)
        lock = runfiles.scratch(earlier, "run") / run.LOCK_NAME
        reap(hold_lock(lock))  # a real process took the lock and was SIGKILLed
        self._execute(c)
        self.assertFalse(path.exists())
        self.assertTrue(lock.exists())

    def test_a_run_whose_flock_failed_leaves_no_lock_so_the_next_sweep_keeps_its_fresh_headers(self):
        for exc in (BlockingIOError(errno.EWOULDBLOCK, "busy"), OSError(errno.ENOLCK, "no locks")):
            with self.subTest(errno=exc.errno):
                c = self._config()
                earlier, path = self._earlier_run(c, age_seconds=5)
                scratch = runfiles.scratch(earlier, "run")

                def flock(_fd, _op, exc=exc):
                    raise exc

                with mock.patch.object(run.fcntl, "flock", flock), self.assertLogs("catslib.runner", "WARNING"):
                    self.assertIsNone(run._hold_run_lock(scratch))
                self._execute(c)
                self.assertTrue(path.exists())  # seconds old and no lock to ask: the 24-hour rule keeps it

    def test_a_live_runs_file_is_kept_even_when_everything_is_old(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=25 * 3600)
        child = hold_lock(runfiles.scratch(earlier, "run") / run.LOCK_NAME)
        try:
            self._execute(c)
            self.assertTrue(path.exists())
        finally:
            reap(child)

    def test_without_a_lock_file_the_age_rule_applies(self):
        c = self._config()
        _, recent = self._earlier_run(c, age_seconds=3600)
        self._execute(c)
        self.assertTrue(recent.exists())
        c2 = self._config()
        _, old = self._earlier_run(c2, age_seconds=25 * 3600)
        self._execute(c2)
        self.assertFalse(old.exists())

    def test_a_symlinked_lock_file_counts_as_no_lock_file(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=60)
        target = Path(self.bindir) / "target"
        target.write_text("")
        (runfiles.scratch(earlier, "run") / run.LOCK_NAME).symlink_to(target)
        self._execute(c)
        self.assertTrue(path.exists())  # one minute old, no usable lock: kept

    def test_the_sweep_never_removes_the_lock_file(self):
        c = self._config()
        earlier, _ = self._earlier_run(c, age_seconds=2 * 86400)
        lock = runfiles.scratch(earlier, "run") / run.LOCK_NAME
        lock.write_text("")
        self._age(lock)
        self._execute(c)
        self.assertTrue(lock.exists())

    def test_a_second_run_started_while_the_first_holds_its_lock_sweeps_nothing_of_it(self):
        c = self._config()
        first = runfiles.open_run(
            c.repo_root,
            skill="test-api-fuzzing:run",
            script=Path(run.__file__).resolve().parent.parent / "cats_tool.py",
        )
        scratch = runfiles.scratch(first, "run")
        fd = run._hold_run_lock(scratch)
        self.assertIsNotNone(fd)
        try:
            headers = scratch / "cats-headers.yml"
            headers.write_text("all: {}\n")
            self._execute(c)
            self.assertTrue(headers.exists())
        finally:
            os.close(fd)

    def test_without_fcntl_the_age_rule_applies_and_execute_still_runs(self):
        c = self._config()
        earlier, path = self._earlier_run(c, age_seconds=60)
        reap(hold_lock(runfiles.scratch(earlier, "run") / run.LOCK_NAME))
        with mock.patch.object(run, "fcntl", None), self.assertLogs("catslib.runner", level="WARNING"):
            result = self._execute(c)
        self.assertTrue(result.db_path.exists())
        self.assertTrue(path.exists())  # a dead run is not recognised without fcntl: one minute old, kept

    def test_the_lock_is_held_while_cats_runs_and_the_child_inherited_it(self):
        c = self._config()
        answer = Path(self.bindir) / "answer"
        probe = (
            f'"{sys.executable}" -c "import sys; sys.path.insert(0, sys.argv[1]); '
            "from catslib import runner; print(runner._run_is_dead(__import__('pathlib').Path('.')))\" "
            f'"{Path(run.__file__).resolve().parent.parent}" > "{answer}"\n'
        )
        _with_fake_cats(Path(self.bindir), probe + _FAKE_CATS_RUN)
        seen = {}
        real_hold, real_write = run._hold_run_lock, run.write_headers_file
        order = []

        def hold(scratch):
            order.append("lock")
            fd = real_hold(scratch)
            seen["lock"] = scratch / run.LOCK_NAME
            return fd

        def write(*args, **kwargs):
            order.append("headers")
            return real_write(*args, **kwargs)

        with (
            mock.patch.object(run, "_hold_run_lock", hold),
            mock.patch.object(run, "write_headers_file", write),
        ):
            run.execute(c)
        self.assertEqual(answer.read_text().strip(), "False")
        self.assertEqual(order, ["lock", "headers"])
        self.assertIs(run._run_is_dead(seen["lock"].parent), True)
        self.assertEqual(stat.S_IMODE(seen["lock"].stat().st_mode), 0o600)

    def test_the_lock_outlives_a_killed_run_while_the_fake_cats_it_started_lives(self):
        c = self._config()
        marks = Path(self.bindir)
        _with_fake_cats(
            marks,
            f'pwd -P > "{marks}/scratch.tmp"; echo $$ > "{marks}/pid"; mv "{marks}/scratch.tmp" "{marks}/scratch"\n'
            "exec sleep 120\n",
        )
        driver = (
            "import sys; from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])\n"
            "from catslib import config, runner\n"
            "runner.execute(config.load_config(Path(sys.argv[3])), skip_parse=True)\n"
        )
        runner_dir = str(Path(run.__file__).resolve().parent.parent)
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                driver,
                runner_dir,
                str(Path(__file__).resolve().parent),
                str(c.repo_root / ".local" / "cats" / "config.yaml"),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cats_pid = None
        try:
            deadline = time.time() + 30
            while not (marks / "scratch").exists() and time.time() < deadline:
                self.assertIsNone(child.poll(), "the run exited before the fake CATS started")
                time.sleep(0.05)
            self.assertTrue((marks / "scratch").exists(), "the fake CATS never started")
            scratch = Path((marks / "scratch").read_text().strip())
            cats_pid = int((marks / "pid").read_text())
            child.kill()
            child.wait()
            os.kill(cats_pid, 0)  # the fake CATS is still alive
            self.assertIs(run._run_is_dead(scratch), False)
            os.kill(cats_pid, signal.SIGKILL)
            cats_pid = None
            deadline = time.time() + 10
            while run._run_is_dead(scratch) is not True and time.time() < deadline:
                time.sleep(0.05)
            self.assertIs(run._run_is_dead(scratch), True)
        finally:
            child.kill()
            child.wait()
            if cats_pid is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(cats_pid, signal.SIGKILL)

    def _current_run(self, c):
        return runfiles.open_run(
            c.repo_root,
            skill="test-api-fuzzing:run",
            script=Path(run.__file__).resolve().parent.parent / "cats_tool.py",
        )

    def test_a_listing_failure_of_the_runs_returns_nothing_and_does_not_raise(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        current = self._current_run(c)
        with mock.patch.object(runfiles, "sibling_scratch", side_effect=runfiles.RunFilesError("boom")):
            self.assertEqual(run.sweep_stale_headers(current, c.results_dir), [])
        self.assertTrue(path.exists())

    def test_a_scratch_directory_that_cannot_be_listed_is_skipped_and_does_not_raise(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        current = self._current_run(c)
        siblings = runfiles.sibling_scratch(current, "run")
        self.assertEqual(len(siblings), 1)  # the sweep has something to list
        real_listdir = os.listdir

        def listdir(where="."):
            if Path(where) == siblings[0][1]:
                raise OSError("denied")
            return real_listdir(where)

        with mock.patch.object(os, "listdir", listdir):
            self.assertEqual(run.sweep_stale_headers(current, c.results_dir), [])
        self.assertTrue(path.exists())

    def test_an_unremovable_file_neither_raises_nor_stops_the_campaign(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        with mock.patch.object(Path, "unlink", self._refuse_unlink_of(path)):
            result = self._execute(c)
        self.assertTrue(result.db_path.exists())
        self.assertTrue(path.exists())

    def test_the_removed_files_content_never_reaches_the_log(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        with (
            mock.patch.object(Path, "unlink", self._refuse_unlink_of(path)),
            self.assertLogs("catslib.runner", level="DEBUG") as logs,
        ):
            self._execute(c)
        self.assertTrue(any(str(path) in line for line in logs.output))
        self.assertNotIn(self.SECRET, "\n".join(logs.output))
        self.assertNotIn("sweep-secret-token", "\n".join(logs.output))

    def test_a_file_another_run_removed_first_is_silent_and_not_kept(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        current = self._current_run(c)
        real = results.may_be_running

        def lose_the_race(*args, **kwargs):
            verdict = real(*args, **kwargs)
            path.unlink()
            return verdict

        with (
            mock.patch.object(results, "may_be_running", lose_the_race),
            self.assertNoLogs("catslib.runner", level="WARNING"),
        ):
            run.sweep_stale_headers(current, c.results_dir)
        self.assertFalse(path.exists())

    def test_each_removed_file_is_logged_by_path_only(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=2 * 86400)
        with self.assertLogs("catslib.runner", level="INFO") as logs:
            self._execute(c)
        self.assertIn(f"INFO:catslib.runner:removed stale headers file {path}", logs.output)
        self.assertNotIn("sweep-secret-token", "\n".join(logs.output))

    def test_nothing_removed_logs_no_sweep_line(self):
        c = self._config()
        _, path = self._earlier_run(c, age_seconds=60)
        with self.assertLogs("catslib.runner", level="INFO") as logs:
            self._execute(c)
        self.assertTrue(path.exists())
        self.assertFalse(any("removed stale headers file" in line for line in logs.output))


class TestRunLock(unittest.TestCase):
    """The liveness lock (#164): real child processes hold and lose it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.lock = self.dir / run.LOCK_NAME

    def test_the_helper_holds_the_lock_while_it_lives_and_drops_it_when_killed(self):
        child = hold_lock(self.lock)
        try:
            self.assertIs(run._run_is_dead(self.dir), False)
            child.kill()
            child.wait()
            self.assertIs(run._run_is_dead(self.dir), True)
        finally:
            reap(child)

    def test_a_missing_lock_file_is_unknown(self):
        self.assertIsNone(run._run_is_dead(self.dir))

    def test_a_symlinked_lock_file_is_unknown(self):
        target = self.dir / "target"
        target.write_text("")
        self.lock.symlink_to(target)
        self.assertIsNone(run._run_is_dead(self.dir))

    def test_a_directory_named_like_the_lock_is_unknown(self):
        self.lock.mkdir()
        self.assertIsNone(run._run_is_dead(self.dir))

    def test_without_fcntl_nothing_is_known_and_nothing_is_held(self):
        with mock.patch.object(run, "fcntl", None), self.assertLogs("catslib.runner", level="WARNING") as logs:
            self.assertIsNone(run._run_is_dead(self.dir))
            self.assertIsNone(run._hold_run_lock(self.dir))
        self.assertTrue(any(str(self.lock) in line for line in logs.output))

    def test_holding_the_lock_makes_the_run_alive_and_closing_it_makes_it_dead(self):
        fd = run._hold_run_lock(self.dir)
        self.assertIsNotNone(fd)
        try:
            self.assertIs(run._run_is_dead(self.dir), False)
            self.assertEqual(stat.S_IMODE(self.lock.stat().st_mode), 0o600)
            self.assertTrue(os.get_inheritable(fd))
        finally:
            os.close(fd)
        self.assertIs(run._run_is_dead(self.dir), True)

    def test_a_lock_holder_that_never_starts_fails_the_helper_instead_of_hanging(self):
        import cats_fixtures

        with (
            mock.patch.object(cats_fixtures, "_HOLD_LOCK_CHILD", "import time; time.sleep(60)"),
            mock.patch.object(cats_fixtures, "HOLD_LOCK_TIMEOUT", 0.5),
            self.assertRaisesRegex(RuntimeError, "did not start"),
        ):
            hold_lock(self.lock)

    def test_a_lock_another_process_holds_is_not_waited_for_and_the_run_goes_unlocked(self):
        child = hold_lock(self.lock)

        def hung(*_args):
            raise AssertionError("_hold_run_lock blocked on a lock another process holds")

        previous = signal.signal(signal.SIGALRM, hung)
        signal.alarm(5)
        try:
            with self.assertLogs("catslib.runner", level="WARNING") as logs:
                self.assertIsNone(run._hold_run_lock(self.dir))
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            reap(child)
        self.assertTrue(any(str(self.lock) in line for line in logs.output))

    def _failing_flock(self, exc):
        def flock(_fd, _op):
            raise exc

        return mock.patch.object(run.fcntl, "flock", flock)

    def test_a_flock_that_fails_leaves_no_lock_file_so_the_sweep_uses_the_age_rule(self):
        for exc in (BlockingIOError(errno.EWOULDBLOCK, "busy"), OSError(errno.ENOLCK, "no locks")):
            with self.subTest(exc=type(exc).__name__, errno=exc.errno):
                self.lock.unlink(missing_ok=True)
                with self._failing_flock(exc), self.assertLogs("catslib.runner", level="WARNING"):
                    self.assertIsNone(run._hold_run_lock(self.dir))
                self.assertFalse(self.lock.exists())
                self.assertIsNone(run._run_is_dead(self.dir))

    def test_a_lock_file_that_was_already_there_is_kept_when_flock_fails(self):
        self.lock.write_text("")
        with (
            self._failing_flock(BlockingIOError(errno.EWOULDBLOCK, "busy")),
            self.assertLogs("catslib.runner", "WARNING"),
        ):
            self.assertIsNone(run._hold_run_lock(self.dir))
        self.assertTrue(self.lock.exists())

    def test_a_lock_file_that_is_a_link_is_not_followed_and_the_run_goes_unlocked(self):
        target = self.dir / "target"
        target.write_text("keep")
        self.lock.symlink_to(target)
        with self.assertLogs("catslib.runner", level="WARNING"):
            self.assertIsNone(run._hold_run_lock(self.dir))
        self.assertEqual(target.read_text(), "keep")


class TestHookOrder(unittest.TestCase):
    """pre_run must run before seed (#595): pre_run is where a repo clears what
    the previous campaign left behind, and seeding is itself a burst of API
    calls that should not run against exhausted state."""

    def _order(self, body_extra, **kw):
        calls = []
        c = make_config(self, CONFIG.replace("identities:", body_extra + "identities:"))
        with (
            mock.patch.object(run, "run_hook", side_effect=lambda n, *a, **k: calls.append(n)),
            mock.patch.object(run, "preflight"),
            mock.patch.object(run, "resolve_token", return_value="tok"),
            mock.patch.object(run, "subprocess") as sp,
        ):
            sp.run.return_value = mock.Mock(returncode=0)
            run.execute(c, skip_parse=True, **kw)
        return calls

    HOOKS = 'hooks:\n  seed: "true"\n  pre_run: "true"\n  post_run: "true"\n'

    def test_pre_run_precedes_seed(self):
        calls = self._order(self.HOOKS)
        self.assertEqual(calls[:2], ["pre_run", "seed"])

    def test_post_run_still_last(self):
        self.assertEqual(self._order(self.HOOKS)[-1], "post_run")

    def test_skip_seed_still_runs_pre_run(self):
        calls = self._order(self.HOOKS, skip_seed=True)
        self.assertIn("pre_run", calls)
        self.assertNotIn("seed", calls)


if __name__ == "__main__":
    unittest.main()
