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

from exposure_fixture import FIXTURE_FILES, bfs_runner, fake_build, fixture_journeys, fixture_synthesis, write_scan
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
def run_dir(tmp_path):
    root = tmp_path / "repo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    synthesis = tmp_path / "synthesis.json"
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    journeys = tmp_path / "journeys.json"
    journeys.write_text(json.dumps(fixture_journeys()), encoding="utf-8")
    run = write_scan(tmp_path / "run")
    args = ["resolve", "--root", str(root), "--synthesis", str(synthesis), "--run-dir", str(run),
            "--journeys", str(journeys)]  # fmt: skip
    assert cli(args) == 0
    assert cli(["link", str(run / "exposure.resolution.json")]) == 0
    return run


@pytest.fixture
def contract(run_dir):
    return load(run_dir / "exposure.json")


@pytest.fixture
def paths(tmp_path, run_dir):
    return run_dir / "exposure.json", tmp_path / "synthesis.json"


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
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    out = synthesis.parent / ENRICHED
    assert capsys.readouterr().out.strip() == str(out)
    assert sha(synthesis) == before
    assert "journey:J1" in required(load(out), "component:api", "service:postgres")


def test_second_run_is_byte_identical(paths):
    exposure, synthesis = paths
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    first = (synthesis.parent / ENRICHED).read_bytes()
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    assert (synthesis.parent / ENRICHED).read_bytes() == first
    assert [p.name for p in synthesis.parent.glob(".synthesis.exposure.json.*")] == []


def test_target_or_ref_mismatch_exits_2_and_writes_nothing(paths, capsys):
    exposure, synthesis = paths
    out = synthesis.parent / ENRICHED
    for field, value, word in (("target", "/elsewhere", "target"), ("ref", {"name": "main", "commit": "abc"}, "ref")):
        doc = load(synthesis)
        doc[field] = value
        synthesis.write_text(json.dumps(doc), encoding="utf-8")
        assert word in fails(capsys, ["enrich", str(exposure), str(synthesis)])
        assert not out.exists()
        synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")


def test_absent_ref_equals_null_ref(paths):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["ref"] = None
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0


def test_unknown_dependency_id_is_named(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["graph"]["nodes"] = [n for n in doc["graph"]["nodes"] if n["id"] != "service:postgres"]
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    assert "service:postgres" in fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert not (synthesis.parent / ENRICHED).exists()


def test_refuses_an_already_enriched_input_name(paths, capsys):
    exposure, synthesis = paths
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    enriched = synthesis.parent / ENRICHED
    before = sha(enriched)
    assert ENRICHED in fails(capsys, ["enrich", str(exposure), str(enriched)])
    assert sha(enriched) == before


def test_refuses_to_overwrite_the_exposure_file_or_through_a_symlink(tmp_path, paths, capsys):
    exposure, synthesis = paths
    link = synthesis.parent / ENRICHED
    link.symlink_to(synthesis)  # a planted link to the original synthesis
    before = sha(synthesis)
    assert "overwritten" in fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert sha(synthesis) == before
    link.unlink()
    copy_dir = tmp_path / "other"
    copy_dir.mkdir()
    named = copy_dir / "synthesis.json"
    named.write_text(synthesis.read_text(encoding="utf-8"), encoding="utf-8")
    (copy_dir / ENRICHED).symlink_to(exposure)  # planted link to the exposure document
    before = sha(exposure)
    assert "overwritten" in fails(capsys, ["enrich", str(exposure), str(named)])
    assert sha(exposure) == before


def test_malformed_documents_exit_2_never_a_traceback(tmp_path, paths, capsys):
    exposure, synthesis = paths
    for text in ("[]", "null", "{", '{"target": "/abs/path/to/fixture-repo"}'):
        bad = tmp_path / "bad.json"
        bad.write_text(text, encoding="utf-8")
        assert fails(capsys, ["enrich", str(bad), str(synthesis)])
        assert fails(capsys, ["enrich", str(exposure), str(bad)])
    assert fails(capsys, ["enrich", str(exposure), str(tmp_path / "missing.json")])
    assert not (tmp_path / ENRICHED).exists()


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
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    enriched = load(synthesis.parent / ENRICHED)
    scan = build_scan(root)
    plain = build_worklist(original, scan, load_modes())
    with_exposure = build_worklist(original, scan, load_modes(), enriched)
    assert all(i["journeys"] == [] for i in plain["items"])
    by_dependency = {i["dependency_id"]: i["journeys"] for i in with_exposure["items"]}
    assert by_dependency["service:postgres"] == ["journey:J1", "journey:J2", "journey:J4", "journey:J5"]


def test_resilience_cli_accepts_the_enriched_copy(tmp_path, paths):
    from depscanlib.report import build_scan

    exposure, synthesis = paths
    root, _ = reader_inputs(tmp_path, paths)
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    scan = tmp_path / "depscan.json"
    scan.write_text(json.dumps(build_scan(root)), encoding="utf-8")
    script = REPO / "discover" / "scripts" / "resilience_evidence.py"
    cmd = [sys.executable, str(script), str(synthesis), str(scan), "--exposure", str(synthesis.parent / ENRICHED)]
    proc = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.returncode == 0, proc.stderr
    items = {i["dependency_id"]: i["journeys"] for i in json.loads(proc.stdout)["items"]}
    assert items["service:postgres"] == ["journey:J1", "journey:J2", "journey:J4", "journey:J5"]


def retarget(paths, target):
    """Point the synthesis and exposure documents at `target` (the scan root)."""
    exposure, synthesis = paths
    for path in paths:
        doc = load(path)
        doc["target"] = str(target)
        path.write_text(json.dumps(doc), encoding="utf-8")
    return exposure, synthesis


def test_output_inside_the_scan_root_is_refused_and_nothing_written(tmp_path, paths, capsys):
    root = tmp_path / "scan"
    root.mkdir()
    exposure, synthesis = retarget(paths, root)
    inside = root / "run"
    inside.mkdir()
    moved = inside / "synthesis.json"
    moved.write_text(synthesis.read_text(encoding="utf-8"), encoding="utf-8")
    assert "scan root" in fails(capsys, ["enrich", str(exposure), str(moved)])
    assert not (inside / ENRICHED).exists()


def test_symlinked_directory_into_the_scan_root_is_refused(tmp_path, paths, capsys):
    root = tmp_path / "scan"
    root.mkdir()
    exposure, synthesis = retarget(paths, root)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "synthesis.json").write_text(synthesis.read_text(encoding="utf-8"), encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    moved = link / "synthesis.json"
    moved.write_text(synthesis.read_text(encoding="utf-8"), encoding="utf-8")
    assert "scan root" in fails(capsys, ["enrich", str(exposure), str(moved)])
    assert not (root / ENRICHED).exists()


def test_output_outside_an_existing_scan_root_still_works(tmp_path, paths):
    root = tmp_path / "scan"
    root.mkdir()
    exposure, synthesis = retarget(paths, root)
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    assert (synthesis.parent / ENRICHED).is_file()


def test_errors_name_the_document_at_fault(tmp_path, paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["health"] = "x"
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    message = fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert str(synthesis) in message and str(exposure) not in message
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    good = load(exposure)
    bad = copy.deepcopy(good)
    bad["links"][0]["status"] = "probably"
    exposure.write_text(json.dumps(bad), encoding="utf-8")
    message = fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert str(exposure) in message and str(synthesis) not in message
    exposure.write_text(json.dumps(good | {"target": "/elsewhere"}), encoding="utf-8")
    message = fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert "target" in message and str(synthesis) not in message and str(exposure) not in message


def test_warns_when_reachable_links_reach_no_condition(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    doc["health"] = []
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    err = capsys.readouterr().err
    assert json.loads(err)["warning"].startswith("reachable links exist")
    capsys.readouterr()
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    assert capsys.readouterr().err == ""


def test_no_spurious_warning_for_an_already_enriched_copy_under_another_name(tmp_path, paths, capsys):
    exposure, synthesis = paths
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "renamed.json").write_text((synthesis.parent / ENRICHED).read_text(encoding="utf-8"), encoding="utf-8")
    capsys.readouterr()
    assert cli(["enrich", str(exposure), str(other / "renamed.json")]) == 0
    assert "warning" not in capsys.readouterr().err
    assert load(other / ENRICHED) == load(synthesis.parent / ENRICHED)


def test_warning_still_fires_when_no_condition_can_receive_a_journey(paths, capsys):
    exposure, synthesis = paths
    doc = load(synthesis)
    for entry in doc["health"]:
        entry["conditions"] = []
    synthesis.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli(["enrich", str(exposure), str(synthesis)]) == 0
    assert "warning" in capsys.readouterr().err


def test_enrich_refuses_a_case_variant_synthesis_dir(tmp_path, paths, capsys):
    root = tmp_path / "scan"
    root.mkdir()
    exposure, synthesis = retarget(paths, root)
    flipped = Path(str(root).swapcase())
    if flipped == root or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    moved = flipped / "synthesis.json"
    moved.write_text(synthesis.read_text(encoding="utf-8"), encoding="utf-8")
    assert "inside the scan root" in fails(capsys, ["enrich", str(exposure), str(moved)])
    assert not (root / ENRICHED).exists()


def test_enrich_refuses_a_hard_link_to_the_enriched_name_pointing_at_an_input(tmp_path, paths, capsys):
    # the output name is fixed beside the synthesis; a hard link planted there to the exposure file must not be written
    exposure, synthesis = paths
    planted = synthesis.parent / ENRICHED
    planted.hardlink_to(exposure)
    before = exposure.read_bytes()
    assert "would be overwritten" in fails(capsys, ["enrich", str(exposure), str(synthesis)])
    assert exposure.read_bytes() == before


def test_enrich_anchors_a_relative_target_at_the_synthesis_file_not_the_cwd(tmp_path, paths, capsys, monkeypatch):
    root = tmp_path / "scan"
    root.mkdir()
    exposure, synthesis = retarget(paths, root)
    inside = root / "run"
    inside.mkdir()
    moved = inside / "synthesis.json"
    doc = load(synthesis)
    doc["target"] = ".."  # the scan root, relative to the synthesis file
    moved.write_text(json.dumps(doc), encoding="utf-8")
    exposure_doc = load(exposure)
    exposure_doc["target"] = ".."
    exposure.write_text(json.dumps(exposure_doc), encoding="utf-8")
    elsewhere = tmp_path / "elsewhere" / "deeper"  # its parent does not contain the scan root
    elsewhere.mkdir(parents=True)
    monkeypatch.chdir(elsewhere)
    assert "inside the scan root" in fails(capsys, ["enrich", str(exposure), str(moved)])
    assert not (inside / ENRICHED).exists()
