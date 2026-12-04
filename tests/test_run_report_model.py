"""Cross-contract id index, anchors and cite resolution for the run report."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import FULL, copy_full, pairs

from runreport.inputs import InputSpec, load_bundle
from runreport.model import ANCHOR_KINDS, anchor, build_model, resolve_cite


def _bundle(directory, names=None, openapi=True):
    specs = [InputSpec(p, s) for p, s in pairs(directory, names)]
    return load_bundle(specs, directory / "openapi.yaml" if openapi else None)


model = build_model(_bundle(FULL))


def test_anchor_is_injective_and_html_safe():
    assert anchor("chaos", "service:postgres-primary/unavailable") == "chaos-service.3a.postgres-primary.2f.unavailable"
    assert anchor("journey", "a.b") != anchor("journey", "a:b")
    assert re.fullmatch(r"[A-Za-z0-9_.-]+", anchor("journey", 'x"> y'))
    assert "dependency" in ANCHOR_KINDS


def test_anchor_rejects_unknown_kind():
    with pytest.raises(ValueError):
        anchor("bogus", "x")


def test_full_model_indexes():
    assert model.kept == ["J1", "J2", "J4"] and model.trimmed == ["J3"]
    assert model.cluster_of == {"J1": "C1", "J2": "C1", "J4": "C2"}
    assert model.journeys_of_persona["P1"] == ["J1", "J2"]
    assert model.scenarios_of_journey == {"J2": ["S1"], "J1": ["S3"]}
    assert model.workflows_of_journey["J2"] == ["J2-cancel-order", "J2-cancel-failure"]
    assert model.coverage.total == 5 and model.diagnostics == []
    assert model.pointers[("journey", "J2")] == ("journeys.md", "/candidates/1")
    assert model.exists("journey", "J3") and not model.exists("journey", "J99")
    assert [link["journey_id"] for links in model.links_of_journey.values() for link in links]
    assert any(model.chaos_of_journey.values())


@pytest.mark.parametrize(
    "cite,expected",
    [
        ("journey:J1", ("journey", "J1")),
        ("persona:P3", ("persona", "P3")),
        ("cluster:C2", ("cluster", "C2")),
        ("scenario:S1", ("scenario", "S1")),
        ("requirement:R2", ("requirement", "R2")),
        ("workflow:J2-cancel-failure", ("workflow", "J2-cancel-failure")),
        (
            "chaos:service:postgres-primary/error_response",
            ("chaos", "service:postgres-primary/error_response"),
        ),
        ("service:postgres-primary", ("dependency", "service:postgres-primary")),
        ("component:api", ("dependency", "component:api")),
        ("journey:J99", None),
        ("service:nope", None),
        ("nonsense", None),
    ],
)
def test_resolve_cite(cite, expected):
    assert resolve_cite(model, cite) == expected


def test_exposure_ids_match_synthesis_ids_or_are_diagnosed(tmp_path):
    import json

    copy_full(tmp_path)
    path = tmp_path / "exposure.json"
    data = json.loads(path.read_text())
    data["links"][0]["dependency_id"] = "service:gone"
    path.write_text(json.dumps(data))
    diagnostics = build_model(_bundle(tmp_path)).diagnostics
    assert len(diagnostics) == 1
    assert diagnostics[0].startswith("exposure.json:$.links[0].dependency_id") and "'service:gone'" in diagnostics[0]


def test_other_cross_references_are_diagnosed(tmp_path):
    import json

    copy_full(tmp_path)
    scen = json.loads((tmp_path / "scenarios.json").read_text())
    scen["scenarios"][0]["journey_id"] = "J77"
    scen["scenarios"][0]["requirement_ids"] = ["R77"]
    scen["coverage_gaps"][1]["id"] = "R78"
    (tmp_path / "scenarios.json").write_text(json.dumps(scen))
    text = "\n".join(build_model(_bundle(tmp_path)).diagnostics)
    assert "scenarios.json:$.scenarios[0].journey_id: unresolved journey identifier 'J77'" in text
    assert "scenarios.json:$.scenarios[0].requirement_ids[0]: unresolved requirement identifier 'R77'" in text
    assert "scenarios.json:$.coverage_gaps[1].id: unresolved requirement identifier 'R78'" in text


def test_dangling_checks_run_only_when_the_target_is_supplied(tmp_path):
    copy_full(tmp_path, ["scenarios.json", "exposure.json", "chaos-plan.json"])
    built = build_model(_bundle(tmp_path, openapi=False))
    assert built.diagnostics == []


def test_partial_bundles_build():
    for names in (["stack.json"], ["journeys.md"], ["scenarios.json"], ["chaos-plan.json"], ["shop.arazzo.yaml"]):
        built = build_model(_bundle(FULL, names, openapi=False))
        assert built.coverage is None
    only_scen = build_model(_bundle(FULL, ["scenarios.json"], openapi=False))
    assert only_scen.kept == [] and only_scen.cluster_of == {} and only_scen.workflows == []
    only_md = build_model(_bundle(FULL, ["journeys.md"], openapi=False))
    assert only_md.kept == ["J1", "J2", "J4"] and only_md.scenarios_of_journey == {}
    empty = build_model(load_bundle([]))
    assert empty.kept == [] and empty.diagnostics == []


def test_no_spec_means_coverage_is_none():
    assert build_model(_bundle(FULL, openapi=False)).coverage is None


def test_duplicate_workflow_ids_stay_distinct_in_the_list(tmp_path):
    import yaml

    copy_full(tmp_path)
    path = tmp_path / "shop.arazzo.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["workflows"].append(copy.deepcopy(doc["workflows"][0]))
    path.write_text(yaml.safe_dump(doc))
    built = build_model(_bundle(tmp_path))
    assert len(built.workflows) == len(doc["workflows"])
    assert built.pointers[("workflow", doc["workflows"][0]["workflowId"])][1] == "/workflows/0"
