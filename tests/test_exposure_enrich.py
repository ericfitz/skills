# tests/test_exposure_enrich.py
import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import runfiles
from exposure_fixture import FIXTURE_FILES, bfs_runner, fake_build, fixture_synthesis, make_run
from runfiles_fixtures import foreign
from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "discover" / "references" / "contracts"
SYNTHESIS_SCHEMA = json.loads((CONTRACTS / "synthesis.schema.json").read_text(encoding="utf-8"))
ENRICHED = "synthesis.exposure.json"


def cli(args):
    import exposure

    return exposure.main(args, build=fake_build, runner=bfs_runner, version=lambda: "0.9.123")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def required(doc, anchor, subject):
    entry = next(e for e in doc["health"] if e["service_id"] == anchor)
    return next(c for c in entry["conditions"] if c["subject_id"] == subject)["required_for"]


def all_required(doc):
    return [r for e in doc["health"] for c in e["conditions"] for r in c["required_for"]]


@pytest.fixture
def run(tmp_path):
    root = tmp_path / "repo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    run = make_run(root)
    assert cli(["resolve", "--run", run.run_id]) == 0
    assert cli(["link", "--run", run.run_id]) == 0
    return run


@pytest.fixture
def run_dir(run):
    return run.directory


@pytest.fixture
def contract(run):
    return runfiles.read_json(run, "exposure.json")


@pytest.fixture
def paths(run):
    return runfiles.sealed_path(run, "exposure.json"), runfiles.sealed_path(run, "synthesis.json")


def enrich_args(exposure):
    return ["enrich", "--run", Path(exposure).parent.name]


def enriched_of(synthesis):
    return Path(synthesis).parent / f"synthesis.exposure.{Path(synthesis).parent.name}.json"


def restore(synthesis):
    """Put the fixture synthesis back as the run's synthesis.json."""
    stamped = {**fixture_synthesis(), "run_id": Path(synthesis).parent.name}
    Path(synthesis).write_text(json.dumps(stamped), encoding="utf-8")


def fails(capsys, args):
    capsys.readouterr()
    assert cli(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback" not in captured.err
    return json.loads(captured.err)["error"]  # exactly one JSON object


def test_reachable_journeys_land_on_service_entry_and_subject_conditions(contract):
    from exposurelib.enrich import enrich

    out = enrich(fixture_synthesis(), contract)
    pg = required(out, "service:postgres", "network:postgres-5432")
    assert pg == ["component:api", "journey:J1", "journey:J2", "journey:J4", "journey:J5"]
    assert "journey:J1" in required(out, "component:api", "service:postgres")
    assert "journey:J1" in required(out, "component:api", "package:libpq-16")


def test_not_reached_and_unresolved_links_add_nothing(contract):
    from exposurelib.enrich import enrich

    assert {"journey:J3", "journey:J6"}.isdisjoint(all_required(enrich(fixture_synthesis(), contract)))


def test_unrecognized_link_status_is_rejected(contract):
    from exposurelib.enrich import EnrichError, enrich

    contract["links"][0]["status"] = "probably"
    with pytest.raises(EnrichError):
        enrich(fixture_synthesis(), contract)


def test_existing_ids_are_kept_first_and_nothing_is_removed(contract):
    from exposurelib.enrich import enrich

    synthesis = fixture_synthesis()
    cond = synthesis["health"][1]["conditions"][1]
    cond["required_for"] = ["function:zeta", "journey:J2", "component:api"]
    out = enrich(synthesis, contract)
    assert required(out, "service:postgres", "network:postgres-5432") == [
        "function:zeta",
        "journey:J2",
        "component:api",
        "journey:J1",
        "journey:J4",
        "journey:J5",
    ]


def test_malformed_synthesis_shapes_raise_enrich_error(contract):
    from exposurelib.enrich import EnrichError, enrich

    def bad(mutate):
        doc = fixture_synthesis()
        mutate(doc)
        return doc

    cases = [
        [],
        bad(lambda d: d.__setitem__("health", "x")),
        bad(lambda d: d.__setitem__("health", [7])),
        bad(lambda d: d["health"][0].__setitem__("conditions", None)),
        bad(lambda d: d["health"][0].__setitem__("conditions", [3])),
        bad(lambda d: d["health"][0]["conditions"][0].__setitem__("required_for", "api")),
        bad(lambda d: d["health"][0]["conditions"][0].__setitem__("required_for", [1])),
        bad(lambda d: d.__setitem__("graph", [])),
        bad(lambda d: d.__setitem__("ref", "main")),
    ]
    for case in cases:
        with pytest.raises(EnrichError):
            enrich(case, contract)
    with pytest.raises(EnrichError):
        enrich(fixture_synthesis(), [])
    with pytest.raises(EnrichError):
        enrich(fixture_synthesis(), {"target": "x"})


def test_inputs_are_not_mutated(contract):
    from exposurelib.enrich import enrich

    synthesis, before_contract = fixture_synthesis(), copy.deepcopy(contract)
    out = enrich(synthesis, contract)
    assert synthesis == fixture_synthesis()
    assert contract == before_contract
    assert out is not synthesis and out != synthesis


def test_output_is_a_valid_synthesis_contract(contract):
    from exposurelib.enrich import enrich

    out = enrich(fixture_synthesis(), contract)
    assert validate(out, SYNTHESIS_SCHEMA, base_dir=CONTRACTS) == []


def test_cli_writes_beside_the_synthesis_file_and_leaves_it_byte_identical(paths, capsys):
    exposure, synthesis = paths
    before = sha(synthesis)
    capsys.readouterr()
    assert cli(enrich_args(exposure)) == 0
    out = enriched_of(synthesis)
    assert capsys.readouterr().out.strip() == str(out)
    assert sha(synthesis) == before
    assert "journey:J1" in required(load(out), "component:api", "service:postgres")


def test_second_run_is_byte_identical(paths):
    exposure, synthesis = paths
    assert cli(enrich_args(exposure)) == 0
    first = (enriched_of(synthesis)).read_bytes()
    assert cli(enrich_args(exposure)) == 0
    assert (enriched_of(synthesis)).read_bytes() == first
    assert [p.name for p in synthesis.parent.glob(".synthesis.exposure.json.*")] == []


def test_target_or_ref_mismatch_exits_2_and_writes_nothing(paths, capsys):
    exposure, synthesis = paths
    out = enriched_of(synthesis)
    for field, value, word in (("target", "/elsewhere", "target"), ("ref", {"name": "main", "commit": "abc"}, "ref")):
        doc = load(synthesis)
        doc[field] = value
        synthesis.write_text(json.dumps(doc), encoding="utf-8")
        assert word in fails(capsys, enrich_args(exposure))
        assert not out.exists()
        restore(synthesis)


def test_absent_ref_equals_null_ref(paths):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["ref"] = None
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    assert cli(enrich_args(exposure)) == 0


def test_unknown_dependency_id_is_named(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["graph"]["nodes"] = [n for n in doc["graph"]["nodes"] if n["id"] != "service:postgres"]
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    assert "service:postgres" in fails(capsys, enrich_args(exposure))
    assert not (enriched_of(synthesis)).exists()


def test_malformed_documents_exit_2_never_a_traceback(paths, capsys):
    exposure, synthesis = paths
    good_exposure, good_synthesis = exposure.read_text(encoding="utf-8"), synthesis.read_text(encoding="utf-8")
    for text in ("[]", "null", "{", '{"target": "/abs/path/to/fixture-repo"}'):
        exposure.write_text(text, encoding="utf-8")
        assert fails(capsys, enrich_args(exposure))
        exposure.write_text(good_exposure, encoding="utf-8")
        synthesis.write_text(text, encoding="utf-8")
        assert fails(capsys, enrich_args(exposure))
        synthesis.write_text(good_synthesis, encoding="utf-8")
    synthesis.unlink()
    assert "synthesis" in fails(capsys, enrich_args(exposure))
    assert not enriched_of(synthesis).exists()


def test_enrich_validates_its_own_output_against_the_synthesis_schema(paths, capsys, monkeypatch):
    import exposure as exposure_module

    exposure, synthesis = paths
    monkeypatch.setattr(exposure_module, "enrich", lambda synthesis_doc, exposure_doc: {"not": "a synthesis"})
    assert "synthesis schema" in fails(capsys, enrich_args(exposure))
    assert not enriched_of(synthesis).exists()


def test_a_synthesis_of_another_run_is_rejected(tmp_path, paths, capsys):
    exposure, synthesis = paths
    mine = runfiles.load_run(synthesis.parent.name)
    other = make_run(tmp_path / "other-repo")
    foreign(mine, other, "synthesis.json")
    error = fails(capsys, enrich_args(exposure))
    assert other.run_id in error and mine.run_id in error
    assert not enriched_of(synthesis).exists()


def test_review_is_refused_once_the_enriched_synthesis_exists(paths, capsys):
    exposure, _ = paths
    assert cli(enrich_args(exposure)) == 0
    run = runfiles.load_run(exposure.parent.name)
    runfiles.write_json(run, "exposure.review.json", {"reviews": []})
    before = exposure.read_bytes()
    error = fails(capsys, ["review", "--run", run.run_id])
    assert "synthesis.exposure.json" in error and "frozen" in error
    assert exposure.read_bytes() == before


def test_required_for_description_admits_journey_ids():
    schema = json.loads((CONTRACTS / "synthesis.schema.json").read_text(encoding="utf-8"))
    cond = schema["properties"]["health"]["items"]["properties"]["conditions"]["items"]
    description = cond["properties"]["required_for"]["description"]
    assert "journey:<id>" in description and ENRICHED in description
    assert "call-graph" in description and "reachable" not in description.lower()


def test_synthesis_example_still_validates():
    example = load(CONTRACTS / "examples" / "synthesis.example.json")
    assert validate(example, SYNTHESIS_SCHEMA, base_dir=CONTRACTS) == []


def reader_inputs(tmp_path, paths):
    """Scan root plus synthesis and exposure documents the resilience reader accepts.

    The reader needs inventory.provenance (fixture_synthesis() omits it) and a target equal to the scan root.
    """
    exposure, synthesis = paths
    root = tmp_path / "scan-root"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    doc = load(synthesis)
    doc["target"] = str(root.resolve())
    doc["inventory"]["provenance"] = {name: {"confidence": "high"} for name in doc["inventory"]["categories"]}
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    contract = load(exposure)
    contract["target"] = doc["target"]
    exposure.write_text(json.dumps(contract), encoding="utf-8")
    return root, doc


def test_resilience_reader_accepts_the_enriched_copy(tmp_path, paths):
    from depscanlib.report import build_scan
    from resiliencelib.evidence import build_worklist
    from resiliencelib.modes import load_modes

    exposure, synthesis = paths
    root, original = reader_inputs(tmp_path, paths)
    assert cli(enrich_args(exposure)) == 0
    enriched = load(enriched_of(synthesis))
    scan = build_scan(root)
    plain = build_worklist(original, scan, load_modes())
    with_exposure = build_worklist(original, scan, load_modes(), enriched)
    assert all(i["journeys"] == [] for i in plain["items"])
    by_dependency = {i["dependency_id"]: i["journeys"] for i in with_exposure["items"]}
    assert by_dependency["service:postgres"] == ["journey:J1", "journey:J2", "journey:J4", "journey:J5"]


def test_resilience_cli_accepts_the_enriched_copy(tmp_path, paths):
    from depscanlib.report import build_scan

    exposure, _ = paths
    root, _ = reader_inputs(tmp_path, paths)
    assert cli(enrich_args(exposure)) == 0
    scan = runfiles.sealed_path(runfiles.load_run(exposure.parent.name), "depscan.json")
    scan.chmod(0o600)  # the stub scan make_run sealed has no findings: put the scan of the fixture files in its place
    scan.write_text(json.dumps({**build_scan(root), "run_id": exposure.parent.name}), encoding="utf-8")
    script = REPO / "discover" / "scripts" / "resilience_evidence.py"
    cmd = [sys.executable, str(script), "--run", exposure.parent.name]
    proc = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.returncode == 0, proc.stderr
    items = {i["dependency_id"]: i["journeys"] for i in load(proc.stdout.strip())["items"]}
    assert items["service:postgres"] == ["journey:J1", "journey:J2", "journey:J4", "journey:J5"]


def test_errors_name_the_document_at_fault(tmp_path, paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["health"] = "x"
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    message = fails(capsys, enrich_args(exposure))
    assert "synthesis.json" in message and "exposure.json" not in message
    restore(synthesis)
    good = load(exposure)
    bad = copy.deepcopy(good)
    bad["links"][0]["status"] = "probably"
    exposure.write_text(json.dumps(bad), encoding="utf-8")
    message = fails(capsys, enrich_args(exposure))
    assert "exposure.json" in message and "synthesis.json" not in message
    exposure.write_text(json.dumps(good | {"target": "/elsewhere"}), encoding="utf-8")
    message = fails(capsys, enrich_args(exposure))
    assert "target" in message and "synthesis.json" not in message and "exposure.json" not in message


def test_warns_when_reachable_links_reach_no_condition(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["health"] = []
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli(enrich_args(exposure)) == 0
    err = capsys.readouterr().err
    assert json.loads(err)["warning"].startswith("reachable links exist")
    capsys.readouterr()
    restore(synthesis)
    assert cli(enrich_args(exposure)) == 0
    assert capsys.readouterr().err == ""


def test_warning_still_fires_when_no_condition_can_receive_a_journey(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    for entry in doc["health"]:
        entry["conditions"] = []
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli(enrich_args(exposure)) == 0
    assert "warning" in capsys.readouterr().err
