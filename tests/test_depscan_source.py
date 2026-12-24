# tests/test_depscan_source.py
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depscanlib.source import SOURCE_LANGUAGES, scan_source
from repowalk import walk_repo
from repobuilder import build_repo


def scan(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = build_repo(tmp, files)
        paths, _ = walk_repo(root)
        return scan_source(root, paths)


def names(findings, key):
    return sorted(item["name"] for item in findings[key])


def kinds(findings):
    return sorted({item["kind"] for item in findings["resilience_calls"]})


class TestEnvRefs(unittest.TestCase):
    def test_go_getenv_and_lookupenv(self):
        findings, _ = scan(
            {
                "main.go": 'package main\n\nfunc a() {\n\tx := os.Getenv("DATABASE_URL")\n'
                '\ty, ok := os.LookupEnv("REDIS_ADDR")\n}\n'
            }
        )
        self.assertEqual(names(findings, "env_refs"), ["DATABASE_URL", "REDIS_ADDR"])

    def test_python_environ_forms(self):
        findings, _ = scan(
            {
                "app.py": 'import os\nA = os.environ["DATABASE_URL"]\n'
                'B = os.environ.get("REDIS_ADDR")\nC = os.getenv("QUEUE_URL")\n'
            }
        )
        self.assertEqual(names(findings, "env_refs"), ["DATABASE_URL", "QUEUE_URL", "REDIS_ADDR"])

    def test_javascript_process_env_forms(self):
        findings, _ = scan({"server.js": 'const a = process.env.DATABASE_URL;\nconst b = process.env["REDIS_ADDR"];\n'})
        self.assertEqual(names(findings, "env_refs"), ["DATABASE_URL", "REDIS_ADDR"])

    def test_typescript_is_scanned_like_javascript(self):
        findings, _ = scan({"src/config.ts": "export const u = process.env.API_URL;\n"})
        self.assertEqual(names(findings, "env_refs"), ["API_URL"])

    def test_records_file_and_one_indexed_line(self):
        findings, _ = scan({"app.py": 'import os\n\nX = os.getenv("A_KEY")\n'})
        self.assertEqual(findings["env_refs"], [{"name": "A_KEY", "file": "app.py", "line": 3}])

    def test_same_name_twice_is_two_records(self):
        findings, _ = scan({"app.py": 'os.getenv("A")\nos.getenv("A")\n'})
        self.assertEqual(len(findings["env_refs"]), 2)

    def test_out_of_scope_language_yields_no_env_refs(self):
        findings, _ = scan({"main.rs": 'let x = std::env::var("DATABASE_URL");\n'})
        self.assertEqual(findings["env_refs"], [])

    def test_javascript_destructured_process_env(self):
        findings, _ = scan({"server.js": "const { DATABASE_URL, PORT } = process.env;\n"})
        self.assertEqual(names(findings, "env_refs"), ["DATABASE_URL", "PORT"])

    def test_javascript_optional_chaining_process_env(self):
        findings, _ = scan({"config.js": "const u = process.env?.FOO;\n"})
        self.assertEqual(names(findings, "env_refs"), ["FOO"])

    def test_python_bare_environ_imported_from_os(self):
        findings, _ = scan({"app.py": 'from os import environ\nX = environ.get("DB_URL")\n'})
        self.assertEqual(names(findings, "env_refs"), ["DB_URL"])


class TestResilienceCalls(unittest.TestCase):
    def test_go_context_with_timeout_and_deadline(self):
        findings, _ = scan(
            {
                "db.go": "ctx, cancel := context.WithTimeout(parent, 5*time.Second)\n"
                "ctx2, c2 := context.WithDeadline(parent, t)\n"
            }
        )
        self.assertEqual(kinds(findings), ["deadline", "timeout"])

    def test_go_struct_timeout_field(self):
        findings, _ = scan({"client.go": "c := &http.Client{Timeout: 3 * time.Second}\n"})
        self.assertIn("timeout", kinds(findings))

    def test_python_timeout_kwarg_and_retry_decorator(self):
        findings, _ = scan(
            {
                "client.py": "import requests\nfrom tenacity import retry\n\n"
                "@retry\ndef get():\n    return requests.get(url, timeout=5)\n"
            }
        )
        self.assertEqual(kinds(findings), ["retry", "timeout"])

    def test_javascript_abort_signal_and_axios_timeout(self):
        findings, _ = scan(
            {"api.ts": "const s = AbortSignal.timeout(2000);\nconst c = axios.create({ timeout: 3000 });\n"}
        )
        self.assertEqual(kinds(findings), ["timeout"])

    def test_circuit_breaker_libraries_are_recognised(self):
        findings, _ = scan(
            {
                "b.go": 'import "github.com/sony/gobreaker"\n',
                "b.py": "import pybreaker\n",
                "b.js": 'const CircuitBreaker = require("opossum");\n',
            }
        )
        by_file = {r["file"]: r["kind"] for r in findings["resilience_calls"]}
        self.assertEqual(by_file, {"b.go": "circuit-breaker", "b.py": "circuit-breaker", "b.js": "circuit-breaker"})

    def test_records_the_matched_text_verbatim_as_raw(self):
        findings, _ = scan({"db.go": "context.WithTimeout(parent, 5*time.Second)\n"})
        record = findings["resilience_calls"][0]
        self.assertIn("WithTimeout", record["raw"])
        self.assertEqual(record["file"], "db.go")
        self.assertEqual(record["line"], 1)
        self.assertEqual(record["language"], "go")

    def test_findings_are_sorted_by_file_then_line(self):
        """Feed an unsorted paths list directly: walk_repo already returns
        sorted paths, so routing through it would pass even if scan_source
        never sorted anything itself."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"b.py": "requests.get(u, timeout=1)\n", "a.py": "requests.get(u, timeout=2)\n"})
            findings, _ = scan_source(root, ["b.py", "a.py"])
        files = [r["file"] for r in findings["resilience_calls"]]
        self.assertEqual(files, ["a.py", "b.py"])

    def test_raw_is_capped_at_200_characters(self):
        """A minified bundle line can run tens of KB; raw must not carry
        that into the findings payload."""
        huge_line = 'const CircuitBreaker=require("opossum")' + ("x" * 40000)
        findings, _ = scan({"vendor.min.js": huge_line + "\n"})
        record = findings["resilience_calls"][0]
        self.assertEqual(len(record["raw"]), 200)

    def test_raw_is_cut_before_a_following_statement_on_the_same_line(self):
        findings, _ = scan({"a.js": 'const retry = require("p-retry"); const pw = "hunter2-secret";\n'})
        raw = findings["resilience_calls"][0]["raw"]
        self.assertNotIn("hunter2", raw)
        self.assertNotIn(";", raw)
        self.assertIn("p-retry", raw)

    def test_raw_is_cut_before_a_python_trailing_comment(self):
        findings, _ = scan({"a.py": "@retry(stop=3)  # token=abc123secret\n"})
        raw = findings["resilience_calls"][0]["raw"]
        self.assertNotIn("abc123", raw)
        self.assertEqual(raw, "@retry(stop=3)")

    def test_raw_is_cut_before_a_go_line_comment(self):
        findings, _ = scan({"a.go": 'import "github.com/sony/gobreaker" // key=sk-live-123\n'})
        raw = findings["resilience_calls"][0]["raw"]
        self.assertNotIn("sk-live", raw)
        self.assertNotIn("//", raw)
        self.assertIn("gobreaker", raw)

    def test_raw_is_cut_before_a_js_line_comment(self):
        findings, _ = scan({"a.js": 'const b = require("opossum") // pw=zzz\n'})
        self.assertNotIn("zzz", findings["resilience_calls"][0]["raw"])

    def test_timeout_raw_is_cut_before_a_trailing_comment(self):
        findings, _ = scan({"a.py": "requests.get(u, timeout=5 # secret\n"})
        self.assertNotIn("secret", findings["resilience_calls"][0]["raw"])

    def test_timeout_kwarg_not_confused_with_equality_check(self):
        findings, _ = scan({"app.py": "if timeout == 30:\n    pass\n"})
        self.assertEqual(kinds(findings), [])


class TestSkippedLanguages(unittest.TestCase):
    def test_out_of_scope_source_is_reported_not_silently_dropped(self):
        """D9: the gap must be visible in the contract."""
        _, skipped = scan({"main.rs": "fn main() {}\n", "lib.rs": "pub fn a() {}\n", "app.py": "x = 1\n"})
        self.assertEqual(
            skipped,
            [
                {
                    "reason": "env_refs and resilience_calls scanning covers go, js, python, and ts only",
                    "language": "rust",
                    "count": 2,
                }
            ],
        )

    def test_in_scope_only_repo_reports_nothing_skipped(self):
        _, skipped = scan({"app.py": "x = 1\n", "main.go": "package main\n"})
        self.assertEqual(skipped, [])

    def test_non_source_files_are_not_reported_as_skipped(self):
        _, skipped = scan({"README.md": "# hi\n", "data.json": "{}\n"})
        self.assertEqual(skipped, [])

    def test_the_three_in_scope_ecosystems_are_the_documented_ones(self):
        self.assertEqual(sorted(set(SOURCE_LANGUAGES.values())), ["go", "js", "python", "ts"])


def loads(files):
    findings, skipped = scan(files)
    return findings["dynamic_loads"], skipped


def sites(files):
    return [(r["call"], r["kind"], r["line"]) for r in loads(files)[0]]


class TestDynamicLoads(unittest.TestCase):
    def test_record_shape(self):
        records, _ = loads(
            {"app/plugins.py": 'import importlib\n\nmod = importlib.import_module("acme_plugins.csv")\n'}
        )
        self.assertEqual(
            records,
            [
                {
                    "kind": "dynamic-import",
                    "call": "importlib.import_module",
                    "file": "app/plugins.py",
                    "line": 3,
                    "language": "python",
                }
            ],
        )

    def test_python_forms(self):
        text = 'import importlib\nm = __import__(name)\nlib = ctypes.CDLL("libfoo.so")\nl2 = ctypes.cdll.LoadLibrary(path)\n'
        self.assertEqual(
            sites({"a.py": text}),
            [
                ("__import__", "dynamic-import", 2),
                ("CDLL", "native-library", 3),
                ("cdll.LoadLibrary", "native-library", 4),
            ],
        )

    def test_go_plugin_open(self):
        self.assertEqual(sites({"a.go": 'p, _ := plugin.Open("auth.so")\n'}), [("plugin.Open", "native-library", 1)])
        self.assertEqual(sites({"a.go": 'p, _ := myplugin.Open("x")\n'}), [])

    def test_js_computed_require_and_import(self):
        lines = [
            "const a = require(name);",
            'const b = require("./plugins/" + name);',
            "const c = require(`./plugins/${name}`);",
            "const d = await import(path);",
            "process.dlopen(module, filename);",
        ]
        got = sites({"a.js": "\n".join(lines) + "\n"})
        self.assertEqual(
            got,
            [
                ("require", "dynamic-import", 1),
                ("require", "dynamic-import", 2),
                ("require", "dynamic-import", 3),
                ("import", "dynamic-import", 4),
                ("process.dlopen", "native-library", 5),
            ],
        )
        self.assertEqual(len(sites({"b.js": 'const x = require("a"); const y = require(b);\n'})), 1)

    def test_js_static_forms_are_not_sites(self):
        lines = [
            'require("express")',
            "require('express')",
            "require(`express`)",
            "require( 'express' )",
            'import("./static.js")',
            "require.resolve(name)",
            "loader.require(name)",
            "foo = require(",
        ]
        self.assertEqual(sites({"a.js": "\n".join(lines) + "\n"}), [])

    def test_block_comment_before_a_literal_is_still_a_literal(self):
        self.assertEqual(sites({"a.js": 'const A = lazy(() => import(/* webpackChunkName: "x" */ "./a"));\n'}), [])
        self.assertEqual(len(sites({"b.js": "const A = import(/* note */ name);\n"})), 1)

    def test_space_before_the_paren_is_still_a_site(self):
        self.assertEqual(
            sites({"a.py": "m = importlib.import_module (x)\n"}), [("importlib.import_module", "dynamic-import", 1)]
        )
        self.assertEqual(sites({"A.java": 'Class.forName ("x");\n'}), [("Class.forName", "reflective-class", 1)])
        self.assertEqual(sites({"a.c": "h = dlopen (p, 0);\n"}), [("dlopen", "native-library", 1)])
        self.assertEqual(sites({"a.js": "const m = require (name);\n"}), [("require", "dynamic-import", 1)])

    def test_bare_import_module_and_windll(self):
        self.assertEqual(sites({"a.py": "m = import_module(name)\n"}), [("import_module", "dynamic-import", 1)])
        self.assertEqual(
            sites({"b.py": "m = importlib.import_module(name)\n"}), [("importlib.import_module", "dynamic-import", 1)]
        )
        self.assertEqual(sites({"c.py": "my_import_module(name)\nobj.import_module(name)\n"}), [])
        self.assertEqual(
            sites({"d.py": "l = ctypes.windll.LoadLibrary(p)\n"}), [("windll.LoadLibrary", "native-library", 1)]
        )

    def test_suffixes_outside_the_language_map_are_not_scanned(self):
        """`.kts`, `.cxx` and `.hh` stay unknown, so coverage.confidence is computed exactly as before (A1)."""
        records, skipped = loads(
            {"build.gradle.kts": "Class.forName(n)\n", "a.cxx": "dlopen(p, 0);\n", "a.hh": "dlopen(p, 0);\n"}
        )
        self.assertEqual((records, skipped), ([], []))

    def test_many_block_comments_do_not_backtrack_exponentially(self):
        line = "const m = require(" + "/**/" * 26 + "x)\n"
        start = time.process_time()
        got = sites({"a.js": line})
        self.assertLess(time.process_time() - start, 1.0)
        self.assertEqual(got, [("require", "dynamic-import", 1)])
        self.assertEqual(sites({"b.js": "require(" + "/**/" * 26 + '"x")\n'}), [])

    def test_unterminated_comment_and_quote_on_a_huge_line_stay_linear(self):
        """#129: each call site costs a constant, so a 200 KB line is not quadratic."""
        for unit in ("require(/*", 'require("', "import(`"):
            start = time.process_time()
            got = sites({"a.js": unit * (200_000 // len(unit)) + "\n"})
            self.assertLess(time.process_time() - start, 2.0, unit)
            self.assertEqual(len(got), 200_000 // len(unit), unit)

    def test_sites_after_a_long_minified_prefix_are_still_found(self):
        line = "var a=1;" * 20_000 + "require(n);\n"
        self.assertEqual(sites({"a.js": line}), [("require", "dynamic-import", 1)])

    def test_literal_over_the_bound_reads_as_computed(self):
        self.assertEqual(sites({"a.js": 'require("' + "a" * 600 + '")\n'}), [("require", "dynamic-import", 1)])
        self.assertEqual(sites({"b.js": 'require("' + "a" * 100 + '")\n'}), [])

    def test_typescript_is_scanned_like_javascript(self):
        self.assertEqual(sites({"a.ts": "const m = await import(p);\n"}), [("import", "dynamic-import", 1)])

    def test_jvm_and_c_sites_are_found_and_still_reported_skipped(self):
        files = {
            "Main.java": 'Class.forName("org.postgresql.Driver");\n',
            "Db.kt": "val c = DriverManager.getConnection(url)\nDriverManager.registerDriver(d)\n",
            "loader.c": 'void *h = dlopen("libfoo.so", RTLD_NOW);\nmy_dlopen(x);\n',
        }
        records, skipped = loads(files)
        got = sorted((r["file"], r["call"], r["kind"], r["line"]) for r in records)
        self.assertEqual(
            got,
            [
                ("Db.kt", "DriverManager.getConnection", "jdbc-driver", 1),
                ("Db.kt", "DriverManager.registerDriver", "jdbc-driver", 2),
                ("Main.java", "Class.forName", "reflective-class", 1),
                ("loader.c", "dlopen", "native-library", 1),
            ],
        )
        self.assertEqual({s["language"]: s["count"] for s in skipped}, {"c": 1, "java": 1, "kotlin": 1})

    def test_a_call_in_a_line_comment_is_not_a_site(self):
        files = {
            "a.ts": "// uses import (x)\nfoo(); // then require(name)\n",
            "b.py": "# importlib.import_module(name)\n",
            "c.go": "// plugin.Open(p)\n",
            "D.java": "// Class.forName(n)\n",
        }
        self.assertEqual(sites(files), [])

    def test_a_comment_marker_that_opens_no_comment_does_not_hide_a_call(self):
        files = {
            "a.js": 'get("//x"); require(n)\ns.replace(/\\//g, ""); require(n)\n  https://h/${await import(n)}\nrequire(n) // y\n',
            "b.py": 'f("#"); __import__(n)\n',
        }
        self.assertEqual([line for _, _, line in sites(files)], [1, 2, 3, 4, 1])

    def test_no_argument_text_is_recorded(self):
        records, _ = loads({"Db.java": 'DriverManager.getConnection(url, "user", "hunter2");\n'})
        blob = json.dumps(records)
        self.assertNotIn("hunter2", blob)
        self.assertNotIn('user"', blob)
        self.assertEqual(len(records), 1)
        for record in records:
            self.assertEqual(sorted(record), ["call", "file", "kind", "language", "line"])

    def test_out_of_scope_language_yields_no_dynamic_loads(self):
        self.assertEqual(loads({"main.rs": "dlopen(x)\n"})[0], [])

    def test_sorted_by_file_then_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"b.py": "__import__(n)\n", "a.py": "x = 1\n__import__(n)\n"})
            findings, _ = scan_source(root, ["b.py", "a.py"])
        self.assertEqual([(r["file"], r["line"]) for r in findings["dynamic_loads"]], [("a.py", 2), ("b.py", 1)])


if __name__ == "__main__":
    unittest.main()
