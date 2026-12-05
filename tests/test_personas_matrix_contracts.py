"""Contract tests for discover:personas, discover:access-matrix and the journeys additions."""

import copy
import json
from pathlib import Path

import discover_origins
import pytest
from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "discover" / "references" / "contracts"


def _load(name: str) -> tuple[dict, dict]:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text())
    example = json.loads((CONTRACTS / "examples" / f"{name}.example.json").read_text())
    return schema, example


def _candidate_props(schema: dict) -> dict:
    return schema["properties"]["candidates"]["items"]["properties"]


def test_new_schemas_are_profile_schemas():
    assert "personas" in discover_origins.PROFILE_SCHEMAS
    assert "access-matrix" in discover_origins.PROFILE_SCHEMAS


@pytest.mark.parametrize("name", ["personas", "journeys", "access-matrix"])
def test_examples_validate(name):
    schema, example = _load(name)
    assert validate(example, schema) == []


def test_enums_are_pinned():
    personas, _ = _load("personas")
    journeys, _ = _load("journeys")
    matrix, _ = _load("access-matrix")
    assert personas["properties"]["personas"]["items"]["properties"]["kind"]["enum"] == [
        "human",
        "automation",
    ]
    assert _candidate_props(journeys)["status"]["enum"] == ["kept", "trimmed"]
    cell = matrix["properties"]["cells"]["items"]["properties"]
    assert cell["access"]["enum"] == ["allowed", "denied", "conditional", "unknown"]
    assert cell["basis"]["enum"] == ["code", "docs", "code_and_docs", "none"]


# Each mutator sets one enum field to a value outside its enum and returns the
# start of the error the validator must report: the field's path and the value.


def _mut_persona_kind(ex):
    ex["personas"][0]["kind"] = "robot"
    return "$.personas[0].kind: 'robot' not in enum "


def _mut_candidate_status(ex):
    ex["candidates"][0]["status"] = "paused"
    return "$.candidates[0].status: 'paused' not in enum "


def _mut_cell_access(ex):
    ex["cells"][0]["access"] = "maybe"
    return "$.cells[0].access: 'maybe' not in enum "


def _mut_cell_basis(ex):
    ex["cells"][0]["basis"] = "guess"
    return "$.cells[0].basis: 'guess' not in enum "


def _conflict_index(ex):
    return next(i for i, c in enumerate(ex["cells"]) if c["doc_code_conflict"])


def _mut_conflict_docs_say(ex):
    i = _conflict_index(ex)
    ex["cells"][i]["doc_code_conflict"]["docs_say"] = "sometimes"
    return f"$.cells[{i}].doc_code_conflict.docs_say: 'sometimes' not in enum "


def _mut_conflict_code_says(ex):
    i = _conflict_index(ex)
    ex["cells"][i]["doc_code_conflict"]["code_says"] = "sometimes"
    return f"$.cells[{i}].doc_code_conflict.code_says: 'sometimes' not in enum "


@pytest.mark.parametrize(
    ("name", "mutate"),
    [
        ("personas", _mut_persona_kind),
        ("access-matrix", _mut_conflict_docs_say),
        ("access-matrix", _mut_conflict_code_says),
        ("journeys", _mut_candidate_status),
        ("access-matrix", _mut_cell_access),
        ("access-matrix", _mut_cell_basis),
    ],
)
def test_unknown_enum_values_are_rejected(name, mutate):
    schema, example = _load(name)
    bad = copy.deepcopy(example)
    expected = mutate(bad)
    errors = validate(bad, schema)
    assert errors and all(e.startswith(expected) for e in errors), errors


def test_journeys_additions_are_optional():
    schema, example = _load("journeys")
    old = copy.deepcopy(example)
    del old["clusters"]
    for cand in old["candidates"]:
        for key in ("persona_id", "status", "trim_reason"):
            cand.pop(key, None)
    assert validate(old, schema) == []
    assert schema["required"] == ["contract_version", "candidates", "sources_read"]
    required = schema["properties"]["candidates"]["items"]["required"]
    assert "actor" in required
    assert "persona_id" not in required


def test_cluster_needs_a_member():
    schema, example = _load("journeys")
    bad = copy.deepcopy(example)
    bad["clusters"][0]["journey_ids"] = []
    errors = validate(bad, schema)
    assert any("at least 1 item" in e for e in errors)


def test_examples_show_every_case():
    _, personas = _load("personas")
    _, journeys = _load("journeys")
    _, matrix = _load("access-matrix")
    assert {p["kind"] for p in personas["personas"]} == {"human", "automation"}
    assert any(p["evidence"] == [] for p in personas["personas"])
    trimmed = [c for c in journeys["candidates"] if c.get("status") == "trimmed"]
    assert len(trimmed) == 1 and trimmed[0]["trim_reason"]
    cells = matrix["cells"]
    assert {c["access"] for c in cells} == {"allowed", "denied", "conditional", "unknown"}
    assert sum(1 for c in cells if c["doc_code_conflict"] is not None) == 1
    assert sum(1 for c in cells if c["basis"] == "docs") == 1


def test_matrix_example_covers_personas_by_kept_journeys():
    _, personas = _load("personas")
    _, journeys = _load("journeys")
    _, matrix = _load("access-matrix")
    kept = [c["id"] for c in journeys["candidates"] if c.get("status") == "kept"]
    expected = {(p["id"], j) for p in personas["personas"] for j in kept}
    pairs = [(c["persona_id"], c["journey_id"]) for c in matrix["cells"]]
    assert len(pairs) == len(set(pairs))
    assert set(pairs) == expected
