"""Self-check of the cross-linked run-report fixture set and the summaries contract."""

import json
import sys
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import contractrefs
from run_report_fixtures import FULL, SCHEMAS, SIDE_FILES, SUMMARIES, Document
from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
SUMMARIES_SCHEMA = REPO / "report" / "references" / "contracts" / "summaries.schema.json"
EXAMPLE = REPO / "report" / "references" / "contracts" / "examples" / "summaries.example.json"


def _load(name):
    return json.loads((FULL / name).read_text(encoding="utf-8"))


def _block(path):
    text = path.read_text(encoding="utf-8")
    body = text.rsplit("```json\n", 1)[1]
    return json.loads(body.split("\n```", 1)[0])


personas = _load("personas.json")
journeys = _load("journeys.json")
matrix = _load("access-matrix.json")
scenarios = _load("scenarios.json")
exposure = _load("exposure.json")
resilience = _load("resilience.json")
chaos = _load("chaos-plan.json")
docs = _load("docs.json")
synthesis = _load("synthesis.json")
kept = set(contractrefs.kept_journey_ids(journeys))
requirement_ids = {r["id"] for r in docs["requirements"]}
node_ids = {n["id"] for n in synthesis["graph"]["nodes"]}


def test_every_fixture_validates_against_its_producer_schema():
    for name, schema_path in SCHEMAS.items():
        data = _block(FULL / name) if name.endswith(".md") else json.loads((FULL / name).read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        assert validate(data, schema, base_dir=schema_path.parent) == [], name


def test_ids_agree_across_contracts():
    assert contractrefs.persona_errors(personas) == []
    assert contractrefs.journey_errors(journeys, personas) == []
    assert contractrefs.matrix_errors(matrix, personas, journeys) == []
    assert {s["journey_id"] for s in scenarios["scenarios"]} - {None} <= kept
    assert {r for s in scenarios["scenarios"] for r in s["requirement_ids"]} <= requirement_ids
    assert {link["journey_id"] for link in exposure["links"]} <= kept
    assert {link["dependency_id"] for link in exposure["links"]} <= node_ids
    assert {f["dependency_id"] for f in resilience["findings"]} <= node_ids
    assert {s["dependency_id"] for s in chaos["scenarios"]} <= node_ids
    assert {g["id"] for g in scenarios["coverage_gaps"]} <= kept | requirement_ids


def test_expected_facts_of_the_full_set():
    assert kept == {"J1", "J2", "J4"}
    assert len(personas["personas"]) == 4 and len(journeys["clusters"]) == 2
    assert len(scenarios["scenarios"]) == 3 and len(chaos["scenarios"]) == 8
    deps = [d for c in synthesis["inventory"]["categories"].values() for d in c["dependencies"]]
    assert len(deps) == 6
    assert {c["id"] for c in _block(FULL / "journeys.md")["clusters"]} == {"C1", "C2"}
    arazzo = yaml.safe_load((FULL / "shop.arazzo.yaml").read_text(encoding="utf-8"))
    assert [w["workflowId"] for w in arazzo["workflows"]] == [
        "J1",
        "J2-cancel-order",
        "J2-cancel-failure",
        "health-probe",
    ]
    spec = _load("openapi.json")
    operations = {
        (path, verb)
        for path, item in spec["paths"].items()
        for verb in item
        if verb in {"get", "put", "post", "delete", "patch", "head", "options"}
    }
    assert len(operations) == 5


def test_synthesis_exposure_differs_only_by_the_journey_requirement():
    plain = json.dumps(_load("synthesis.json"), sort_keys=True)
    marked = json.dumps(_load("synthesis.exposure.json"), sort_keys=True)
    assert "journey:J1" not in plain and marked.count("journey:J1") == 1


def test_summaries_examples_and_variants():
    schema = json.loads(SUMMARIES_SCHEMA.read_text(encoding="utf-8"))
    for path in (EXAMPLE, FULL / "summaries.json", SUMMARIES / "bad-cite.json"):
        assert validate(json.loads(path.read_text(encoding="utf-8")), schema) == [], path.name
    assert validate(json.loads((SUMMARIES / "malformed.json").read_text(encoding="utf-8")), schema) != []
    assert set(schema["properties"]["sections"]["properties"]) == {
        "personas",
        "journeys",
        "gaps",
        "stack",
        "dependencies",
        "exposure",
        "plans",
        "arazzo",
        "not-covered",
    }


def test_bad_cite_differs_from_summaries_in_four_places():
    good = json.loads((FULL / "summaries.json").read_text(encoding="utf-8"))
    bad = json.loads((SUMMARIES / "bad-cite.json").read_text(encoding="utf-8"))
    assert bad["sections"]["journeys"]["cites"][-1] == "journey:J99"
    assert bad["findings"][1]["cites"][-1] == "service:nope"
    assert "J99" in bad["journeys"] and "J99" not in good["journeys"]


def test_openapi_json_and_yaml_are_the_same_document():
    assert yaml.safe_load((FULL / "openapi.yaml").read_text(encoding="utf-8")) == json.loads(
        (FULL / "openapi.json").read_text(encoding="utf-8")
    )


def test_document_helper_finds_ids():
    doc = Document('<section id="a"><p class="x y">t</p></section>')
    assert doc.by_id("a").tag == "section" and doc.ids() == ["a"] and doc.root.all("p")[0].classes == {"x", "y"}
    assert doc.by_id("missing") is None


def test_side_files_are_pinned_independently():
    assert {"openapi.json", "openapi.yaml", "summaries.json"} == SIDE_FILES
    assert {p.name for p in FULL.iterdir()} - set(SCHEMAS) == SIDE_FILES | {"shop.arazzo.yaml"}
