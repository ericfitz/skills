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
    _journeys_md(tmp_path, "```json\n" + "[" * 200000 + "\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, None)


def test_huge_integer_block_fails_with_a_named_error(tmp_path):
    _journeys_md(tmp_path, '```json\n{"candidates": ' + "9" * 10000 + "}\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, None)


def test_candidates_file_with_pathological_json_fails_named(tmp_path):
    path = tmp_path / "deep.json"
    path.write_text("[" * 200000, encoding="utf-8")
    with pytest.raises(JourneyInputError, match=r"deep\.json"):
        load_journeys(tmp_path, path)
    path.write_text('{"candidates": ' + "9" * 10000 + "}", encoding="utf-8")
    with pytest.raises(JourneyInputError, match=r"deep\.json"):
        load_journeys(tmp_path, path)


def test_unterminated_trailing_fence_fails_instead_of_using_the_earlier_block(tmp_path):
    _journeys_md(tmp_path, fixture_journeys_md() + '\n```json\n{"candidates": [\n')
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md.*unterminated"):
        load_journeys(tmp_path, None)


def test_empty_json_block_has_a_correct_message(tmp_path):
    _journeys_md(tmp_path, "# J\n\n```json\n```\n\n```json\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md.*empty"):
        load_journeys(tmp_path, None)


def test_multiple_blocks_use_the_last_and_other_fences_do_not_confuse(tmp_path):
    doc = fixture_journeys()
    doc["candidates"] = doc["candidates"][:1]
    text = "```python\nx = 1\n```\n\n```json\n[1]\n```\n\n" + _md_with(doc) + "\n```text\ntrailing\n```\n"
    _journeys_md(tmp_path, text)
    _, journeys = load_journeys(tmp_path, None)
    assert [j["id"] for j in journeys] == ["J1"]


def test_journeys_md_that_is_a_directory_fails(tmp_path):
    (tmp_path / "docs" / "journeys.md").mkdir(parents=True)
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(tmp_path, _candidates_file(tmp_path))


@pytest.mark.parametrize("category", ["service", "package"])
def test_absent_category_raises_naming_the_discovery_skill(category):
    doc = fixture_synthesis()
    del doc["inventory"]["categories"][category]
    with pytest.raises(SynthesisInputError, match=f"discover:{category}"):
        dependency_sites(doc)


@pytest.mark.parametrize("category", ["service", "package"])
def test_failed_category_raises(category):
    doc = fixture_synthesis()
    doc["inventory"]["categories"][category]["status"] = "failed"
    with pytest.raises(SynthesisInputError, match=category):
        dependency_sites(doc)


def test_not_applicable_package_category_is_accepted():
    doc = fixture_synthesis()
    doc["inventory"]["categories"]["package"].update(status="not-applicable", dependencies=[])
    assert "package:libpq-16" not in [d["id"] for d in dependency_sites(doc)]


@pytest.mark.parametrize("status", ["discoverd", None, "ok", 3])
def test_unknown_category_status_raises(status):
    doc = fixture_synthesis()
    doc["inventory"]["categories"]["service"]["status"] = status
    with pytest.raises(SynthesisInputError, match="status"):
        dependency_sites(doc)


def _svc(doc):
    return doc["inventory"]["categories"]["service"]["dependencies"][0]


def _pkg(doc):
    return doc["inventory"]["categories"]["package"]["dependencies"][0]


MALFORMED = [
    ("service category is a str", lambda d: d["inventory"]["categories"].update(service="x"), "service"),
    ("package category is a list", lambda d: d["inventory"]["categories"].update(package=[]), "package"),
    (
        "dependency is a str",
        lambda d: d["inventory"]["categories"]["service"]["dependencies"].append("x"),
        "dependencies",
    ),
    ("used_by null", lambda d: _svc(d)["details"].update(used_by=None), "used_by"),
    ("used_by is a dict", lambda d: _svc(d)["details"].update(used_by={}), "used_by"),
    ("used_by item is a str", lambda d: _svc(d)["details"].update(used_by=["x"]), "used_by"),
    ("details is a str", lambda d: _svc(d).update(details="x"), "details"),
    ("loading_sites null", lambda d: _pkg(d)["details"].update(loading_sites=None), "loading_sites"),
    ("loading_sites item is a str", lambda d: _pkg(d)["details"].update(loading_sites=["x"]), "loading_sites"),
    ("package details is a list", lambda d: _pkg(d).update(details=[]), "details"),
    ("service lifecycle missing", lambda d: _svc(d).pop("lifecycle"), "lifecycle"),
    ("service lifecycle odd", lambda d: _svc(d).update(lifecycle="runtime"), "lifecycle"),
]


@pytest.mark.parametrize(("label", "mutate", "needle"), MALFORMED, ids=[m[0] for m in MALFORMED])
def test_malformed_synthesis_shapes_raise_synthesis_input_error(label, mutate, needle):
    doc = fixture_synthesis()
    mutate(doc)
    with pytest.raises(SynthesisInputError, match=needle):
        dependency_sites(doc)


def _ids(doc):
    return [c["id"] for c in doc["candidates"]]


def _both_sources(tmp_path, doc):
    """load_journeys results for a docs/journeys.md block and for a --journeys file."""
    md_root = tmp_path / "md"
    md_root.mkdir()
    _journeys_md(md_root, _md_with(doc))
    file_root = tmp_path / "file"
    file_root.mkdir()
    return load_journeys(md_root, None)[1], load_journeys(file_root, _candidates_file(file_root, doc))[1]


def _load_md(tmp_path, doc):
    _journeys_md(tmp_path, _md_with(doc))
    return load_journeys(tmp_path, None)[1]


def test_trimmed_journeys_are_skipped_in_both_sources(tmp_path):
    doc = fixture_journeys()
    doc["candidates"][2]["status"] = "trimmed"
    doc["candidates"][2]["trim_reason"] = "not a customer journey"
    expected = [i for i in _ids(doc) if i != doc["candidates"][2]["id"]]
    for journeys in _both_sources(tmp_path, doc):
        assert [j["id"] for j in journeys] == expected
        assert all(set(j) == {"id", "name", "business_criticality", "entry_point", "evidence"} for j in journeys)


def test_every_journey_trimmed_is_rejected(tmp_path):
    doc = fixture_journeys()
    for candidate in doc["candidates"]:
        candidate["status"] = "trimmed"
        candidate["trim_reason"] = "not a customer journey"
    with pytest.raises(JourneyInputError, match="every journey is trimmed"):
        _load_md(tmp_path, doc)
    with pytest.raises(JourneyInputError, match="every journey is trimmed"):
        load_journeys(tmp_path, _candidates_file(tmp_path, doc))


def test_unknown_status_is_rejected(tmp_path):
    doc = fixture_journeys()
    doc["candidates"][0]["status"] = "paused"
    with pytest.raises(JourneyInputError, match="status"):
        _load_md(tmp_path, doc)


def test_trimmed_without_a_reason_is_rejected(tmp_path):
    doc = fixture_journeys()
    doc["candidates"][0]["status"] = "trimmed"
    with pytest.raises(JourneyInputError, match="trim_reason"):
        _load_md(tmp_path, doc)


def test_dangling_cluster_member_is_rejected(tmp_path):
    doc = fixture_journeys()
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": [*_ids(doc), "J99"]}]
    with pytest.raises(JourneyInputError, match="'J99'"):
        _load_md(tmp_path, doc)


def test_embedded_personas_are_checked(tmp_path):
    personas = json.loads((CONTRACTS / "examples" / "personas.example.json").read_text(encoding="utf-8"))
    doc = fixture_journeys()
    doc["personas"] = personas
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": _ids(doc)}]
    for cand in doc["candidates"]:
        cand["persona_id"] = "P1"
    doc["candidates"][0]["persona_id"] = "P9"
    with pytest.raises(JourneyInputError, match="'P9'"):
        _load_md(tmp_path, doc)
    doc["candidates"][0]["persona_id"] = "P1"
    assert [j["id"] for j in _load_md(tmp_path, doc)] == sorted(_ids(doc))


def test_candidate_file_with_persona_ids_and_no_personas_loads(tmp_path):
    doc = fixture_journeys()
    for cand in doc["candidates"]:
        cand["persona_id"] = "P9"
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": _ids(doc)}]
    _, journeys = load_journeys(tmp_path, _candidates_file(tmp_path, doc))
    assert [j["id"] for j in journeys] == sorted(_ids(doc))


def test_legacy_document_is_unchanged(tmp_path):
    _journeys_md(tmp_path, fixture_journeys_md())
    _, journeys = load_journeys(tmp_path, None)
    expected = sorted(
        (
            {
                "id": c["id"],
                "name": c["name"],
                "business_criticality": c["business_criticality"],
                "entry_point": c["entry_point"],
                "evidence": list(c["evidence"]),
            }
            for c in fixture_journeys()["candidates"]
        ),
        key=lambda j: j["id"],
    )
    assert journeys == expected
    assert len(journeys) == 6
