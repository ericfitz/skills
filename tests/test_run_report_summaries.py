"""Cite checking and acceptance of model-written summaries."""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
import pytest
import runfiles
from run_report_fixtures import FULL, SUMMARIES, copy_full, load_fixtures, new_run
from runfiles_fixtures import install

from runreport.model import build_model
from runreport.summaries import SUMMARY_KEYS, load_summaries, schema_errors, unresolved_cites


def _model(names=None):
    return build_model(load_fixtures(names))


model = _model()


def test_valid_summaries_are_all_accepted():
    prose = load_summaries((FULL / "summaries.json").read_bytes(), model)
    assert prose.status == "used" and prose.note is None
    assert set(prose.sections) == set(SUMMARY_KEYS)
    assert prose.replaced == []
    assert prose.headline and prose.lede
    assert prose.sections["journeys"].cites[0] == ("journey", "J1")
    assert prose.findings and all(isinstance(c, tuple) for f in prose.findings for c in f["cites"])
    assert set(prose.journeys) == {"J1", "J2", "J4"} and set(prose.personas) == {"P1"}


def test_bad_cite_is_replaced_and_listed():
    prose = load_summaries((SUMMARIES / "bad-cite.json").read_bytes(), model)
    assert prose.status == "used" and "journeys" not in prose.sections and "stack" in prose.sections
    assert "J99" not in prose.journeys and len(prose.findings) == 1
    assert any("journey:J99" in line for line in prose.replaced)
    assert any("service:nope" in line for line in prose.replaced)
    assert any("journeys J99" in line and "unknown id" in line for line in prose.replaced)


def test_malformed_is_ignored_with_a_note():
    prose = load_summaries((SUMMARIES / "malformed.json").read_bytes(), model)
    assert prose.status == "malformed" and "$.sections" in prose.note
    assert prose.sections == {} and prose.findings == [] and prose.headline is None


def test_absent_summaries():
    prose = load_summaries(None, model)
    assert prose.status == "absent" and prose.sections == {} and prose.replaced == []


def test_unparseable_and_undecodable_text_is_malformed_not_an_error():
    assert load_summaries("{nope", model).status == "malformed"
    assert load_summaries(b"\xff\xfe\x00", model).status == "malformed"


def test_unsupported_version_is_malformed(tmp_path):
    data = json.loads((FULL / "summaries.json").read_text())
    data["contract_version"] = "2.0.0"
    path = tmp_path / "s.json"
    path.write_text(json.dumps(data))
    assert load_summaries(path.read_bytes(), model).status == "malformed"


def test_cite_into_absent_contract_is_replaced():
    no_scenarios = _model(["journeys.md", "personas.json", "synthesis.json", "docs.json"])
    prose = load_summaries((FULL / "summaries.json").read_bytes(), no_scenarios)
    assert any("scenario:S1" in line for line in prose.replaced)
    assert "plans" not in prose.sections


def test_schema_errors_and_unresolved_cites_helpers():
    assert schema_errors((SUMMARIES / "malformed.json").read_text())
    good = (FULL / "summaries.json").read_text()
    assert schema_errors(good) == []
    assert unresolved_cites((SUMMARIES / "bad-cite.json").read_text(), model) == ["journey:J99", "service:nope"]
    assert unresolved_cites(good, model) == []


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
    assert schema_errors(_with(tmp_path, edit).read_text())
    assert load_summaries(_with(tmp_path, edit).read_bytes(), model).status == "malformed"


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

    prose = load_summaries(_with(tmp_path, edit).read_bytes(), model)
    assert "J3" not in prose.journeys
    assert prose.replaced == ["journeys J3: journey is trimmed; summaries are shown for kept journeys only"]
    assert set(prose.journeys) == {"J1", "J2", "J4"}


@pytest.mark.parametrize("copy_text", [None, "{}"], ids=["missing", "altered"])
def test_the_report_uses_the_stored_summaries_whatever_its_copy_holds(tmp_path, copy_text):
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target))
    install(run, "summaries.json", FULL / "summaries.json")
    copy = runfiles.sealed_path(run, "summaries.json")
    copy.unlink()
    if copy_text is not None:
        copy.write_text(copy_text, encoding="utf-8")
    assert cli.main([str(target), "--run", run.run_id]) == 0
    page = runfiles.sealed_path(run, "run-report.html").read_text(encoding="utf-8")
    assert "Order placement is covered; settlement is not." in page
    assert "Summaries were not used" not in page
