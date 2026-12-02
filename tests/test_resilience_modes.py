# tests/test_resilience_modes.py
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from resiliencelib import modes as modes_mod
from resiliencelib.modes import (
    MODES_PATH,
    SCAN_KINDS,
    applicable_modes,
    load_modes,
)

APPROVED = [
    ("unavailable", ["service"]),
    ("error_response", ["service"]),
    ("high_latency", ["service", "network"]),
    ("low_throughput", ["service", "network"]),
    ("unreachable", ["network"]),
    ("unresolvable", ["network"]),
    ("authentication_failed", ["security"]),
    ("authorization_denied", ["security"]),
    ("insufficient_resource", ["platform"]),
    ("config_missing", ["config"]),
    ("config_invalid", ["config"]),
]


def names(rows):
    return [m["mode"] for m in rows]


class ModesTest(unittest.TestCase):
    def setUp(self):
        self.modes = load_modes()

    def test_vocabulary_is_the_approved_one(self):
        got = [(m["mode"], m["categories"]) for m in self.modes]
        self.assertEqual(got, APPROVED)

    def test_package_has_no_modes(self):
        self.assertEqual(applicable_modes(self.modes, "package", {}), [])
        data = json.loads(MODES_PATH.read_text(encoding="utf-8"))
        self.assertIn("package", data["excluded_categories"])

    def test_applicable_modes_by_category(self):
        counts = {c: len(applicable_modes(self.modes, c, {})) for c in ("service", "network", "security", "config")}
        self.assertEqual(counts, {"service": 4, "network": 4, "security": 2, "config": 2})

    def test_unknown_category_is_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            applicable_modes(self.modes, "bogus", {})
        self.assertIn("bogus", str(ctx.exception))

    def test_platform_kind_filter(self):
        self.assertEqual(
            names(applicable_modes(self.modes, "platform", {"kind": "memory"})),
            ["insufficient_resource"],
        )
        for kind in ("runtime-version", "os", "arch", "bogus"):
            self.assertEqual(applicable_modes(self.modes, "platform", {"kind": kind}), [])
        self.assertEqual(applicable_modes(self.modes, "platform", {}), [])

    def test_every_floor_kind_is_a_scanned_kind(self):
        scanned = {k for kinds in SCAN_KINDS.values() for k in kinds}
        for m in self.modes:
            self.assertTrue(set(m["floor_kinds"]) <= scanned, m["mode"])

    def _broken_document(self, document):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.json"
            p.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_modes(p)
        return str(ctx.exception)

    def _broken(self, mutate):
        data = json.loads(MODES_PATH.read_text(encoding="utf-8"))
        mutate(data)
        return self._broken_document(data)

    def test_malformed_table_is_rejected(self):
        msg = self._broken(lambda d: d["modes"].append(dict(d["modes"][0])))
        self.assertIn("unavailable", msg)
        msg = self._broken(lambda d: d["modes"][0].__setitem__("categories", ["nope"]))
        self.assertIn("unavailable", msg)
        self.assertIn("nope", msg)
        msg = self._broken(lambda d: d["modes"][2].__setitem__("condition_kinds", ["wat"]))
        self.assertIn("high_latency", msg)
        self.assertIn("wat", msg)
        msg = self._broken(lambda d: d["modes"][3].__setitem__("floor_kinds", ["zzz"]))
        self.assertIn("low_throughput", msg)
        self.assertIn("zzz", msg)

    def test_malformed_rows_are_named_value_errors(self):
        cases = [
            (lambda d: d.__setitem__("modes", "x"), "mode table: 'modes' must be a list"),
            (lambda d: d["modes"].__setitem__(1, "row"), "mode table: modes[1] is not an object"),
            (lambda d: d["modes"][0].pop("categories"), "mode 'unavailable': missing 'categories'"),
            (lambda d: d["modes"][0].pop("mode"), "mode table: modes[0] has no 'mode' name"),
            (
                lambda d: d["modes"][0].__setitem__("floor_kinds", "metric"),
                "mode 'unavailable': 'floor_kinds' must be a list of strings",
            ),
            (
                lambda d: d["modes"][8].__setitem__("details_kinds", ["bogus"]),
                "mode 'insufficient_resource': unknown details kind 'bogus'",
            ),
            (
                lambda d: d["modes"][0].__setitem__("details_kinds", ["cpu"]),
                "mode 'unavailable': details_kinds applies only to a platform mode",
            ),
            (
                lambda d: d["modes"][8].__setitem__("details_kinds", []),
                "mode 'insufficient_resource': 'details_kinds' must not be empty",
            ),
            (
                lambda d: d["modes"][3].__setitem__("floor_kinds", ["validation"]),
                "mode 'low_throughput': unknown floor kind 'validation'",
            ),
        ]
        for mutate, message in cases:
            with self.subTest(message):
                self.assertIn(message, self._broken(mutate))

    def test_a_table_that_is_not_an_object_is_a_value_error(self):
        self.assertIn("mode table: expected an object", self._broken_document([]))

    def test_spec_mapping(self):
        bound = [m["mode"] for m in self.modes if "bound" in m["condition_kinds"]]
        self.assertEqual(bound, ["high_latency"])
        presence = [m["mode"] for m in self.modes if "presence" in m["condition_kinds"]]
        self.assertEqual(presence, ["unreachable", "unresolvable", "config_missing", "config_invalid"])

    def test_constants(self):
        self.assertEqual(modes_mod.CONDITION_KINDS, ("presence", "bound", "upstream_health"))
        self.assertEqual(modes_mod.CATEGORIES, ("config", "network", "platform", "security", "service"))


if __name__ == "__main__":
    unittest.main()
