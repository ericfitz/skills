# tests/test_resilience_references.py
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from depscanlib.alarms import ALARM_FORMATS, HEALTH_CHECK_FORMATS, TERRAFORM_ALARM_TYPES
from depscanlib.handling import FALLBACK_PATTERNS, INSTRUMENTATION_PATTERNS
from depscanlib.report import build_scan
from repobuilder import build_repo

REFERENCES = Path(__file__).resolve().parents[1] / "discover" / "references"
LANGUAGES = {"Go": "go", "Python": "python", "TypeScript / JavaScript": "js"}
TABLES = {"Instrumentation": INSTRUMENTATION_PATTERNS, "Fallback": FALLBACK_PATTERNS}

DOC_SAMPLES = {
    "Instrumentation": {
        "go": {
            "`prometheus.New*` / `promauto.New*` constructor (Counter, Gauge, Histogram, Summary, optional `Vec`)": (
                "reqs := promauto.NewCounterVec(opts, labels)"
            ),
            "`otel.Meter`": 'm := otel.Meter("api")',
            "error- or warn-level call on `slog`, `log`, `logger`, `zap`, `logrus` (`Error`, `Errorf`, `Errorw`, "
            "`Warn`, `Warnf`, `Warnw`, `Fatal`, `Fatalf`)": 'slog.Error("db down", "err", err)',
        },
        "python": {
            "`prometheus_client`": "from prometheus_client import Counter",
            "`statsd.incr`, `increment`, `gauge`, `timing`, `histogram`": 'statsd.incr("db.errors")',
            "`get_meter`": "meter = metrics.get_meter(__name__)",
            "`error`, `exception`, `warning`, `critical` on `logger`, `logging`, `log`": 'logger.exception("db down")',
        },
        "js": {
            "`prom-client`": "import client from 'prom-client'",
            "`new Counter`, `Gauge`, `Histogram`, `Summary`, optionally qualified": (
                "const c = new client.Counter({ name: 'x' })"
            ),
            "`error` or `warn` on `logger`, `log`, `console`": "logger.error('db down', err)",
        },
    },
    "Fallback": {
        "go": {
            "`hystrix.Do` / `hystrix.Go`": 'err := hystrix.Do("db", run, onFail)',
            "`fallback.<Constructor>` (failsafe-go)": "fb := fallback.WithResult(cached)",
        },
        "python": {"`fallback_function=` keyword": "@circuit(fallback_function=cached)"},
        "js": {"`.fallback(` method (opossum, cockatiel)": "breaker.fallback(() => cached)"},
    },
}


def doc_rows():
    """Return {(table, language): [(row cell, call, kind), ...]} from handling-signatures.md."""
    rows, key = {}, None
    text = (REFERENCES / "handling-signatures.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("## "):
            key = None
            table, _, heading = line[3:].partition(": ")
            if table in TABLES and heading.strip() in LANGUAGES:
                key = (table, LANGUAGES[heading.strip()])
                rows[key] = []
        elif key and line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 3 and cells[0] != "Pattern" and not set(cells[0]) <= {"-"}:
                rows[key].append((cells[0], cells[1].strip("`"), cells[2].strip("`")))
    return rows


def hits(table, language, sample):
    return [(kind, match.group(1)) for pattern, kind in TABLES[table][language] for match in pattern.finditer(sample)]


class TestHandlingSignaturesMatchCode(unittest.TestCase):
    def test_every_table_is_parsed(self):
        expected = {(table, lang) for table, by_lang in DOC_SAMPLES.items() for lang in by_lang}
        self.assertEqual(set(doc_rows()), expected)
        for rows in doc_rows().values():
            self.assertTrue(rows)

    def test_ts_aliases_js(self):
        for patterns in TABLES.values():
            self.assertIs(patterns["ts"], patterns["js"])

    def test_every_pattern_has_exactly_one_capture_group(self):
        for patterns in TABLES.values():
            for language, entries in patterns.items():
                for pattern, _ in entries:
                    with self.subTest(language=language, pattern=pattern.pattern):
                        self.assertEqual(pattern.groups, 1)

    def test_each_row_has_a_sample_and_each_sample_a_row(self):
        for (table, language), rows in doc_rows().items():
            with self.subTest(table=table, language=language):
                cells = [cell for cell, _, _ in rows]
                self.assertEqual(set(cells), set(DOC_SAMPLES[table][language]))
                self.assertEqual(len(cells), len(set(cells)))

    def test_each_row_sample_yields_exactly_its_call_and_kind(self):
        for (table, language), rows in doc_rows().items():
            for cell, call, kind in rows:
                with self.subTest(table=table, language=language, row=cell):
                    self.assertEqual(hits(table, language, DOC_SAMPLES[table][language][cell]), [(kind, call)])

    def test_every_pattern_is_documented_by_some_row(self):
        for (table, language), rows in doc_rows().items():
            with self.subTest(table=table, language=language):
                covered = set()
                for cell, _, _ in rows:
                    sample = DOC_SAMPLES[table][language][cell]
                    covered.update(i for i, (p, _) in enumerate(TABLES[table][language]) if p.search(sample))
                self.assertEqual(covered, set(range(len(TABLES[table][language]))))


class TestAlarmFormatsMatchCode(unittest.TestCase):
    def rows(self):
        rows, active = [], False
        text = (REFERENCES / "handling-signatures.md").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("## "):
                active = line[3:].strip() == "Alarm and health-check formats"
            elif active and line.startswith("|"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if cells[0] != "Format" and not set(cells[0]) <= {"-"}:
                    rows.append(cells)
        return rows

    def test_format_column_equals_code(self):
        self.assertEqual(sorted(r[0].strip("`") for r in self.rows()), sorted([*ALARM_FORMATS, *HEALTH_CHECK_FORMATS]))

    def test_terraform_resource_types_equal_code(self):
        row = next(r for r in self.rows() if r[0].strip("`") == "terraform")
        self.assertEqual(sorted(re.findall(r"`([a-z_]+)`", row[1])), sorted(TERRAFORM_ALARM_TYPES))


class TestComposeScanLimitsAreStated(unittest.TestCase):
    """Issue 130, Finding 23: the compose scan's coverage limits are documented, and they are real."""

    def test_limits_are_in_the_alarm_formats_section(self):
        text = (REFERENCES / "handling-signatures.md").read_text(encoding="utf-8")
        section = text.split("## Alarm and health-check formats", 1)[1]
        for needle in ("two-space", "quoted service name", "inline", "absent record"):
            self.assertIn(needle, section)

    def test_the_stated_misses_are_what_the_scan_does(self):
        cases = {
            "four-space indent": "services:\n    db:\n        image: p\n        healthcheck:\n            test: x\n",
            "quoted service name": 'services:\n  "db":\n    image: p\n    healthcheck:\n      test: x\n',
            "inline healthcheck": "services:\n  db:\n    image: p\n    healthcheck: {test: x}\n",
        }
        for label, compose in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                scan = build_scan(build_repo(tmp, {"docker-compose.yml": compose}))
                self.assertEqual(scan["findings"]["health_checks"], [])
                self.assertIn("compose-healthcheck", scan["coverage"]["alarm_formats"])


class TestRunningDiscovery(unittest.TestCase):
    def test_names_keys_and_the_absence_caveat(self):
        text = (REFERENCES / "running-discovery.md").read_text(encoding="utf-8")
        for key in ("alarm_defs", "health_checks", "instrumentation_calls", "fallback_calls", "alarm_formats"):
            self.assertIn(key, text)
        self.assertIn("alarm formats outside", text.split("What depscan does not extract", 1)[1])
        section = text.split("## Alarm and health-check evidence", 1)[1].split("\n## ", 1)[0]
        self.assertIn("A missing record means unconfirmed, never confirmed absence.", " ".join(section.split()))


class TestHandlingKnownOverMatches(unittest.TestCase):
    def test_known_over_matches_section_names_the_false_positives(self):
        text = (REFERENCES / "handling-signatures.md").read_text(encoding="utf-8")
        self.assertIn("## Known over-matches", text)
        section = text.split("## Known over-matches", 1)[1].split("\n## ", 1)[0]
        self.assertIn("new Counter(", section)
        self.assertIn("fallback_function=", section)


if __name__ == "__main__":
    unittest.main()
