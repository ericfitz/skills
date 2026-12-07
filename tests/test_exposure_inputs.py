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


def test_a_person_confirmed_document_wins_over_the_runs_journeys(tmp_path):
    run = _run(tmp_path)  # the run holds a sealed journeys.json with six candidates
    confirmed = fixture_journeys()
    confirmed["candidates"] = confirmed["candidates"][:2]
    _journeys_md(run, _md_with(confirmed))
    source, journeys = load_journeys(run)
    assert source == "confirmed"
    assert [j["id"] for j in journeys] == ["J1", "J2"]


def test_the_runs_journeys_are_read_when_there_is_no_published_document(tmp_path):
    run = _run(tmp_path)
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


def test_a_malformed_confirmed_document_does_not_fall_back_to_the_runs_journeys(tmp_path):
    run = _run(tmp_path)
    _journeys_md(run, "# Journeys\n\n```json\n{not json\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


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


# Restored behavior tests (sites.py and the journey rules are unchanged); inputs now come from a run.


def test_unterminated_trailing_fence_fails_instead_of_using_the_earlier_block(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, fixture_journeys_md() + '\n```json\n{"candidates": [\n')
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md.*unterminated"):
        load_journeys(run)


def test_empty_json_block_has_a_correct_message(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, "# J\n\n```json\n```\n\n```json\n```\n")
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md.*empty"):
        load_journeys(run)


def test_multiple_blocks_use_the_last_and_other_fences_do_not_confuse(tmp_path):
    run = _run(tmp_path, None)
    doc = fixture_journeys()
    doc["candidates"] = doc["candidates"][:1]
    _journeys_md(run, "```python\nx = 1\n```\n\n```json\n[1]\n```\n\n" + _md_with(doc) + "\n```text\ntrailing\n```\n")
    assert [j["id"] for j in load_journeys(run)[1]] == ["J1"]


def test_journeys_md_that_is_a_directory_fails(tmp_path):
    run = _run(tmp_path, None)
    (run.scan_root / "docs" / "journeys.md").mkdir(parents=True)
    with pytest.raises(JourneyInputError, match=r"docs/journeys\.md"):
        load_journeys(run)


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


def _load(tmp_path, doc, source):
    """load_journeys' result for `doc` supplied as the run's sealed journeys.json or as docs/journeys.md."""
    if source == "sealed":
        return load_journeys(make_run(tmp_path / "sealed", journeys=doc))[1]
    run = make_run(tmp_path / "md", journeys=None)
    _journeys_md(run, _md_with(doc))
    return load_journeys(run)[1]


SOURCES = ["sealed", "md"]


@pytest.mark.parametrize("source", SOURCES)
def test_trimmed_journeys_are_skipped(tmp_path, source):
    doc = fixture_journeys()
    doc["candidates"][2]["status"] = "trimmed"
    doc["candidates"][2]["trim_reason"] = "not a customer journey"
    expected = [i for i in _ids(doc) if i != doc["candidates"][2]["id"]]
    journeys = _load(tmp_path, doc, source)
    assert [j["id"] for j in journeys] == expected
    assert all(set(j) == {"id", "name", "business_criticality", "entry_point", "evidence"} for j in journeys)


@pytest.mark.parametrize("source", SOURCES)
def test_every_journey_trimmed_is_rejected(tmp_path, source):
    doc = fixture_journeys()
    for candidate in doc["candidates"]:
        candidate["status"] = "trimmed"
        candidate["trim_reason"] = "not a customer journey"
    with pytest.raises(JourneyInputError, match="every journey is trimmed"):
        _load(tmp_path, doc, source)


@pytest.mark.parametrize("source", SOURCES)
def test_unknown_status_is_rejected(tmp_path, source):
    doc = fixture_journeys()
    doc["candidates"][0]["status"] = "paused"
    with pytest.raises(JourneyInputError, match="status"):
        _load(tmp_path, doc, source)


@pytest.mark.parametrize("source", SOURCES)
def test_trimmed_without_a_reason_is_rejected(tmp_path, source):
    doc = fixture_journeys()
    doc["candidates"][0]["status"] = "trimmed"
    with pytest.raises(JourneyInputError, match="trim_reason"):
        _load(tmp_path, doc, source)


@pytest.mark.parametrize("source", SOURCES)
def test_dangling_cluster_member_is_rejected(tmp_path, source):
    doc = fixture_journeys()
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": [*_ids(doc), "J99"]}]
    with pytest.raises(JourneyInputError, match="'J99'"):
        _load(tmp_path, doc, source)


@pytest.mark.parametrize("source", SOURCES)
def test_embedded_personas_are_checked(tmp_path, source):
    personas = json.loads((CONTRACTS / "examples" / "personas.example.json").read_text(encoding="utf-8"))
    doc = fixture_journeys()
    doc["personas"] = personas
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": _ids(doc)}]
    for cand in doc["candidates"]:
        cand["persona_id"] = "P1"
    doc["candidates"][0]["persona_id"] = "P9"
    with pytest.raises(JourneyInputError, match="'P9'"):
        _load(tmp_path, doc, source)
    doc["candidates"][0]["persona_id"] = "P1"
    assert [j["id"] for j in _load(tmp_path / "ok", doc, source)] == sorted(_ids(doc))


def test_sealed_journeys_with_persona_ids_and_no_personas_load(tmp_path):
    doc = fixture_journeys()
    for cand in doc["candidates"]:
        cand["persona_id"] = "P9"
    doc["clusters"] = [{"id": "C1", "name": "All", "journey_ids": _ids(doc)}]
    assert [j["id"] for j in _load(tmp_path, doc, "sealed")] == sorted(_ids(doc))


def test_legacy_document_is_unchanged(tmp_path):
    run = _run(tmp_path, None)
    _journeys_md(run, fixture_journeys_md())
    _, journeys = load_journeys(run)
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


def test_a_confirmed_document_that_is_a_symlink_is_refused(tmp_path):
    run = _run(tmp_path)
    real = tmp_path / "elsewhere.md"
    real.write_text(_md_with(fixture_journeys()), encoding="utf-8")
    (run.scan_root / "docs").mkdir(parents=True, exist_ok=True)
    (run.scan_root / "docs" / "journeys.md").symlink_to(real)
    with pytest.raises(JourneyInputError) as raised:
        load_journeys(run)
    assert "docs/journeys.md is a symbolic link; the run reads only regular files: point it at the file itself" in str(
        raised.value
    )


def test_a_confirmed_document_is_read_from_the_checked_descriptor(tmp_path, monkeypatch):
    # no path-based stat or is_file between the check and the read: the check is the descriptor's own
    run = _run(tmp_path)
    _journeys_md(run, _md_with(fixture_journeys()))

    def no_path_checks(*args, **kwargs):
        raise AssertionError("a path-based check was used")

    monkeypatch.setattr(Path, "is_file", no_path_checks)
    monkeypatch.setattr(Path, "read_text", no_path_checks)
    source, _ = load_journeys(run)
    assert source == "confirmed"


def test_a_docs_path_that_is_a_file_falls_back_to_the_runs_journeys(tmp_path):
    run = _run(tmp_path)
    (run.scan_root / "docs").write_text("not a directory\n", encoding="utf-8")
    source, _ = load_journeys(run)
    assert source == "candidate"
