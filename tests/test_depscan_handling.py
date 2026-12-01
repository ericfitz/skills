# tests/test_depscan_handling.py
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depscanlib.report import build_scan
from depscanlib.source import scan_source
from repowalk import walk_repo
from repobuilder import build_repo


def scan(files):
    with tempfile.TemporaryDirectory() as tmp:
        root = build_repo(tmp, files)
        paths, _ = walk_repo(root)
        return scan_source(root, paths)


def pairs(findings, key):
    return {(r["kind"], r["call"]) for r in findings[key]}


class TestLanguageSamples(unittest.TestCase):
    def test_go(self):
        findings, _ = scan(
            {
                "main.go": "package main\n"
                "reqs := promauto.NewCounterVec(opts, labels)\n"
                'm := otel.Meter("api")\n'
                'slog.Error("db down", "err", err)\n'
                'err := hystrix.Do("db", run, onFail)\n'
                "fb := fallback.WithResult(cached)\n"
            }
        )
        self.assertEqual(
            pairs(findings, "instrumentation_calls"),
            {("metric", "promauto.NewCounterVec"), ("metric", "otel.Meter"), ("log", "slog.Error")},
        )
        self.assertEqual(
            pairs(findings, "fallback_calls"), {("fallback", "hystrix.Do"), ("fallback", "fallback.WithResult")}
        )

    def test_python(self):
        findings, _ = scan(
            {
                "app.py": "from prometheus_client import Counter\n"
                'statsd.incr("db.errors")\n'
                "meter = metrics.get_meter(__name__)\n"
                'logger.exception("db down")\n'
                "@circuit(fallback_function=cached)\n"
            }
        )
        self.assertEqual(
            pairs(findings, "instrumentation_calls"),
            {
                ("metric", "prometheus_client"),
                ("metric", "statsd.incr"),
                ("metric", "get_meter"),
                ("log", "logger.exception"),
            },
        )
        self.assertEqual(pairs(findings, "fallback_calls"), {("fallback", "fallback_function")})

    def test_js_and_ts(self):
        body = (
            "import client from 'prom-client'\n"
            "const c = new client.Counter({ name: 'x' })\n"
            "logger.error('db down', err)\n"
            "breaker.fallback(() => cached)\n"
        )
        for name in ("a.js", "a.ts"):
            with self.subTest(file=name):
                findings, _ = scan({name: body})
                self.assertEqual(
                    pairs(findings, "instrumentation_calls"),
                    {("metric", "prom-client"), ("metric", "client.Counter"), ("log", "logger.error")},
                )
                self.assertEqual(pairs(findings, "fallback_calls"), {("fallback", "fallback")})


class TestRecords(unittest.TestCase):
    def test_records_file_line_and_language(self):
        findings, _ = scan({"svc/main.go": 'package main\n\nfunc f() {\n\tslog.Warn("x")\n}\n'})
        self.assertEqual(
            findings["instrumentation_calls"],
            [{"kind": "log", "call": "slog.Warn", "file": "svc/main.go", "line": 4, "language": "go"}],
        )

    def test_info_level_logs_are_not_matched(self):
        findings, _ = scan(
            {
                "a.go": 'slog.Info("x")\n',
                "a.py": 'logger.info("x")\n',
                "a.js": "console.log('x')\n",
            }
        )
        self.assertEqual(findings["instrumentation_calls"], [])

    def test_collections_counter_is_not_a_metric(self):
        findings, _ = scan({"a.py": "c = Counter(words)\n"})
        self.assertEqual(findings["instrumentation_calls"], [])

    def test_no_argument_text_is_recorded(self):
        findings, _ = scan({"a.py": 'logger.error("token hunter2")\n', "b.go": 'hystrix.Do("hunter2", a, b)\n'})
        self.assertEqual(len(findings["instrumentation_calls"]) + len(findings["fallback_calls"]), 2)
        self.assertNotIn("hunter2", json.dumps(findings))
        for key in ("instrumentation_calls", "fallback_calls"):
            for record in findings[key]:
                self.assertEqual(sorted(record), ["call", "file", "kind", "language", "line"])

    def test_skipped_languages_get_no_records(self):
        findings, skipped = scan({"a.rs": 'logger.error("x")\nhystrix.Do(a)\n'})
        self.assertEqual(findings["instrumentation_calls"], [])
        self.assertEqual(findings["fallback_calls"], [])
        self.assertEqual([(s["language"], s["count"]) for s in skipped], [("rust", 1)])

    def test_build_scan_tags_path_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"app/a.py": 'logger.error("x")\n', "tests/test_a.py": "x(fallback_function=f)\n"})
            result = build_scan(root)
        findings = result["findings"]
        self.assertEqual(findings["instrumentation_calls"][0]["path_class"], "first-party")
        self.assertEqual(findings["fallback_calls"][0]["path_class"], "test")


if __name__ == "__main__":
    unittest.main()
