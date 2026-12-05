"""Arazzo structural reading and computed OpenAPI coverage."""

import json
import sys
from pathlib import Path

import pytest
import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import FULL

from runreport.apis import (
    Operation,
    coverage,
    read_operations,
    read_workflows,
    sanitize_id,
)
from runreport.inputs import ReportInputError

ARAZZO = yaml.safe_load((FULL / "shop.arazzo.yaml").read_text())
SPEC_YAML = yaml.safe_load((FULL / "openapi.yaml").read_text())
SPEC_JSON = json.loads((FULL / "openapi.json").read_text())

operations = read_operations(SPEC_YAML, "openapi.yaml")
workflows = read_workflows(ARAZZO, "shop.arazzo.yaml", ["J1", "J2"])


def _wf(wid, steps, **extra):
    return {"workflowId": wid, "steps": steps, **extra}


def test_full_fixture_coverage():
    cov = coverage(workflows, operations)
    assert cov.total == 5 and [o.label for o in cov.covered] == ["createOrder", "getOrder", "cancelOrder"]
    assert [o.label for o in cov.uncovered] == ["DELETE /orders/{id}", "listReports"]
    assert cov.unknown_steps == (("health-probe", "probe", "getHealthz"),)


def test_json_and_yaml_specs_give_the_same_operations():
    assert read_operations(SPEC_JSON, "openapi.json") == operations


def test_path_item_noise_and_operation_path():
    spec = {
        "paths": {
            "/a/{id}": {
                "summary": "s",
                "$ref": "#/x",
                "parameters": [],
                "servers": [],
                "get": {"operationId": "getA"},
                "post": {},
            }
        }
    }
    ops = read_operations(spec, "s")
    assert [o.label for o in ops] == ["getA", "POST /a/{id}"]
    assert ops[1] == Operation(None, "POST", "/a/{id}")
    wfs = read_workflows(
        {
            "workflows": [
                _wf("w", [{"stepId": "s", "operationPath": "{$sourceDescriptions.x.url}#/paths/~1a~1{id}/post"}])
            ]
        },
        "a",
        [],
    )
    cov = coverage(wfs, ops)
    assert [o.label for o in cov.covered] == ["POST /a/{id}"] and not cov.unknown_steps
    # the fixture's operationPath step covers getOrder
    assert "getOrder" in [o.label for o in coverage(workflows, operations).used_by(workflows[1])]


def test_operation_path_unescaping():
    ops = read_operations({"paths": {"/a~b": {"get": {}}}}, "s")
    step = {"stepId": "s", "operationPath": "x#/paths/~1a~0b/get"}
    wfs = read_workflows({"workflows": [_wf("w", [step])]}, "a", [])
    assert not coverage(wfs, ops).unknown_steps


def test_workflow_kinds_and_links():
    by = {w.workflow_id: w for w in workflows}
    assert (by["J1"].kind, by["J1"].journey_id) == ("happy", "J1")
    assert (by["J2-cancel-failure"].kind, by["J2-cancel-failure"].journey_id) == ("failure", "J2")
    assert by["health-probe"].journey_id is None and by["J2-cancel-order"].depends_on == ("J1",)
    assert [w.index for w in workflows] == [0, 1, 2, 3]


def test_prefix_match_does_not_cross_ids():
    doc = {"workflows": [_wf(w, []) for w in ("J10-admin", "J1_login", "J1x", "J1")]}
    got = {w.workflow_id: w.journey_id for w in read_workflows(doc, "a", ["J1", "J10"])}
    assert got == {"J10-admin": "J10", "J1_login": "J1", "J1x": None, "J1": "J1"}


def test_sanitized_journey_ids_match():
    assert sanitize_id("checkout flow") == "checkout-flow"
    doc = {"workflows": [_wf("checkout-flow-happy", [])]}
    assert read_workflows(doc, "a", ["checkout flow"])[0].journey_id == "checkout flow"


def test_used_by_counts_distinct_operations():
    doc = {
        "workflows": [
            _wf(
                "J2-cancel-order",
                [
                    {"stepId": "a", "operationId": "getOrder"},
                    {"stepId": "b", "operationId": "getOrder"},
                    {"stepId": "c", "operationId": "cancelOrder"},
                    {"stepId": "d", "operationId": "nope"},
                ],
            )
        ]
    }
    wfs = read_workflows(doc, "a", [])
    cov = coverage(wfs, operations)
    assert len(cov.used_by(wfs[0])) == 2


def test_structural_errors_name_file_and_field():
    with pytest.raises(ReportInputError, match=r"a\.yaml:\$\.workflows: expected array"):
        read_workflows({"workflows": {}}, "a.yaml", [])
    with pytest.raises(ReportInputError, match=r"a\.yaml:\$\.workflows\[1\]\.workflowId"):
        read_workflows({"workflows": [_wf("x", []), {"steps": []}]}, "a.yaml", [])
    with pytest.raises(ReportInputError, match=r"a\.yaml:\$\.workflows\[0\]\.steps\[0\]\.stepId"):
        read_workflows({"workflows": [_wf("x", [{"operationId": "o"}])]}, "a.yaml", [])
    with pytest.raises(ReportInputError, match=r"openapi\.json:\$\.paths: expected object"):
        read_operations({"openapi": "3.0.0", "paths": []}, "openapi.json")
    with pytest.raises(ReportInputError, match=r"\$\.paths: expected object"):
        read_operations([], "openapi.json")


def test_no_spec_means_no_coverage_call():
    assert len(read_workflows(ARAZZO, "shop.arazzo.yaml", [])) == 4


def test_used_by_with_duplicate_workflow_ids():
    doc = {
        "workflows": [
            _wf("w", [{"stepId": "a", "operationId": "createOrder"}]),
            _wf("w", [{"stepId": "b", "operationId": "getOrder"}]),
        ]
    }
    wfs = read_workflows(doc, "a", [])
    cov = coverage(wfs, operations)
    assert [o.label for o in cov.used_by(wfs[0])] == ["createOrder"]
    assert [o.label for o in cov.used_by(wfs[1])] == ["getOrder"]


def _spec(paths):
    return {"paths": paths}


def _one(step):
    return read_workflows({"workflows": [_wf("w", [step])]}, "a.yaml", [])


def test_operation_path_is_percent_decoded():
    ops = read_operations(_spec({"/a/{id}": {"get": {}}}), "s")
    cov = coverage(_one({"stepId": "s1", "operationPath": "x#/paths/~1a~1%7Bid%7D/get"}), ops)
    assert cov.unknown_steps == () and len(cov.covered) == 1


def test_a_literal_percent_path_key_still_matches():
    ops = read_operations(_spec({"/a%20b": {"get": {}}}), "s")
    cov = coverage(_one({"stepId": "s1", "operationPath": "x#/paths/~1a%20b/get"}), ops)
    assert cov.unknown_steps == () and len(cov.covered) == 1


def test_malformed_path_items_are_skipped_and_reported():
    spec = _spec(
        {
            "/a": "oops",
            "x-ext": {"get": {}},
            "notapath": {"get": {}},
            "/b": {"get": None, "post": "s", "put": {}},
            "/r": {"$ref": "#/x"},
        }
    )
    lines: list[str] = []
    assert [o.label for o in read_operations(spec, "s", lines)] == ["PUT /b"]
    prefixes = [
        "s:$.paths['/a']: expected object",
        "s:$.paths['notapath']: not a path",
        "s:$.paths['/b'].get: expected object",
        "s:$.paths['/b'].post: expected object",
        "s:$.paths['/r']: path item is a $ref",
    ]
    assert len(lines) == len(prefixes)
    assert all(line.startswith(prefix) for line, prefix in zip(lines, prefixes, strict=True))
    assert not any("x-ext" in line for line in lines)
    assert [o.label for o in read_operations(spec, "s")] == ["PUT /b"]


def test_duplicate_operation_ids_are_reported_and_the_first_wins():
    spec = _spec(
        {
            "/c": {"get": {"operationId": "dup"}},
            "/d": {"get": {"operationId": "dup"}},
            "/e": {"get": {"operationId": "only"}},
        }
    )
    lines: list[str] = []
    ops = read_operations(spec, "s", lines)
    assert lines == [
        "s:$.paths['/d'].get.operationId: duplicate operationId 'dup' (first at GET /c); "
        "a step naming it is matched to the first"
    ]
    cov = coverage(_one({"stepId": "s1", "operationId": "dup"}), ops)
    assert [(o.method, o.path) for o in cov.covered] == [("GET", "/c")]
    assert [cov.display(o) for o in ops] == ["dup (GET /c)", "dup (GET /d)", "only"]


def test_a_step_that_invokes_a_workflow_is_not_an_unknown_operation():
    steps = [
        {"stepId": "s1", "workflowId": "other"},
        {"stepId": "s2"},
        {"stepId": "s3", "operationId": "nope"},
    ]
    wfs = read_workflows({"workflows": [_wf("w", steps)]}, "a.yaml", [])
    cov = coverage(wfs, [])
    assert cov.unknown_steps == (("w", "s2", ""), ("w", "s3", "nope"))
    assert wfs[0].steps[0].workflow_ref == "other"


# Missing versus wrong type (#148)


@pytest.mark.parametrize(
    "doc,message",
    [
        ({}, "a.yaml:$.workflows: missing"),
        ({"workflows": None}, "a.yaml:$.workflows: expected array"),
        ([], "a.yaml:$.workflows: expected array"),
        ({"workflows": [{"steps": []}]}, "a.yaml:$.workflows[0].workflowId: missing"),
        ({"workflows": [{"workflowId": 7}]}, "a.yaml:$.workflows[0].workflowId: expected string"),
        ({"workflows": ["x"]}, "a.yaml:$.workflows[0].workflowId: expected string"),
        ({"workflows": [_wf("x", [{"operationId": "o"}])]}, "a.yaml:$.workflows[0].steps[0].stepId: missing"),
        ({"workflows": [_wf("x", [{"stepId": None}])]}, "a.yaml:$.workflows[0].steps[0].stepId: expected string"),
    ],
)
def test_an_absent_required_key_reads_missing_and_a_wrong_type_reads_expected(doc, message):
    with pytest.raises(ReportInputError) as caught:
        read_workflows(doc, "a.yaml", [])
    assert str(caught.value) == message


@pytest.mark.parametrize(
    "spec,message",
    [
        ({"openapi": "3.0.0"}, "openapi.json:$.paths: missing"),
        ({"paths": None}, "openapi.json:$.paths: expected object"),
        ([], "openapi.json:$.paths: expected object"),
    ],
)
def test_an_absent_paths_key_reads_missing(spec, message):
    with pytest.raises(ReportInputError) as caught:
        read_operations(spec, "openapi.json")
    assert str(caught.value) == message
