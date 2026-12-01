# tests/test_exposure_inputs.py
import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import fixture_journeys, fixture_journeys_md, fixture_synthesis, line_of
from exposurelib.journeys import JourneyInputError, load_journeys
from exposurelib.sites import SynthesisInputError, dependency_sites
from schema_check import validate

CONTRACTS = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts"


def _candidates_file(tmp_path, doc=None):
    path = tmp_path / "journeys.json"
    path.write_text(json.dumps(doc if doc is not None else fixture_journeys()), encoding="utf-8")
    return path


def _journeys_md(root, text):
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "journeys.md").write_text(text, encoding="utf-8")


def _md_with(doc):
    return f"# Journeys\n\n```json\n{json.dumps(doc)}\n```\n"


def test_confirmed_set_wins_over_candidates(tmp_path):
    confirmed = fixture_journeys()
    confirmed["candidates"] = confirmed["candidates"][:2]
    _journeys_md(tmp_path, _md_with(confirmed))
    source, journeys = load_journeys(tmp_path, _candidates_file(tmp_path))
    assert source == "confirmed"
    assert [j["id"] for j in journeys] == ["J1", "J2"]


def test_candidates_used_when_no_journeys_md(tmp_path):
    source, journeys = load_journeys(tmp_path, _candidates_file(tmp_path))
    assert source == "candidate"
    assert [j["id"] for j in journeys] == ["J1", "J2", "J3", "J4", "J5", "J6"]
    assert journeys[0] == {
        "id": "J1",
        "name": "Place an order",
        "business_criticality": "critical",
        "entry_point": "POST /orders",
        "evidence": [],
    }
    assert journeys[4]["evidence"][0] == "README.md:3"


def test_last_json_block_is_used(tmp_path):
    _journeys_md(tmp_path, fixture_journeys_md())
    assert fixture_journeys_md().count("```json") == 2
    source, journeys = load_journeys(tmp_path, None)
    assert source == "confirmed"
    assert len(journeys) == 6


def test_malformed_block_fails_and_does_not_fall_back(tmp_path):
    _journeys_md(tmp_path, "# Journeys\n\n```json\n{not json\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, _candidates_file(tmp_path))


def test_journeys_md_without_a_json_block_fails(tmp_path):
    _journeys_md(tmp_path, "# Journeys\n\nNo machine-readable block here.\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, _candidates_file(tmp_path))


def test_neither_source_fails(tmp_path):
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, None)


def test_user_supplied_journey_has_empty_evidence(tmp_path):
    doc = {"candidates": [{"id": "U1", "name": "Mine", "entry_point": "POST /x", "business_criticality": "high"}]}
    _journeys_md(tmp_path, _md_with(doc))
    _, journeys = load_journeys(tmp_path, None)
    assert journeys[0]["evidence"] == []


def test_duplicate_ids_fail(tmp_path):
    doc = fixture_journeys()
    doc["candidates"].append(copy.deepcopy(doc["candidates"][0]))
    with pytest.raises(JourneyInputError, match="J1"):
        load_journeys(tmp_path, _candidates_file(tmp_path, doc))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.update(business_criticality="urgent"),
        lambda c: c.update(business_criticality=None),
        lambda c: c.pop("entry_point"),
        lambda c: c.update(id=7),
        lambda c: c.update(evidence="README.md:3"),
    ],
)
def test_invalid_entries_fail_naming_the_file(tmp_path, mutate):
    doc = fixture_journeys()
    mutate(doc["candidates"][0])
    _journeys_md(tmp_path, _md_with(doc))
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, None)


def test_candidates_must_be_a_list(tmp_path):
    with pytest.raises(JourneyInputError, match="candidates"):
        load_journeys(tmp_path, _candidates_file(tmp_path, {"candidates": {}}))


def test_unreadable_candidates_file_fails(tmp_path):
    with pytest.raises(JourneyInputError, match=r"missing\.json"):
        load_journeys(tmp_path, tmp_path / "missing.json")


def test_fixture_synthesis_is_a_valid_synthesis_contract():
    schema = json.loads((CONTRACTS / "synthesis.schema.json").read_text(encoding="utf-8"))
    assert validate(fixture_synthesis(), schema, base_dir=CONTRACTS) == []
    node_ids = {n["id"] for n in fixture_synthesis()["graph"]["nodes"]}
    assert {"service:ci-cache", "package:requests-2.32.0", "component:api", "network:postgres-5432"} <= node_ids


def test_universe_is_run_services_and_packages_with_loading_sites():
    assert [d["id"] for d in dependency_sites(fixture_synthesis())] == [
        "package:libpq-16",
        "service:postgres",
        "service:redis",
        "service:smtp",
        "service:statsd",
        "service:stripe-api",
    ]


def test_used_by_evidence_is_a_site_and_duplicates_collapse():
    by_id = {d["id"]: d["sites"] for d in dependency_sites(fixture_synthesis())}
    db_site = f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}"
    assert by_id["service:redis"] == [f"app/cache.py:{line_of('app/cache.py', 'redis.Redis')}"]
    assert by_id["service:postgres"] == [f"docker-compose.yml:{line_of('docker-compose.yml', 'postgres:16')}", db_site]
    assert by_id["package:libpq-16"] == [db_site]
    assert by_id["service:smtp"] == [f"docker-compose.yml:{line_of('docker-compose.yml', 'mailhog')}"]


def test_failed_service_category_raises():
    doc = fixture_synthesis()
    doc["inventory"]["categories"]["service"]["status"] = "failed"
    doc["inventory"]["categories"]["service"]["dependencies"] = []
    with pytest.raises(SynthesisInputError, match="service"):
        dependency_sites(doc)


def test_missing_categories_yield_no_sites_and_bad_ids_or_evidence_are_rejected():
    doc = fixture_synthesis()
    del doc["inventory"]["categories"]["package"]
    assert "package:libpq-16" not in [d["id"] for d in dependency_sites(doc)]
    bad_id = fixture_synthesis()
    bad_id["inventory"]["categories"]["service"]["dependencies"][0]["id"] = "network:postgres"
    with pytest.raises(SynthesisInputError, match="network:postgres"):
        dependency_sites(bad_id)
    bad_ev = fixture_synthesis()
    bad_ev["inventory"]["categories"]["service"]["dependencies"][0]["evidence"] = [3]
    with pytest.raises(SynthesisInputError, match="evidence"):
        dependency_sites(bad_ev)
    dup = fixture_synthesis()
    deps = dup["inventory"]["categories"]["service"]["dependencies"]
    deps.append(copy.deepcopy(deps[0]))
    with pytest.raises(SynthesisInputError, match="duplicate"):
        dependency_sites(dup)
