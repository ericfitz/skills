"""Cite checking and acceptance of model-written summaries."""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from run_report_fixtures import FULL, SUMMARIES, pairs

from runreport.inputs import InputSpec, load_bundle
from runreport.model import build_model
from runreport.summaries import SUMMARY_KEYS, load_summaries, schema_errors, unresolved_cites


def _model(names=None):
    specs = [InputSpec(p, s) for p, s in pairs(FULL, names)]
    return build_model(load_bundle(specs, FULL / "openapi.yaml"))


model = _model()


def test_valid_summaries_are_all_accepted():
    prose = load_summaries(FULL / "summaries.json", model)
    assert prose.status == "used" and prose.note is None
    assert set(prose.sections) == set(SUMMARY_KEYS)
    assert prose.replaced == []
    assert prose.headline and prose.lede
    assert prose.sections["journeys"].cites[0] == ("journey", "J1")
    assert prose.findings and all(isinstance(c, tuple) for f in prose.findings for c in f["cites"])
    assert set(prose.journeys) == {"J1", "J2", "J4"} and set(prose.personas) == {"P1"}


def test_bad_cite_is_replaced_and_listed():
    prose = load_summaries(SUMMARIES / "bad-cite.json", model)
    assert prose.status == "used" and "journeys" not in prose.sections and "stack" in prose.sections
    assert "J99" not in prose.journeys and len(prose.findings) == 1
    assert any("journey:J99" in line for line in prose.replaced)
    assert any("service:nope" in line for line in prose.replaced)
    assert any("journeys J99" in line and "unknown id" in line for line in prose.replaced)


def test_malformed_is_ignored_with_a_note():
    prose = load_summaries(SUMMARIES / "malformed.json", model)
    assert prose.status == "malformed" and "$.sections" in prose.note
    assert prose.sections == {} and prose.findings == [] and prose.headline is None


def test_absent_summaries():
    prose = load_summaries(None, model)
    assert prose.status == "absent" and prose.sections == {} and prose.replaced == []


def test_unparseable_and_missing_files_are_malformed_not_errors(tmp_path):
    bad = tmp_path / "s.json"
    bad.write_text("{nope")
    assert load_summaries(bad, model).status == "malformed"
    assert load_summaries(tmp_path / "missing.json", model).status == "malformed"
    binary = tmp_path / "b.json"
    binary.write_bytes(b"\xff\xfe")
    assert load_summaries(binary, model).status == "malformed"


def test_unsupported_version_is_malformed(tmp_path):
    data = json.loads((FULL / "summaries.json").read_text())
    data["contract_version"] = "2.0.0"
    path = tmp_path / "s.json"
    path.write_text(json.dumps(data))
    assert load_summaries(path, model).status == "malformed"


def test_cite_into_absent_contract_is_replaced():
    no_scenarios = _model(["journeys.md", "personas.json", "synthesis.json", "docs.json"])
    prose = load_summaries(FULL / "summaries.json", no_scenarios)
    assert any("scenario:S1" in line for line in prose.replaced)
    assert "plans" not in prose.sections


def test_schema_errors_and_unresolved_cites_helpers():
    assert schema_errors(SUMMARIES / "malformed.json")
    assert schema_errors(FULL / "summaries.json") == []
    assert schema_errors(FULL / "nope.json")
    assert unresolved_cites(SUMMARIES / "bad-cite.json", model) == ["journey:J99", "service:nope"]
    assert unresolved_cites(FULL / "summaries.json", model) == []


def _with(tmp_path, edit):
    data = json.loads((FULL / "summaries.json").read_text(encoding="utf-8"))
    edit(data)
    path = tmp_path / "s.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _stray_top(data):
    data["overview"] = "x"


def _stray_section_key(data):
    data["sections"]["stack"]["extra"] = 1


def _stray_journey_key(data):
    data["journeys"]["J1"]["extra"] = 1


def _stray_persona_key(data):
    data["personas"]["P1"]["extra"] = 1


def _stray_finding_key(data):
    data["findings"][0]["persona"] = "P1"


@pytest.mark.parametrize(
    "edit", [_stray_top, _stray_section_key, _stray_journey_key, _stray_persona_key, _stray_finding_key]
)
def test_unrecognized_keys_are_rejected_at_every_level(tmp_path, edit):
    assert schema_errors(_with(tmp_path, edit))
    assert load_summaries(_with(tmp_path, edit), model).status == "malformed"


def test_every_object_level_of_the_schema_is_closed():
    schema = json.loads((REPO / "report/references/contracts/summaries.schema.json").read_text(encoding="utf-8"))

    def objects(node, path="$"):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                yield path, node
            for key, value in node.items():
                yield from objects(value, f"{path}/{key}")

    found = list(objects(schema))
    assert len(found) >= 14
    assert [p for p, n in found if n.get("additionalProperties") is not False] == []


def test_a_summary_for_a_trimmed_journey_is_replaced_and_listed(tmp_path):
    def edit(data):
        data["journeys"]["J3"] = {"text": "Trimmed one.", "cites": []}

    prose = load_summaries(_with(tmp_path, edit), model)
    assert "J3" not in prose.journeys
    assert prose.replaced == ["journeys J3: journey is trimmed; summaries are shown for kept journeys only"]
    assert set(prose.journeys) == {"J1", "J2", "J4"}
