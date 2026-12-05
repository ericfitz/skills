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
    assert (
        "shop.arazzo.yaml:$.workflows[4].workflowId: duplicate workflow identifier 'J1' "
        "(first at $.workflows[0].workflowId)"
    ) in built.diagnostics


def test_step_workflow_references_are_checked(tmp_path):
    import yaml

    copy_full(tmp_path)
    path = tmp_path / "shop.arazzo.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["workflows"][3]["steps"] += [
        {"stepId": "sub", "workflowId": "nope"},
        {"stepId": "ok", "workflowId": "J1"},
        {"stepId": "rt", "workflowId": "$sourceDescriptions.other.x"},
    ]
    path.write_text(yaml.safe_dump(doc))
    built = build_model(_bundle(tmp_path))
    lines = [d for d in built.diagnostics if "steps[" in d]
    assert lines == ["shop.arazzo.yaml:$.workflows[3].steps[1].workflowId: unresolved workflow identifier 'nope'"]
    assert built.coverage.unknown_steps == (("health-probe", "probe", "getHealthz"),)


def _set(name, edit):
    return (name, edit)


def _first_exposed(data):
    k = next(i for i, s in enumerate(data["scenarios"]) if s.get("exposed_journeys"))
    data["scenarios"][k]["exposed_journeys"][0]["journey_id"] = "J77"
    return k


def _chaos_exposed_line():
    import json

    data = json.loads((FULL / "chaos-plan.json").read_text())
    k = next(i for i, s in enumerate(data["scenarios"]) if s.get("exposed_journeys"))
    return f"chaos-plan.json:$.scenarios[{k}].exposed_journeys[0].journey_id: unresolved journey identifier 'J77'"


def _assign(path, value):
    def edit(data):
        target = data
        for token in path[:-1]:
            target = target[token]
        target[path[-1]] = value

    return edit


DANGLING = [
    (
        "scenarios.json",
        _assign(["doc_code_conflicts", 0, "requirement_id"], "R77"),
        "scenarios.json:$.doc_code_conflicts[0].requirement_id: unresolved requirement identifier 'R77'",
    ),
    (
        "scenarios.json",
        _assign(["coverage_gaps", 0, "id"], "J77"),
        "scenarios.json:$.coverage_gaps[0].id: unresolved journey identifier 'J77'",
    ),
    (
        "exposure.json",
        _assign(["links", 0, "journey_id"], "J77"),
        "exposure.json:$.links[0].journey_id: unresolved journey identifier 'J77'",
    ),
    (
        "resilience.json",
        _assign(["findings", 0, "dependency_id"], "service:gone"),
        "resilience.json:$.findings[0].dependency_id: unresolved dependency identifier 'service:gone'",
    ),
    (
        "chaos-plan.json",
        _assign(["scenarios", 0, "dependency_id"], "service:gone"),
        "chaos-plan.json:$.scenarios[0].dependency_id: unresolved dependency identifier 'service:gone'",
    ),
    ("chaos-plan.json", _first_exposed, _chaos_exposed_line()),
]


@pytest.mark.parametrize(("name", "edit", "expected"), DANGLING)
def test_every_dangling_reference_kind_is_diagnosed(tmp_path, name, edit, expected):
    import json

    copy_full(tmp_path)
    path = tmp_path / name
    data = json.loads(path.read_text())
    edit(data)
    path.write_text(json.dumps(data))
    assert expected in build_model(_bundle(tmp_path)).diagnostics


def test_arazzo_depends_on_references_are_diagnosed(tmp_path):
    import yaml

    copy_full(tmp_path)
    path = tmp_path / "shop.arazzo.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["workflows"][1]["dependsOn"] = ["J1", "nope", "$sourceDescriptions.x.y"]
    path.write_text(yaml.safe_dump(doc))
    diagnostics = build_model(_bundle(tmp_path)).diagnostics
    assert "shop.arazzo.yaml:$.workflows[1].dependsOn[1]: unresolved workflow identifier 'nope'" in diagnostics
    assert not any("dependsOn[2]" in d for d in diagnostics)
