# tests/test_idmap_cli.py
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO / "discover" / "scripts"))

import runfiles
from runfiles_fixtures import install, new_run
from stderr_json import last_error

SCRIPT = REPO / "discover" / "scripts" / "idmap.py"
TMI = REPO / "tests" / "fixtures" / "dependency_model" / "topology_tmi.json"


class Result:
    """A finished idmap run: the process, the run, and the ids document it wrote (None when it wrote nothing)."""

    def __init__(self, process, run):
        self.process, self.run = process, run
        self.returncode, self.stderr = process.returncode, process.stderr
        path = runfiles.sealed_path(run, "ids.json")
        self.ids = json.loads(path.read_text()) if path.is_file() else None


def run_idmap(run, *flags):
    process = subprocess.run(
        [sys.executable, str(SCRIPT), "--run", run.run_id, *flags], capture_output=True, text=True, check=False
    )
    return Result(process, run)


def run_doc(doc, *flags):
    """Run idmap on a run whose sealed topology.json is ``doc`` (a string is planted raw, unparsed)."""
    target = Path(tempfile.mkdtemp(prefix="idmap-target-"))
    run = new_run(target)
    if isinstance(doc, str):
        runfiles.sealed_path(run, "topology.json").write_text(doc)
    elif isinstance(doc, dict):
        install(run, "topology.json", doc)
    else:
        runfiles.sealed_path(run, "topology.json").write_text(json.dumps(doc))
    result = run_idmap(run, *flags)
    return result, sorted(p.name for p in run.directory.iterdir() if p.name.startswith(("ids", "topology")))


def topo(components=(), real=(), ext=()):
    return {
        "components": [{"name": n} for n in components],
        "real_dependencies": [{"name": n} for n in real],
        "external_third_parties": [{"name": n} for n in ext],
    }


def doc_of(result):
    assert result.returncode == 0, result.stderr
    return result.ids


class IdmapCliTest(unittest.TestCase):
    def test_tmi_topology(self):
        result, _ = run_doc(json.loads(TMI.read_text()))
        doc = doc_of(result)
        self.assertIn(
            {"id": "service:nats", "name": "nats (JetStream)", "source": "real_dependencies"}, doc["services"]
        )
        oauth = [s for s in doc["services"] if s["id"] == "service:oauth-2.0-oidc-identity-providers"]
        self.assertEqual(len(oauth), 1)
        self.assertEqual(oauth[0]["source"], "external_third_parties")
        ids = [c["id"] for c in doc["components"]]
        self.assertIn("component:tmi-server", ids)
        self.assertIn("component:migrate-dbtool-genconfig-worker-probe-dedup-group-members", ids)
        self.assertEqual(doc["skipped"], [])
        for key in ("components", "services"):
            got = [e["id"] for e in doc[key]]
            self.assertEqual(got, sorted(got))
        self.assertEqual(doc["run_id"], result.run.run_id)

    def test_name_in_both_lists_appears_once_as_real_dependency(self):
        result, _ = run_doc(topo(real=["redis"], ext=["redis", "stripe"]))
        self.assertEqual(
            doc_of(result)["services"],
            [
                {"id": "service:redis", "name": "redis", "source": "real_dependencies"},
                {"id": "service:stripe", "name": "stripe", "source": "external_third_parties"},
            ],
        )

    def test_service_matching_a_component_is_skipped(self):
        result, _ = run_doc(topo(components=["tmi-server", "api"], real=["tmi-server", "redis"], ext=["api"]))
        doc = doc_of(result)
        self.assertEqual([s["name"] for s in doc["services"]], ["redis"])
        self.assertEqual([k["name"] for k in doc["skipped"]], ["api", "tmi-server"])
        self.assertIn("component:api", doc["skipped"][0]["reason"])
        self.assertIn("component:tmi-server", doc["skipped"][1]["reason"])

    def test_collision_fallback(self):
        result, _ = run_doc(topo(real=["db (a)", "db (b)"]))
        ids = {s["name"]: s["id"] for s in doc_of(result)["services"]}
        self.assertEqual(ids, {"db (a)": "service:db-a", "db (b)": "service:db-b"})

    def only_topology(self, result, files):
        self.assertEqual(files, [f"topology.{result.run.run_id}.json"])

    def test_unresolvable_collision_exits_2_and_writes_nothing(self):
        result, files = run_doc(topo(real=["Redis", "redis"]))
        self.assertEqual(result.returncode, 2)
        last_error(result.stderr, only=True)
        self.assertIn("Redis", result.stderr)
        self.assertIn("redis", result.stderr)
        self.only_topology(result, files)

    def test_unsluggable_name_exits_2(self):
        result, files = run_doc(topo(real=["()"]))
        self.assertEqual(result.returncode, 2)
        self.assertIn("()", json.loads(result.stderr)["error"])
        self.only_topology(result, files)

    def test_entry_without_name_exits_2(self):
        for doc in (
            {"components": [{"role": "x"}]},
            {"real_dependencies": [{"name": 3}]},
            {"external_third_parties": ["redis"]},
        ):
            with self.subTest(doc=doc):
                result, _ = run_doc(doc)
                self.assertEqual(result.returncode, 2)
                last_error(result.stderr, only=True)

    def test_list_that_is_not_a_list_exits_2(self):
        for key in ("components", "real_dependencies", "external_third_parties"):
            for value in ({"name": "x"}, 0, False, "", "redis"):
                with self.subTest(key=key, value=value):
                    result, _ = run_doc({key: value})
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(key, json.loads(result.stderr)["error"])

    def test_null_lists_are_empty(self):
        result, _ = run_doc({"components": None, "real_dependencies": None, "external_third_parties": None})
        doc = doc_of(result)
        self.assertEqual(
            {k: doc[k] for k in ("components", "services", "skipped")},
            {"components": [], "services": [], "skipped": []},
        )

    def test_non_object_entry_says_so(self):
        result, _ = run_doc({"external_third_parties": ["redis"]})
        self.assertEqual(result.returncode, 2)
        self.assertIn("is not an object", result.stderr)

    def test_invalid_json_exits_2(self):
        result, files = run_doc("{not json")
        self.assertEqual(result.returncode, 2)
        last_error(result.stderr, only=True)
        self.only_topology(result, files)

    def test_missing_topology_exits_2(self):
        run = new_run(Path(tempfile.mkdtemp(prefix="idmap-target-")))
        result = run_idmap(run)
        self.assertEqual(result.returncode, 2)
        last_error(result.stderr, only=True)
        self.assertIn(run.run_id, result.stderr)

    def test_non_object_exits_2(self):
        result, _ = run_doc([1, 2])
        self.assertEqual(result.returncode, 2)
        last_error(result.stderr, only=True)

    def test_missing_lists_are_empty(self):
        result, _ = run_doc({})
        doc = doc_of(result)
        self.assertEqual(
            {k: doc[k] for k in ("components", "services", "skipped")},
            {"components": [], "services": [], "skipped": []},
        )

    def test_a_run_value_that_is_not_an_id_exits_2(self):
        for value in ("../x", "", "latest", "x\n"):
            with self.subTest(value=value):
                done = subprocess.run(
                    [sys.executable, str(SCRIPT), "--run", value], capture_output=True, text=True, check=False
                )
                self.assertEqual(done.returncode, 2)
                last_error(done.stderr, only=True)

    def test_the_path_and_write_forms_are_gone(self):
        for argv in (["topology.json"], ["--write"], ["topology.json", "--write"]):
            with self.subTest(argv=argv):
                done = subprocess.run([sys.executable, str(SCRIPT), *argv], capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, 2)
                last_error(done.stderr, only=True)

    def test_idmap_reads_and_writes_in_the_run(self):
        result, files = run_doc(topo(components=["api"], real=["redis"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        written = runfiles.sealed_path(result.run, "ids.json")
        self.assertEqual(result.process.stdout.strip(), str(written))
        self.assertEqual(files, [f"ids.{result.run.run_id}.json", f"topology.{result.run.run_id}.json"])
        self.assertEqual(json.loads(written.read_text())["run_id"], result.run.run_id)
        self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)

    def test_a_second_run_needs_force_and_is_deterministic(self):
        result, _ = run_doc(topo(components=["api"], real=["redis"]))
        path = runfiles.sealed_path(result.run, "ids.json")
        before = path.read_bytes()
        again = run_idmap(result.run)
        self.assertEqual(again.returncode, 2)
        self.assertIn("--force", again.stderr)
        self.assertEqual(path.read_bytes(), before)
        forced = run_idmap(result.run, "--force")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_ids_are_frozen_once_an_envelope_is_sealed(self):
        result, _ = run_doc(topo(components=["api"]))
        install(result.run, "service.json", {"categories": {}})
        forced = run_idmap(result.run, "--force")
        self.assertEqual(forced.returncode, 2)
        self.assertIn("frozen", forced.stderr)
        self.assertIn("service.json", forced.stderr)

    def test_a_topology_of_another_run_is_rejected(self):
        result, _ = run_doc(topo(components=["api"]))
        other = new_run(result.run.target)
        planted = runfiles.sealed_path(other, "topology.json")
        shutil.copyfile(runfiles.sealed_path(result.run, "topology.json"), planted)
        done = run_idmap(other)
        self.assertEqual(done.returncode, 2)
        self.assertIn(other.run_id, done.stderr)
        self.assertIn(result.run.run_id, done.stderr)
        self.assertIsNone(done.ids)


if __name__ == "__main__":
    unittest.main()
