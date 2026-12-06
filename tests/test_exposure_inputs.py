# tests/test_exposure_inputs.py
import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import fixture_journeys, fixture_journeys_md, fixture_synthesis, line_of, make_run, plant
from runfiles_fixtures import foreign
from exposurelib.journeys import JourneyInputError, load_journeys
from exposurelib.sites import SynthesisInputError, dependency_sites
from schema_check import validate

CONTRACTS = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts"


def _run(tmp_path, journeys=True):
    """A run whose scan root is tmp_path/repo; `journeys` is the sealed journeys.json (True: the fixture; None: none)."""
    return make_run(tmp_path / "repo", journeys=journeys)


def _journeys_md(run, text):
    (run.scan_root / "docs").mkdir(parents=True, exist_ok=True)
    (run.scan_root / "docs" / "journeys.md").write_text(text, encoding="utf-8")


def _md_with(doc):
    return f"# Journeys\n\n```json\n{json.dumps(doc)}\n```\n"


def test_the_runs_journeys_win_over_the_published_document(tmp_path):
    run = _run(tmp_path)
    confirmed = fixture_journeys()
    confirmed["candidates"] = confirmed["candidates"][:2]
    _journeys_md(run, _md_with(confirmed))
    source, journeys = load_journeys(run)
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


def test_the_published_document_is_read_when_the_run_has_no_journeys(tmp_path):
    run = _run(tmp_path, None)
    confirmed = fixture_journeys()
    confirmed["candidates"] = confirmed["candidates"][:2]
    _journeys_md(run, _md_with(confirmed))
    source, journeys = load_journeys(run)
    assert source == "confirmed"
    assert [j["id"] for j in journeys] == ["J1", "J2"]


def test_last_json_block_is_used(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, fixture_journeys_md())
    assert fixture_journeys_md().count("```json") == 2
    source, journeys = load_journeys(run)
    assert source == "confirmed"
    assert len(journeys) == 6


def test_malformed_block_fails_and_does_not_fall_back(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, "# Journeys\n\n```json\n{not json\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


def test_journeys_md_without_a_json_block_fails(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, "# Journeys\n\nNo machine-readable block here.\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


def test_neither_source_fails(tmp_path):
    run = _run(tmp_path, None)
    with pytest.raises(JourneyInputError, match=r"journeys\.json.*docs/journeys\.md|docs/journeys\.md"):
        load_journeys(run)


def test_user_supplied_journey_has_empty_evidence(tmp_path):
    run = _run(tmp_path, None)
    doc = {"candidates": [{"id": "U1", "name": "Mine", "entry_point": "POST /x", "business_criticality": "high"}]}
    _journeys_md(run, _md_with(doc))
    _, journeys = load_journeys(run)
    assert journeys[0]["evidence"] == []


def test_duplicate_ids_fail(tmp_path):
    doc = fixture_journeys()
    doc["candidates"].append(copy.deepcopy(doc["candidates"][0]))
    with pytest.raises(JourneyInputError, match="J1"):
        load_journeys(_run(tmp_path, doc))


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
    run = _run(tmp_path, None)
    doc = fixture_journeys()
    mutate(doc["candidates"][0])
    _journeys_md(run, _md_with(doc))
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


def test_candidates_must_be_a_list(tmp_path):
    with pytest.raises(JourneyInputError, match="candidates"):
        load_journeys(_run(tmp_path, {"candidates": {}}))


def test_a_journeys_file_of_another_run_is_refused(tmp_path):
    run, other = _run(tmp_path), make_run(tmp_path / "other")
    foreign(run, other, "journeys.json")
    with pytest.raises(JourneyInputError, match=rf"{run.run_id}.*{other.run_id}"):
        load_journeys(run)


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


def test_bad_ids_evidence_and_duplicates_are_rejected():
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


# Fix round 1


def test_deeply_nested_block_fails_with_a_named_error(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, "```json\n" + "[" * 200000 + "\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


def test_huge_integer_block_fails_with_a_named_error(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, '```json\n{"candidates": ' + "9" * 10000 + "}\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


def test_sealed_journeys_with_pathological_json_fail_named(tmp_path):
    run = _run(tmp_path, None)
    plant(run, "journeys.json", "[" * 200000)
    with pytest.raises(JourneyInputError, match=r"journeys\."):
        load_journeys(run)
    plant(run, "journeys.json", '{"candidates": ' + "9" * 10000 + "}")
    with pytest.raises(JourneyInputError, match=r"journeys\."):
        load_journeys(run)
