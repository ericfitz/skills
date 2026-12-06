import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chaos_fixtures import (
    PROFILE,
    add_dependency,
    exposure_doc,
    exposure_with,
    finding,
    irreversible_table,
    resilience_doc,
    synthesis_doc,
)
from chaoslib.cli import ChaosError
from chaoslib.inputs import (
    CATEGORIES,
    CATEGORY_STATES,
    CONFIDENCES,
    CRITICALITIES,
    HANDLING_KINDS,
    JOURNEY_SOURCES,
    LINK_STATUSES,
    SIGNAL_KINDS,
    STATUSES,
    is_file_line,
    read_exposure,
    read_profile,
    read_resilience,
    read_synthesis,
    require_same_analysis,
)


def _finding(result: dict, finding_id: str) -> dict:
    return next(f for f in result["findings"] if f["id"] == finding_id)


def _schema(name: str) -> dict:
    path = Path(__file__).resolve().parents[1] / "discover/references/contracts" / name
    return json.loads(path.read_text())


def test_constants_match_the_published_schemas():
    res = _schema("resilience.schema.json")["properties"]
    exp = _schema("exposure.schema.json")["properties"]
    item = res["findings"]["items"]["properties"]
    signal = item["remediation"]["items"]["properties"]["expected_signal"]["properties"]
    states = res["coverage"]["properties"]["categories"]["properties"]
    assert sorted(HANDLING_KINDS) == sorted(item["handling"]["items"]["properties"]["kind"]["enum"])
    assert sorted(STATUSES) == sorted(item["status"]["enum"])
    assert sorted(CONFIDENCES) == sorted(item["confidence"]["enum"])
    assert sorted(SIGNAL_KINDS) == sorted(signal["kind"]["enum"])
    assert sorted(CATEGORIES) == sorted(set(states) - {"package"})
    for category in states:
        assert sorted(CATEGORY_STATES) == sorted(states[category]["properties"]["status"]["enum"])
    assert sorted(CRITICALITIES) == sorted(exp["journeys"]["items"]["properties"]["business_criticality"]["enum"])
    assert sorted(LINK_STATUSES) == sorted(exp["links"]["items"]["properties"]["status"]["enum"])
    assert sorted(JOURNEY_SOURCES) == sorted(exp["journey_source"]["enum"])
    # orderings the sort keys depend on
    assert STATUSES == ("gap", "partial", "not_assessable", "covered")
    assert CATEGORIES == ("config", "network", "platform", "security", "service")
    assert SIGNAL_KINDS == ("metric", "alarm", "log", "behavior")
    assert CRITICALITIES == ("critical", "high", "medium", "low")
    assert LINK_STATUSES == ("reachable", "not_reached", "unresolved")
    assert CATEGORY_STATES == ("discovered", "not-applicable", "failed", "not-run")


@pytest.mark.parametrize(
    "value, expected",
    [
        ("internal/db/pool.go:20", True),
        ("a:1", True),
        ("pool.go", False),
        ("pool.go:0", False),
        ("pool.go:-3", False),
        ("pool.go:x", False),
        (":20", False),
        ("a:b:7", True),
        ("pool.go:", False),
        (12, False),
        (None, False),
        (["a:1"], False),
    ],
)
def test_is_file_line(value, expected):
    assert is_file_line(value) is expected


def test_reads_the_published_resilience_example():
    result = read_resilience(resilience_doc())
    assert len(result["findings"]) == 9
    assert result["categories"] == {
        "config": "not-run",
        "network": "discovered",
        "platform": "not-run",
        "security": "not-run",
        "service": "discovered",
    }
    assert result["target"] == "/abs/path/to/repo"
    assert result["ref"] is None
    assert result["contract_version"] == "1.0.0"
    assert result["assumptions"][0]["finding_ids"] == ["network:postgres-5432/high_latency"]
    assert result["synthesis_sha256"] == resilience_doc()["inputs"]["synthesis_sha256"]


def test_remediation_signals_are_extracted():
    found = _finding(read_resilience(resilience_doc()), "service:postgres-primary/error_response")
    assert found["signals"][0]["kind"] == "metric"
    assert found["signals"][0]["conventions"][0]["evidence"] == "internal/db/pool.go:20"
    assert found["handling"][0] == {
        "kind": "log",
        "evidence": "internal/db/pool.go:47",
        "description": None,
    }


def test_absent_category_reads_as_not_run():
    doc = resilience_doc()
    del doc["coverage"]["categories"]["network"]
    assert read_resilience(doc)["categories"]["network"] == "not-run"


def test_failed_category_is_kept_distinct_from_discovered():
    doc = resilience_doc()
    doc["coverage"]["categories"]["service"]["status"] = "failed"
    assert read_resilience(doc)["categories"]["service"] == "failed"


def test_reads_the_published_synthesis_example():
    result = read_synthesis(synthesis_doc())
    assert "package:pgx-v5-5.5.0" not in result["dependencies"]
    postgres = result["dependencies"]["service:postgres-primary"]
    assert postgres["descriptor"] == [
        {"name": "kind", "value": "database"},
        {"name": "protocol", "value": "postgres"},
        {"name": "managed_by", "value": "compose"},
        {"name": "config_key", "value": "DATABASE_URL"},
    ]
    assert postgres["category"] == "service"
    assert postgres["evidence"] == ["docker-compose.yml:12", "internal/db/pool.go:41"]
    assert "network:postgres-5432" in postgres["related_ids"]


def test_config_default_never_leaves_the_reader():
    doc = synthesis_doc()
    add_dependency(
        doc,
        "config",
        "config:database-url",
        "DATABASE_URL",
        ["x.py:1"],
        details={"mechanism": "env", "key": "DATABASE_URL", "default": "SENTINEL-hunter2"},
    )
    result = read_synthesis(doc)
    assert "SENTINEL" not in json.dumps(result)
    assert result["dependencies"]["config:database-url"]["descriptor"] == [
        {"name": "mechanism", "value": "env"},
        {"name": "key", "value": "DATABASE_URL"},
    ]


def test_descriptor_omits_null_fields_and_splits_config_keys():
    doc = synthesis_doc()
    add_dependency(
        doc,
        "service",
        "service:cache",
        "cache",
        ["a:1"],
        details={"kind": "cache", "protocol": None, "config_keys": ["A", "B"], "client_library": "x"},
    )
    names = [(p["name"], p["value"]) for p in read_synthesis(doc)["dependencies"]["service:cache"]["descriptor"]]
    assert names == [("kind", "cache"), ("config_key", "A"), ("config_key", "B")]


def test_reads_the_published_exposure_example():
    result = read_exposure(exposure_doc())
    assert len(result["journeys"]) == 2
    assert len(result["links"]) == 4
    assert result["journey_source"] == "confirmed"
    assert result["journeys"][0] == {"id": "J1", "name": "Create an order", "business_criticality": "critical"}
    assert result["links"][2] == {
        "journey_id": "J1",
        "dependency_id": "service:postgres-primary",
        "status": "reachable",
    }


def test_synthesis_exposure_passed_as_exposure_is_named():
    with pytest.raises(ChaosError, match=r"synthesis\.exposure\.json") as caught:
        read_exposure(synthesis_doc())
    assert str(caught.value) == (
        "exposure: this is a synthesis document; pass the exposure contract exposure.json, not synthesis.exposure.json"
    )


def test_profile_defaults_and_unknown_key():
    assert read_profile({}) == {
        "supplied": True,
        "name": None,
        "cloud": None,
        "addressing": [],
        "do_not_touch": [],
    }
    full = read_profile(copy.deepcopy(PROFILE))
    assert full == {"supplied": True, **PROFILE}
    with pytest.raises(ChaosError, match="password"):
        read_profile({"password": "x"})


def test_profile_do_not_touch_reason_may_be_absent():
    result = read_profile({"do_not_touch": [{"resource": "db"}]})
    assert result["do_not_touch"] == [{"resource": "db", "reason": None}]


def _same(res, syn, exp, digest=None):
    require_same_analysis(
        res,
        syn,
        exp,
        synthesis_sha256=res["synthesis_sha256"] if digest is None else digest,
        resilience_file=Path("/work/resilience.json"),
        synthesis_file=Path("/work/synthesis.json"),
    )


def test_same_analysis_accepts_the_examples_and_rejects_mismatches():
    res, syn, exp = read_resilience(resilience_doc()), read_synthesis(synthesis_doc()), read_exposure(exposure_doc())
    _same(res, syn, exp)
    _same(res, syn, None)

    other = dict(syn, target="/other/repo")
    with pytest.raises(ChaosError, match=r"/abs/path/to/repo.*/other/repo|/other/repo.*/abs/path/to/repo"):
        _same(res, other, None)
    with pytest.raises(ChaosError, match="/other/repo"):
        _same(res, syn, dict(exp, target="/other/repo"))

    ref_main = {"name": "main", "commit": "abc"}
    with pytest.raises(ChaosError, match="abc"):
        _same(res, dict(syn, ref=ref_main), None)
    with pytest.raises(ChaosError, match="abc"):
        _same(dict(res, ref=ref_main), syn, None)
    _same(dict(res, ref=ref_main), dict(syn, ref=dict(ref_main)), None)
    with pytest.raises(ChaosError, match=r"abc.*def|def.*abc"):
        _same(dict(res, ref=ref_main), dict(syn, ref={"name": "main", "commit": "def"}), None)
    with pytest.raises(ChaosError, match="exposure"):
        _same(res, syn, dict(exp, ref=ref_main))


def test_irreversible_table_fixture_loads_and_reports_the_irreversible_method(tmp_path):
    from chaoslib.methods import load_methods, methods_for

    path = tmp_path / "table.json"
    path.write_text(json.dumps(irreversible_table()))
    table = load_methods(path)
    assert methods_for(table, "authentication_failed") == [
        {"class": "revoke_and_reissue_credential", **table["classes"]["revoke_and_reissue_credential"]}
    ]
    assert methods_for(table, "authentication_failed")[0]["reversible"] is False
    assert methods_for(table, "unavailable")[0]["reversible"] is True


def _set_finding_id(finding_id):
    def mutate(doc):
        doc["findings"][0]["id"] = finding_id

    return mutate


def _mode_with_slash(doc):
    doc["findings"][0]["failure_mode"] = "a/b"
    doc["findings"][0]["id"] = f"{doc['findings'][0]['dependency_id']}/a/b"


def _empty_mode(doc):
    doc["findings"][0]["failure_mode"] = ""
    doc["findings"][0]["id"] = f"{doc['findings'][0]['dependency_id']}/"


def _covered_without_handling(doc):
    doc["findings"][0]["handling"] = []


def _bad_handling_evidence(doc):
    doc["findings"][0]["handling"][0]["evidence"] = "pool.go"


def _bad_convention_evidence(doc):
    doc["findings"][1]["remediation"][0]["expected_signal"]["conventions"][0]["evidence"] = "pool.go"


FINDING_RULES = [
    (_set_finding_id("x"), "findings[0].id", "must be '<dependency_id>/<failure_mode>'", "id-mismatch"),
    (_mode_with_slash, "findings[0].failure_mode", "no '/'", "mode-with-slash"),
    (_empty_mode, "findings[0].failure_mode", "non-empty", "empty-mode"),
    (_covered_without_handling, "findings[0].handling", "covered finding must cite handling", "covered-no-handling"),
    (_bad_handling_evidence, "findings[0].handling[0].evidence", "is not file:line", "handling-evidence"),
    (
        _bad_convention_evidence,
        "findings[1].remediation[0].expected_signal.conventions[0].evidence",
        "is not file:line",
        "convention-evidence",
    ),
]


@pytest.mark.parametrize("mutate, path, rule", [pytest.param(m, p, r, id=i) for m, p, r, i in FINDING_RULES])
def test_resilience_reader_enforces_the_producer_guarantees(mutate, path, rule):
    doc = resilience_doc()
    mutate(doc)
    index = 1 if mutate is _bad_convention_evidence else 0
    finding_id = doc["findings"][index]["id"]
    with pytest.raises(ChaosError) as caught:
        read_resilience(doc)
    message = str(caught.value)
    assert message.startswith(f"resilience: $.{path}: ")
    assert rule in message
    assert f"finding {finding_id!r}" in message


LONG_DEP = "service:postgres-primary-with-a-long-name"
LONG_MODE = "authentication_failed"
LONG_ID = f"{LONG_DEP}/{LONG_MODE}"


@pytest.mark.parametrize("rule", ["covered", "handling-evidence", "convention-evidence", "id-mismatch", "mode"])
def test_finding_level_errors_name_a_long_finding_id_in_full(rule):
    assert len(LONG_ID) >= 60
    handling = [("log", "a.py:1")]
    doc = resilience_doc()
    f = finding(LONG_DEP, LONG_MODE, "covered", handling=handling, signals=[("log", "d")])
    f["remediation"][0]["expected_signal"]["conventions"] = [{"description": "c", "evidence": "a.py:2"}]
    if rule == "covered":
        f["handling"] = []
    elif rule == "handling-evidence":
        f["handling"][0]["evidence"] = "nofile"
    elif rule == "convention-evidence":
        f["remediation"][0]["expected_signal"]["conventions"][0]["evidence"] = "nofile"
    elif rule == "id-mismatch":
        f["id"] = LONG_ID + "-different"
    else:
        f["failure_mode"] = "a/b"
        f["id"] = f"{LONG_DEP}/a/b"
    doc["findings"] = [f]
    with pytest.raises(ChaosError) as caught:
        read_resilience(doc)
    assert f"finding {f['id']!r}" in str(caught.value)


def test_whitespace_only_proposed_reason_is_rejected():
    doc = resilience_doc()
    doc["findings"] = [finding("service:s", "unavailable", "gap", proposed=True)]
    doc["findings"][0]["proposed_reason"] = "  \t "
    with pytest.raises(ChaosError, match=r"\$\.findings\[0\]\.proposed_reason"):
        read_resilience(doc)


def test_duplicate_synthesis_dependency_ids_are_rejected():
    doc = synthesis_doc()
    add_dependency(doc, "service", "service:postgres-primary", "again", ["a:1"])
    with pytest.raises(ChaosError, match=r"duplicate dependency id 'service:postgres-primary'"):
        read_synthesis(doc)
    doc = synthesis_doc()
    add_dependency(doc, "network", "service:postgres-primary", "other-category", ["a:1"])
    with pytest.raises(ChaosError, match="duplicate dependency id"):
        read_synthesis(doc)


def test_a_covered_finding_with_handling_is_accepted():
    doc = resilience_doc()
    doc["findings"] = [finding("service:s", "unavailable", "covered", handling=[("health_check", "a.yml:3")])]
    assert read_resilience(doc)["findings"][0]["status"] == "covered"


def test_duplicate_finding_ids_are_rejected():
    doc = resilience_doc()
    doc["findings"].append(copy.deepcopy(doc["findings"][0]))
    with pytest.raises(ChaosError, match="duplicate"):
        read_resilience(doc)


def test_proposed_finding_requires_a_reason():
    doc = resilience_doc()
    doc["findings"] = [finding("service:s", "unavailable", "gap", proposed=True)]
    assert read_resilience(doc)["findings"][0]["proposed_reason"] == "unavailable applies to service:s"
    del doc["findings"][0]["proposed_reason"]
    with pytest.raises(ChaosError, match="proposed_reason"):
        read_resilience(doc)


def test_unknown_status_names_the_json_path():
    doc = resilience_doc()
    doc["findings"][2]["status"] = "broken"
    with pytest.raises(ChaosError, match=r"\$\.findings\[2\]\.status"):
        read_resilience(doc)


def test_errors_never_echo_a_deeply_nested_value():
    doc = resilience_doc()
    nested: list = []
    for _ in range(2000):
        nested = [nested]
    doc["findings"][0]["status"] = nested
    with pytest.raises(ChaosError) as caught:
        read_resilience(doc)
    assert len(str(caught.value)) < 400


def _jpath(keys):
    return "$" + "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in keys)


def _delete(*keys):
    def mutate(doc):
        node = doc
        for key in keys[:-1]:
            node = node[key]
        del node[keys[-1]]
        return doc

    mutate.expect = f"{_jpath(keys[:-1])}: missing required key '{keys[-1]}'"
    return mutate


def _set(*keys, value, expect=None):
    def mutate(doc):
        node = doc
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
        return doc

    mutate.expect = expect if expect is not None else _jpath(keys)
    return mutate


def _first_synthesis_dep(doc):
    return doc["inventory"]["categories"]["service"]["dependencies"][0]


def _deep():
    nested: list = []
    for _ in range(2000):
        nested = [nested]
    return nested


def _whole(value):
    return lambda doc: value


def _proposed_with_reason(doc):
    doc["findings"][0]["proposed_reason"] = "a reason"
    doc["findings"][0]["proposed"] = "yes"
    return doc


_proposed_with_reason.expect = "$.findings[0].proposed: expected a boolean"

HOSTILE = [
    # consumed-field checks added after review
    (read_resilience, resilience_doc, _set("findings", 0, "proposed", value=7), "res-proposed-int"),
    (read_resilience, resilience_doc, _proposed_with_reason, "res-proposed-string-with-reason"),
    (
        read_resilience,
        resilience_doc,
        _set("findings", 6, "handling", 0, "description", value=5),
        "res-handling-description-int",
    ),
    (
        read_resilience,
        resilience_doc,
        _set("ref", value={"name": 5, "commit": "abc"}, expect="$.ref.name"),
        "res-ref-name-int",
    ),
    (read_synthesis, synthesis_doc, _set("inventory", "categories", "package", value="x"), "syn-package-bucket-string"),
    (read_exposure, exposure_doc, _set("links", 0, "dependency_id", value=""), "exp-link-empty-dep"),
    (
        read_profile,
        lambda: copy.deepcopy(PROFILE),
        _set("do_not_touch", 0, "extra", value="x", expect="$.do_not_touch[0]: unknown key 'extra'"),
        "prof-dnt-key",
    ),
    # resilience
    (read_resilience, resilience_doc, _delete("findings"), "res-key-missing"),
    (read_resilience, resilience_doc, _delete("coverage"), "res-coverage-missing"),
    (read_resilience, resilience_doc, _whole([]), "res-top-level-list"),
    (read_resilience, resilience_doc, _set("findings", value={}), "res-findings-dict"),
    (read_resilience, resilience_doc, _set("findings", 0, value="x"), "res-finding-string"),
    (read_resilience, resilience_doc, _set("findings", 0, "status", value=7), "res-status-int"),
    (read_resilience, resilience_doc, _set("findings", 0, "status", value="broken"), "res-status-unknown"),
    (read_resilience, resilience_doc, _set("findings", 0, "category", value="package"), "res-category-package"),
    (read_resilience, resilience_doc, _set("findings", 0, "confidence", value="medium"), "res-confidence"),
    (read_resilience, resilience_doc, _set("findings", 0, "handling", value=None), "res-handling-none"),
    (read_resilience, resilience_doc, _set("findings", 0, "handling", 0, "evidence", value=12), "res-evidence-int"),
    (read_resilience, resilience_doc, _set("findings", 0, "handling", 0, "kind", value="magic"), "res-handling-kind"),
    (
        read_resilience,
        resilience_doc,
        _set("findings", 1, "remediation", 0, "expected_signal", "kind", value="trace"),
        "res-signal-kind",
    ),
    (read_resilience, resilience_doc, _set("findings", 1, "remediation", value=None), "res-remediation-none"),
    (
        read_resilience,
        resilience_doc,
        _set("findings", 1, "remediation", 0, "expected_signal", value=[]),
        "res-signal-list",
    ),
    (read_resilience, resilience_doc, _set("coverage", value=[]), "res-coverage-list"),
    (read_resilience, resilience_doc, _set("coverage", "categories", value=[]), "res-categories-list"),
    (
        read_resilience,
        resilience_doc,
        _set("coverage", "categories", "service", "status", value="done"),
        "res-category-state",
    ),
    (read_resilience, resilience_doc, _set("coverage", "categories", "service", value="discovered"), "res-state-str"),
    (read_resilience, resilience_doc, _set("ref", value="main"), "res-ref-string"),
    (read_resilience, resilience_doc, _set("ref", value={"name": "main"}), "res-ref-no-commit"),
    (read_resilience, resilience_doc, _set("target", value="repo"), "res-target-relative"),
    (read_resilience, resilience_doc, _set("target", value=5), "res-target-int"),
    (read_resilience, resilience_doc, _set("findings", 0, "dependency_name", value=_deep()), "res-deep-field"),
    (read_resilience, resilience_doc, _set("findings", 0, "dependency_name", value=5), "res-int-for-string"),
    (read_resilience, resilience_doc, _set("findings", 0, "dependency_name", value=10**5000), "res-huge-int"),
    (read_resilience, resilience_doc, _set("findings", 0, "id", value=""), "res-empty-id"),
    (read_resilience, resilience_doc, _set("assumptions", value={}), "res-assumptions-dict"),
    (read_resilience, resilience_doc, _set("assumptions", 0, "finding_ids", value="a"), "res-finding-ids-str"),
    (read_resilience, resilience_doc, _set("contract_version", value=1), "res-version-int"),
    # synthesis
    (read_synthesis, synthesis_doc, _delete("inventory"), "syn-inventory-missing"),
    (read_synthesis, synthesis_doc, _whole("x"), "syn-top-level-string"),
    (read_synthesis, synthesis_doc, _set("inventory", "categories", value=[]), "syn-categories-list"),
    (read_synthesis, synthesis_doc, _set("inventory", "categories", "bogus", value={}), "syn-category-unknown"),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", value={}),
        "syn-deps-dict",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "details", value=[]),
        "syn-details-list",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "details", "config_keys", value=[1]),
        "syn-config-keys-int",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "details", "kind", value=["x"]),
        "syn-descriptor-list",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "details", "protocol", value=_deep()),
        "syn-descriptor-deep",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "evidence", value="a:1"),
        "syn-evidence-str",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "id", value=""),
        "syn-empty-id",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "name", value=3),
        "syn-name-int",
    ),
    (
        read_synthesis,
        synthesis_doc,
        _set("inventory", "categories", "service", "dependencies", 0, "related_ids", value=[None]),
        "syn-related-none",
    ),
    (read_synthesis, synthesis_doc, _set("ref", value="main"), "syn-ref-string"),
    (read_synthesis, synthesis_doc, _set("target", value="repo"), "syn-target-relative"),
    # exposure
    (read_exposure, exposure_doc, _delete("links"), "exp-links-missing"),
    (read_exposure, exposure_doc, _whole([]), "exp-top-level-list"),
    (read_exposure, exposure_doc, _set("journeys", value=None), "exp-journeys-none"),
    (read_exposure, exposure_doc, _set("journeys", 0, "business_criticality", value="urgent"), "exp-criticality"),
    (read_exposure, exposure_doc, _set("journeys", 0, "id", value=""), "exp-journey-empty-id"),
    (read_exposure, exposure_doc, _set("journeys", 0, "id", value=4), "exp-journey-id-int"),
    (read_exposure, exposure_doc, _set("links", 0, "status", value="maybe"), "exp-link-status"),
    (read_exposure, exposure_doc, _set("links", 0, "journey_id", value="J9"), "exp-link-unknown-journey"),
    (read_exposure, exposure_doc, _set("links", 1, value="x"), "exp-link-string"),
    (read_exposure, exposure_doc, _set("journey_source", value="guess"), "exp-journey-source"),
    (read_exposure, exposure_doc, _set("ref", value="main"), "exp-ref-string"),
    (read_exposure, exposure_doc, _set("target", value="repo"), "exp-target-relative"),
    (read_exposure, exposure_doc, _set("links", 0, "dependency_id", value=_deep()), "exp-deep-field"),
    # profile
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("addressing", value=[{"name": 1}]), "prof-addressing-name"),
    (
        read_profile,
        lambda: copy.deepcopy(PROFILE),
        _set("addressing", 0, "extra", value="x", expect="$.addressing[0]: unknown key 'extra'"),
        "prof-addressing-key",
    ),
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("addressing", value={}), "prof-addressing-dict"),
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("do_not_touch", 0, "reason", value=7), "prof-reason-int"),
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("do_not_touch", 0, value="x"), "prof-dnt-string"),
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("name", value=5), "prof-name-int"),
    (read_profile, lambda: copy.deepcopy(PROFILE), _set("cloud", value=_deep()), "prof-cloud-deep"),
    (
        read_profile,
        lambda: copy.deepcopy(PROFILE),
        _set("password", value="x", expect="$: unknown key 'password'"),
        "prof-unknown-key",
    ),
    (read_profile, dict, _whole([]), "prof-top-level-list"),
    (read_profile, dict, _whole("x"), "prof-top-level-string"),
]
LABELS = {
    read_resilience: "resilience: ",
    read_synthesis: "synthesis: ",
    read_exposure: "exposure: ",
    read_profile: "profile: ",
}


@pytest.mark.parametrize(
    "reader, factory, mutate",
    [pytest.param(r, f, m, id=i) for r, f, m, i in HOSTILE],
)
def test_hostile_documents_raise_only_chaos_error(reader, factory, mutate):
    doc = mutate(factory())
    with pytest.raises(ChaosError) as caught:
        reader(doc)
    message = str(caught.value)
    assert message.startswith(LABELS[reader])
    expect = getattr(mutate, "expect", None)
    if expect is not None:
        assert expect in message


def test_duplicate_journey_ids_and_links_are_rejected():
    doc = exposure_with([("J1", "a", "high"), ("J1", "b", "low")], [("J1", "service:x", "reachable")])
    with pytest.raises(ChaosError, match=r"duplicate journey id 'J1'"):
        read_exposure(doc)
    doc = exposure_with(
        [("J1", "a", "high")],
        [("J1", "service:x", "reachable"), ("J1", "service:x", "unresolved")],
    )
    with pytest.raises(ChaosError, match=r"duplicate link"):
        read_exposure(doc)


def test_readers_do_not_mutate_their_input():
    for reader, factory in [
        (read_resilience, resilience_doc),
        (read_synthesis, synthesis_doc),
        (read_exposure, exposure_doc),
    ]:
        doc = factory()
        before = copy.deepcopy(doc)
        reader(doc)
        assert doc == before


def test_every_constant_value_round_trips_through_the_readers():
    for status in STATUSES:
        doc = resilience_doc()
        doc["findings"] = [finding("service:s", "unavailable", status, handling=[("log", "a.py:1")])]
        assert read_resilience(doc)["findings"][0]["status"] == status
    for kind in HANDLING_KINDS:
        doc = resilience_doc()
        doc["findings"] = [finding("service:s", "unavailable", "partial", handling=[(kind, "a.py:1")])]
        assert read_resilience(doc)["findings"][0]["handling"][0]["kind"] == kind
    for kind in SIGNAL_KINDS:
        doc = resilience_doc()
        doc["findings"] = [finding("service:s", "unavailable", "gap", signals=[(kind, "d")])]
        assert read_resilience(doc)["findings"][0]["signals"][0]["kind"] == kind


@pytest.mark.parametrize(
    "reader, factory, label",
    [
        (read_resilience, resilience_doc, "resilience"),
        (read_synthesis, synthesis_doc, "synthesis"),
        (read_exposure, exposure_doc, "exposure"),
        (read_profile, dict, "profile"),
    ],
)
def test_an_unexpected_internal_error_still_surfaces_as_chaos_error(monkeypatch, reader, factory, label):
    import chaoslib.inputs as inputs

    def boom(self, *args, **kwargs):
        raise RuntimeError("simulated reader bug")

    monkeypatch.setattr(inputs._Reader, "obj", boom)
    with pytest.raises(ChaosError, match=f"^{label}: .*RuntimeError"):
        reader(factory())


def test_target_mismatch_names_both_long_targets_in_full():
    head = "/Users/someone/Projects/skills/.worktrees/feature-chaos-"
    a, b = head + "a", head + "b"
    assert len(a) > 50
    res = dict(read_resilience(resilience_doc()), target=a)
    syn = dict(read_synthesis(synthesis_doc()), target=b)
    with pytest.raises(ChaosError) as caught:
        _same(res, syn, None)
    assert f"resilience {a!r} vs synthesis {b!r}" in str(caught.value)
    exp = dict(read_exposure(exposure_doc()), target=b)
    with pytest.raises(ChaosError) as caught:
        _same(dict(res, target=a), dict(syn, target=a), exp)
    assert f"resilience {a!r} vs exposure {b!r}" in str(caught.value)


def test_ref_mismatch_names_both_64_char_commits_in_full():
    one, two = "a" * 63 + "1", "a" * 63 + "2"
    res = dict(read_resilience(resilience_doc()), ref={"name": "main", "commit": one})
    syn = dict(read_synthesis(synthesis_doc()), ref={"name": "main", "commit": two})
    with pytest.raises(ChaosError) as caught:
        _same(res, syn, None)
    assert f"commit {one!r} vs synthesis commit {two!r}" in str(caught.value)


@pytest.mark.parametrize("target", ["/a/../b", "/a/./b", "/a/b/..", "/./a"])
@pytest.mark.parametrize(
    "reader, doc",
    [(read_resilience, resilience_doc), (read_synthesis, synthesis_doc), (read_exposure, exposure_doc)],
)
def test_readers_reject_a_non_normalized_target(reader, doc, target):
    document = doc()
    document["target"] = target
    with pytest.raises(ChaosError, match=r"\$\.target: must be a normalized path"):
        reader(document)


@pytest.mark.parametrize("value", ["", " ", "\t\n  "])
def test_an_empty_or_blank_dependency_name_is_a_named_input_error(value):
    doc = resilience_doc()
    doc["findings"][0]["dependency_name"] = value
    with pytest.raises(ChaosError) as caught:
        read_resilience(doc)
    message = str(caught.value)
    assert message.startswith("resilience: $.findings[0].dependency_name: must not be ")
    assert "internal error" not in message


def test_descriptor_whitelist_names_exist_in_the_discover_schemas_as_strings():
    from chaoslib.inputs import _DESCRIPTOR_FIELDS

    assert set(_DESCRIPTOR_FIELDS) == set(CATEGORIES)
    for category, fields in _DESCRIPTOR_FIELDS.items():
        details = _schema(f"{category}.schema.json")["properties"]["dependencies"]["items"]["properties"]["details"]
        for field in fields:
            assert field in details["properties"], (category, field)
            spec = details["properties"][field]
            kind = spec.get("type")
            string_list = kind == "array" and spec.get("items", {}).get("type") == "string"
            nullable_string = kind == "string" or (isinstance(kind, list) and "string" in kind)
            string_enum = bool(spec.get("enum")) and all(isinstance(v, str) for v in spec["enum"])
            assert string_list or nullable_string or string_enum, (category, field, spec)


def test_digest_mismatch_names_both_files_and_both_digests():
    res, syn = read_resilience(resilience_doc()), read_synthesis(synthesis_doc())
    with pytest.raises(ChaosError) as caught:
        _same(res, syn, None, digest="f" * 64)
    text = str(caught.value)
    assert "inputs: synthesis differs" in text
    assert "/work/resilience.json" in text and "/work/synthesis.json" in text
    assert res["synthesis_sha256"] in text and "f" * 64 in text
    with pytest.raises(ChaosError, match="target differs"):
        _same(res, dict(syn, target="/other/repo"), None, digest="f" * 64)


@pytest.mark.parametrize("value", [7, "", "a" * 63, "A" * 64, "g" * 64, ["a" * 64]])
def test_resilience_digest_must_be_64_lowercase_hex(value):
    doc = resilience_doc()
    doc["inputs"]["synthesis_sha256"] = value
    with pytest.raises(ChaosError, match=r"^resilience: \$\.inputs\.synthesis_sha256: expected 64 lowercase hex"):
        read_resilience(doc)


def test_resilience_without_inputs_or_digest_is_refused():
    popped_inputs = resilience_doc()
    del popped_inputs["inputs"]
    popped_digest = resilience_doc()
    del popped_digest["inputs"]["synthesis_sha256"]
    listed = dict(resilience_doc(), inputs=[])
    for doc in (popped_inputs, popped_digest, listed):
        with pytest.raises(ChaosError, match=r"^resilience: \$(\.inputs(\.synthesis_sha256)?)?: "):
            read_resilience(doc)
