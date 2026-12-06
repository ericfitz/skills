# tests/test_depmodel_validate.py
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "discover" / "scripts" / "validate.py"
sys.path.insert(0, str(REPO / "discover" / "scripts"))

sys.path.insert(0, str(REPO / "tests"))

import pytest
import runfiles
from runfiles_fixtures import foreign, install, new_run
from validate import validate as validate_instance

EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"


def run(contract, path):
    return subprocess.run([sys.executable, str(SCRIPT), contract, str(path)], capture_output=True, text=True)


def errors(result):
    """The violations from a failed run: one {"errors": [...]} object on stderr, nothing on stdout."""
    assert result.stdout == "", result.stdout
    return json.loads(result.stderr)["errors"]


class ValidateCliTest(unittest.TestCase):
    def test_valid_examples(self):
        for contract, name in (("discovery", "service"), ("synthesis", "synthesis")):
            with self.subTest(contract):
                self.assertEqual(run(contract, EXAMPLES / f"{name}.example.json").returncode, 0)

    def test_invalid_envelope_resolves_refs(self):
        doc = json.loads((EXAMPLES / "service.example.json").read_text())
        # error must come from inside the $ref'd service schema
        doc["categories"]["service"]["dependencies"][0].pop("name")
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps(doc))
            result = run("discovery", bad)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("name" in e for e in errors(result)))

    def test_stray_key_in_closed_object_fails(self):
        doc = json.loads((EXAMPLES / "synthesis.example.json").read_text())
        doc["graph"]["mermaid"] = "graph TD"
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps(doc))
            result = run("synthesis", bad)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("unexpected property 'mermaid'" in e for e in errors(result)))

    def service_doc_with(self, used_by):
        doc = json.loads((EXAMPLES / "service.example.json").read_text())
        doc["categories"]["service"]["dependencies"][0]["details"]["used_by"] = used_by
        return doc

    def run_doc(self, doc):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.json"
            path.write_text(json.dumps(doc))
            return run("discovery", path)

    def test_min_items_rejects_empty_evidence(self):
        result = self.run_doc(self.service_doc_with([{"component_id": "component:api", "evidence": []}]))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("at least 1" in e for e in errors(result)))

    def test_max_items_rejects_a_longer_array(self):
        schema = {"type": "array", "maxItems": 1}
        self.assertEqual(validate_instance(["a", "b"], schema), ["$: expected at most 1 item"])

    def test_max_items_accepts_the_limit(self):
        schema = {"type": "array", "maxItems": 1}
        self.assertEqual(validate_instance(["a"], schema), [])
        self.assertEqual(validate_instance([], {"type": "array", "maxItems": 0}), [])

    def test_used_by_extra_property_rejected(self):
        result = self.run_doc(
            self.service_doc_with([{"component_id": "component:api", "evidence": ["a.go:1"], "role": "x"}])
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("unexpected property 'role'" in e for e in errors(result)))

    def test_used_by_valid_entry_accepted(self):
        result = self.run_doc(self.service_doc_with([{"component_id": "component:api", "evidence": ["a.go:1"]}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unknown_contract(self):
        result = run("nope", EXAMPLES / "service.example.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unknown contract 'nope'", json.loads(result.stderr)["error"])

    def test_unreadable_file_is_a_json_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = run("discovery", Path(tmp) / "missing.json")
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json")
            invalid = run("discovery", broken)
        for result in (missing, invalid):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("cannot read", json.loads(result.stderr)["error"])

    def test_wrong_argument_count_is_a_json_error(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "discovery"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("usage", json.loads(result.stderr)["error"])


# ---- --run: the draft is validated and sealed; a sealed file is re-validated in place (#156) ----

ENVELOPE_KEYS = ("service", "package", "config", "security", "platform", "network")


def a_run(tmp_path, name="target"):
    target = tmp_path / name
    target.mkdir(exist_ok=True)
    return new_run(target)


def stamped(name, run, **changes):
    doc = json.loads((EXAMPLES / f"{name}.example.json").read_text())
    doc["run_id"] = run.run_id
    doc.update(changes)
    return doc


def draft_of(run, key, doc):
    path = runfiles.claim_draft(run, key)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def vrun(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def test_validate_seals_a_valid_draft(tmp_path):
    run = a_run(tmp_path)
    draft = draft_of(run, "service.json", stamped("service", run))
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 0, done.stderr
    assert not draft.exists()
    assert runfiles.sealed_path(run, "service.json").is_file()
    assert runfiles.read_json(run, "service.json")["run_id"] == run.run_id


def test_validate_leaves_an_invalid_draft_a_draft(tmp_path):
    run = a_run(tmp_path)
    doc = stamped("service", run)
    doc["categories"]["service"]["dependencies"][0].pop("name")
    draft = draft_of(run, "service.json", doc)
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 1, done.stderr
    assert any("name" in e for e in errors(done))
    assert draft.is_file()
    assert not runfiles.sealed_path(run, "service.json").exists()


def test_validate_revalidates_a_sealed_file_in_place(tmp_path):
    run = a_run(tmp_path)
    draft_of(run, "service.json", stamped("service", run))
    assert vrun("discovery", "--run", run.run_id, "service.json").returncode == 0
    sealed = runfiles.sealed_path(run, "service.json")
    assert vrun("discovery", "--run", run.run_id, "service.json").returncode == 0
    broken = json.loads(sealed.read_text())
    broken["categories"]["service"]["dependencies"][0].pop("name")
    sealed.write_text(json.dumps(broken), encoding="utf-8")
    before = sealed.read_bytes()
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 1, done.stderr
    assert sealed.read_bytes() == before
    assert not list(run.directory.glob("*.draft.*"))


def test_validate_rejects_a_draft_with_another_runs_id(tmp_path):
    run, other = a_run(tmp_path), a_run(tmp_path, "other")
    draft = draft_of(run, "service.json", stamped("service", other))
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert run.run_id in message and other.run_id in message
    assert draft.is_file() and not runfiles.sealed_path(run, "service.json").exists()


def test_validate_rejects_a_draft_with_no_run_id(tmp_path):
    run = a_run(tmp_path)
    doc = stamped("service", run)
    del doc["run_id"]
    draft_of(run, "service.json", doc)
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2 and run.run_id in json.loads(done.stderr)["error"]


def test_discovery_needs_a_key(tmp_path):
    run = a_run(tmp_path)
    done = vrun("discovery", "--run", run.run_id)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert all(f"{stem}.json" in message for stem in ENVELOPE_KEYS)


@pytest.mark.parametrize("key", ["synthesis.json", "stack.json", "depscan.json", "nonsense.json", "../service.json"])
def test_a_key_that_is_not_an_envelope_is_rejected_for_discovery(tmp_path, key):
    run = a_run(tmp_path)
    done = vrun("discovery", "--run", run.run_id, key)
    assert done.returncode == 2, done.stderr
    assert "service.json" in json.loads(done.stderr)["error"]


def test_neither_draft_nor_sealed_exits_2(tmp_path):
    run = a_run(tmp_path)
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2
    message = json.loads(done.stderr)["error"]
    assert "service" in message and run.run_id in message


def test_the_key_defaults_to_the_contract_name(tmp_path):
    run = a_run(tmp_path)
    draft_of(run, "synthesis.json", stamped("synthesis", run))
    done = vrun("synthesis", "--run", run.run_id)
    assert done.returncode == 0, done.stderr
    assert runfiles.sealed_path(run, "synthesis.json").is_file()


def test_a_cli_sealed_contract_is_revalidated_but_a_draft_is_left_to_runfiles_seal(tmp_path):
    run = a_run(tmp_path)
    draft_of(run, "stack.json", stamped("stack", run))
    done = vrun("stack", "--run", run.run_id)
    assert done.returncode == 2 and "runfiles.py seal" in json.loads(done.stderr)["error"]
    runfiles.seal(run, "stack.json")
    assert vrun("stack", "--run", run.run_id).returncode == 0


@pytest.mark.parametrize("run_id", ["../x", "", "latest", "20261206T141503Z-3FA9C1", "x\n"])
def test_a_run_value_that_is_not_an_id_is_rejected(run_id):
    done = vrun("discovery", "--run", run_id, "service.json")
    assert done.returncode == 2
    assert "error" in json.loads(done.stderr)


def test_an_unknown_run_exits_2():
    done = vrun("discovery", "--run", runfiles.EXAMPLE_RUN_ID, "service.json")
    assert done.returncode == 2
    assert "start a new run" in json.loads(done.stderr)["error"]


def test_a_foreign_sealed_file_is_rejected_in_place(tmp_path):
    run, other = a_run(tmp_path), a_run(tmp_path, "other")
    install(other, "service.json", stamped("service", other))
    foreign(run, other, "service.json")
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2
    message = json.loads(done.stderr)["error"]
    assert run.run_id in message and other.run_id in message


def test_an_envelope_of_another_category_is_rejected_for_the_key(tmp_path):
    run = a_run(tmp_path)
    draft = draft_of(run, "service.json", stamped("package", run))
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert "service" in message and "package" in message
    assert draft.is_file() and not runfiles.sealed_path(run, "service.json").exists()


def test_a_sealed_envelope_of_another_category_is_rejected_in_place(tmp_path):
    run = a_run(tmp_path)
    install(run, "service.json", stamped("package", run))
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2 and "package" in json.loads(done.stderr)["error"]


def test_an_envelope_with_two_categories_is_rejected(tmp_path):
    run = a_run(tmp_path)
    doc = stamped("service", run)
    doc["categories"]["package"] = stamped("package", run)["categories"]["package"]
    draft_of(run, "service.json", doc)
    done = vrun("discovery", "--run", run.run_id, "service.json")
    assert done.returncode == 2


def test_every_envelope_example_seals_under_its_own_key(tmp_path):
    run = a_run(tmp_path)
    for stem in ENVELOPE_KEYS:
        draft_of(run, f"{stem}.json", stamped(stem, run))
        assert vrun("discovery", "--run", run.run_id, f"{stem}.json").returncode == 0, stem


def test_the_old_form_still_validates_a_file(tmp_path):
    ok = vrun("discovery", EXAMPLES / "service.example.json")
    assert ok.returncode == 0, ok.stderr
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert vrun("discovery", bad).returncode == 1


def test_the_old_flags_still_pass_with_a_file(tmp_path):
    done = vrun("service", EXAMPLES / "service.example.json", "--personas", EXAMPLES / "personas.example.json")
    assert done.returncode == 2 and "not accepted" in json.loads(done.stderr)["error"]


if __name__ == "__main__":
    unittest.main()
