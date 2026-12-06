# tests/test_exposure_link.py
import copy
import json
import os
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import (
    FIXTURE_FILES,
    bfs_runner,
    fake_build,
    fixture_gate,
    fixture_journeys,
    fixture_synthesis,
    write_scan,
)
from exposurelib.codegraph import CALL_RELATIONS
from schema_check import validate

CONTRACTS = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts"
SCHEMA = json.loads((CONTRACTS / "exposure.schema.json").read_text(encoding="utf-8"))


def cli(args, runner=bfs_runner):
    import exposure

    return exposure.main(args, build=fake_build, runner=runner, version=lambda: "0.9.123")


def listing(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*"))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def run_dir(tmp_path, repo):
    synthesis = tmp_path / "synthesis.json"
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    journeys = tmp_path / "journeys.json"
    journeys.write_text(json.dumps(fixture_journeys()), encoding="utf-8")
    run = write_scan(tmp_path / "run")
    args = ["resolve", "--root", str(repo), "--synthesis", str(synthesis), "--run-dir", str(run),
            "--journeys", str(journeys)]  # fmt: skip
    assert cli(args) == 0
    return run


@pytest.fixture
def res_path(run_dir):
    return run_dir / "exposure.resolution.json"


@pytest.fixture
def exposure_path(run_dir):
    return run_dir / "exposure.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def edit_resolution(res_path, mutate):
    doc = load(res_path)
    mutate(doc)
    res_path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def linked(res_path, exposure_path):
    assert cli(["link", str(res_path)]) == 0
    return load(exposure_path)


def find(c, jid, dep):
    return next(link for link in c["links"] if link["journey_id"] == jid and link["dependency_id"] == dep)


def status(c, jid, dep):
    return find(c, jid, dep)["status"]


def hint(c, jid, dep):
    hints = [e["structural_hint"] for e in find(c, jid, dep)["evidence"] if e["structural_hint"]]
    return hints[0] if hints else None


def fails(capsys, args, runner=bfs_runner):
    capsys.readouterr()
    assert cli(args, runner=runner) == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    return json.loads(err)["error"]  # exactly one JSON object


def test_fixture_contract_validates_and_counts(linked):
    c = linked
    assert validate(c, SCHEMA, base_dir=CONTRACTS) == []
    assert c["statistics"]["links"] == {"total": 36, "reachable": 9, "not_reached": 16, "unresolved": 11}
    assert c["statistics"]["sites"] == {"total": 7, "resolved": 5, "unresolved": 0, "skipped_non_code": 2}
    assert c["statistics"]["journeys"] == {"total": 6, "resolved": 5, "unresolved": 1}
    assert c["contract_version"] == "1.0.0" and c["journey_source"] == "candidate"
    assert all(link["review"] == "none" and link["review_note"] is None for link in c["links"])
    keys = [(link["journey_id"], link["dependency_id"]) for link in c["links"]]
    assert keys == sorted(keys)


def test_statuses(linked):
    c = linked
    assert status(c, "J1", "service:redis") == "reachable" and status(c, "J2", "service:redis") == "not_reached"
    assert status(c, "J3", "service:postgres") == "not_reached"  # same file as J1's handler
    assert status(c, "J1", "service:stripe-api") == "not_reached"  # dynamic import


def text_runner(source_id, target_id, graph, run=None):
    from exposurelib.pathquery import PathResult

    found = bfs_runner(source_id, target_id, graph)
    if found.outcome == "path" and found.hops:
        return PathResult("path", found.hops, f"{source_id} --calls--> {target_id}", "EXTRACTED")
    return found


def test_reachable_evidence_carries_the_path_text(res_path, exposure_path):
    assert cli(["link", str(res_path)], runner=text_runner) == 0
    paths = [e["path"] for e in find(load(exposure_path), "J1", "service:redis")["evidence"] if e["outcome"] == "path"]
    assert paths and paths[0]["hops"] >= 1 and "-->" in paths[0]["text"] and paths[0]["confidence"] == "EXTRACTED"


def test_a_path_without_hop_text_still_validates(linked):
    # the plain runner gives text None; the contract needs a string
    for link in linked["links"]:
        for e in link["evidence"]:
            if e["outcome"] == "path":
                assert isinstance(e["path"]["text"], str) and e["path"]["text"]


def test_structural_hint_only_where_the_raw_graph_connects(linked):
    c = linked
    assert hint(c, "J3", "service:postgres") and hint(c, "J1", "service:statsd")
    assert hint(c, "J1", "service:stripe-api") is None
    for link in c["links"]:
        for e in link["evidence"]:
            assert e["structural_hint"] is None or e["outcome"] == "no_path"


def test_unresolved_journey_has_only_unresolved_links(linked):
    links = [link for link in linked["links"] if link["journey_id"] == "J6"]
    assert len(links) == 6
    assert all(
        link["status"] == "unresolved" and link["unresolved"]["end"] in ("entry_point", "both") for link in links
    )
    assert all(e["outcome"] == "unresolved" and e["path"] is None for link in links for e in link["evidence"])
    j6 = next(j for j in linked["journeys"] if j["id"] == "J6")
    assert j6["resolved_node"] is None and j6["unresolved_reason"] == "no_match"


def test_dependency_without_code_site_is_unresolved_not_not_reached(linked):
    link = find(linked, "J1", "service:smtp")
    assert link["status"] == "unresolved" and link["unresolved"] == {"end": "dependency", "reason": "no_code_site"}
    both = find(linked, "J6", "service:smtp")["unresolved"]
    assert both["end"] == "both" and "no_code_site" in both["reason"] and "no_match" in both["reason"]
    # a compose-only dependency: its skipped site is kept as evidence, never counted as not_reached
    for dep in {link["dependency_id"] for link in linked["links"]}:
        for link in (x for x in linked["links"] if x["dependency_id"] == dep):
            if link["status"] == "not_reached":
                assert any(e["outcome"] == "no_path" for e in link["evidence"])


def test_covered_by_is_always_empty(linked):
    assert all(link["covered_by"] == [] for link in linked["links"])


def test_exit_3_from_the_runner_makes_the_link_unresolved(res_path, exposure_path):
    from exposurelib.pathquery import PathResult

    node = next(s["node_id"] for d in load(res_path)["dependencies"] if d["id"] == "service:statsd"
                for s in d["sites"] if s["node_id"])  # fmt: skip

    def runner(source_id, target_id, graph, run=None):
        if target_id == node:
            return PathResult("ambiguous", None, None, None)
        return bfs_runner(source_id, target_id, graph)

    assert cli(["link", str(res_path)], runner=runner) == 0
    link = find(load(exposure_path), "J1", "service:statsd")
    assert link["status"] == "unresolved" and link["unresolved"]["reason"] == "graph_lookup_failed"
    assert [e["outcome"] for e in link["evidence"]] == ["unresolved"] and link["evidence"][0]["node_id"] == node


def test_runner_failure_exits_2_and_writes_nothing(res_path, exposure_path, capsys):
    from exposurelib.pathquery import PathQueryError

    def runner(*_a, **_k):
        raise PathQueryError("graphify is not installed; install it with: uv tool install graphifyy")

    assert "install it with" in fails(capsys, ["link", str(res_path)], runner=runner)
    assert not exposure_path.exists()


def test_queries_are_cached_per_source_target_graph(res_path):
    seen = []

    def runner(source_id, target_id, graph, run=None):
        seen.append((source_id, target_id, str(graph)))
        return bfs_runner(source_id, target_id, graph)

    assert cli(["link", str(res_path)], runner=runner) == 0
    assert len(seen) == len(set(seen)) and seen


def test_unknown_node_id_in_resolution_exits_2_naming_it(res_path, capsys):
    def mutate(doc):
        doc["journeys"][0]["node_id"] = "no_such_node"
        doc["dependencies"][0]["sites"][0]["node_id"] = "other_missing"
        doc["dependencies"][0]["sites"][0]["resolved_by"] = "guess"

    edit_resolution(res_path, mutate)
    err = fails(capsys, ["link", str(res_path)])
    assert "no_such_node" in err and "other_missing" in err and "guess" in err


def test_llm_resolved_entry_is_accepted_and_recorded(res_path, exposure_path):
    def mutate(doc):
        j1 = doc["journeys"][0]
        j6 = doc["journeys"][5]
        j6["node_id"], j6["resolved_by"], j6["reason"] = j1["node_id"], "llm", None

    edit_resolution(res_path, mutate)
    assert cli(["link", str(res_path)]) == 0
    c = load(exposure_path)
    assert next(j for j in c["journeys"] if j["id"] == "J6")["resolved_node"]["resolved_by"] == "llm"
    assert status(c, "J6", "service:redis") == status(c, "J1", "service:redis")
    assert validate(c, SCHEMA, base_dir=CONTRACTS) == []


def test_missing_graph_json_is_a_named_error(res_path, run_dir, capsys):
    (run_dir / "graphify-out" / "graph.json").unlink()
    err = fails(capsys, ["link", str(res_path)])
    assert "graph.json" in err and "resolve" in err


def test_missing_calls_graph_is_a_named_error(res_path, run_dir, capsys):
    (run_dir / "graph.calls.json").unlink()
    assert "graph.calls.json" in fails(capsys, ["link", str(res_path)])


def test_malformed_graph_json_exits_2(res_path, run_dir, capsys):
    (run_dir / "graphify-out" / "graph.json").write_text("{not json", encoding="utf-8")
    assert "graph.json" in fails(capsys, ["link", str(res_path)])


HOSTILE = {
    "not_an_object": lambda d: [],
    "missing_journeys": lambda d: d.pop("journeys"),
    "journeys_not_list": lambda d: d.update(journeys={}),
    "dependencies_not_list": lambda d: d.update(dependencies="x"),
    "version": lambda d: d.update(resolution_version=2),
    "journey_source": lambda d: d.update(journey_source="guessed"),
    "target": lambda d: d.update(target=3),
    "ref": lambda d: d.update(ref={"name": "main"}),
    "engine": lambda d: d.update(engine={"tool": "other", "version": "1", "relations": []}),
    "graph_path": lambda d: d.update(graph=None),
    "journey_not_object": lambda d: d["journeys"].__setitem__(0, "J1"),
    "journey_node_int": lambda d: d["journeys"][0].update(node_id=7),
    "journey_node_list": lambda d: d["journeys"][0].update(node_id=["a"]),
    "journey_edge": lambda d: d["journeys"][0].update(resolved_by="edge"),
    "journey_duplicate": lambda d: d["journeys"].append(copy.deepcopy(d["journeys"][0])),
    "journey_criticality": lambda d: d["journeys"][0].update(business_criticality="urgent"),
    "journey_null_node_no_reason": lambda d: d["journeys"][5].update(reason=None),
    "journey_null_node_with_resolver": lambda d: d["journeys"][5].update(resolved_by="llm"),
    "journey_name": lambda d: d["journeys"][0].update(name=None),
    "journey_id_unhashable": lambda d: d["journeys"][0].update(id=["J1"]),
    "dependency_duplicate": lambda d: d["dependencies"].append(copy.deepcopy(d["dependencies"][0])),
    "dependency_sites_not_list": lambda d: d["dependencies"][0].update(sites=None),
    "site_not_object": lambda d: d["dependencies"][0]["sites"].append("app/x.py:1"),
    "site_duplicate": lambda d: d["dependencies"][1]["sites"].append(copy.deepcopy(d["dependencies"][1]["sites"][0])),
    "site_null_node_unknown_reason": lambda d: d["dependencies"][1]["sites"][0].update(node_id=None, reason="whatever"),
    "site_null_node_with_resolver": lambda d: d["dependencies"][1]["sites"][0].update(
        node_id=None, reason="not_code", resolved_by="edge"
    ),
    "site_resolver": lambda d: d["dependencies"][1]["sites"][0].update(resolved_by="magic"),
    "site_node_empty": lambda d: d["dependencies"][1]["sites"][0].update(node_id=""),
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_resolution_exits_2_with_one_json_error(name, res_path, exposure_path, capsys):
    doc = load(res_path)
    if name == "not_an_object":
        res_path.write_text("[]", encoding="utf-8")
    else:
        HOSTILE[name](doc)
        res_path.write_text(json.dumps(doc), encoding="utf-8")
    assert fails(capsys, ["link", str(res_path)])
    assert not exposure_path.exists()


@pytest.mark.parametrize("relations", [["anything"], ["calls", "indirect_call", "inherits"], []])
def test_link_refuses_a_resolution_with_other_engine_relations(relations, res_path, exposure_path, capsys):
    edit_resolution(res_path, lambda d: d["engine"].update(relations=relations))
    error = fails(capsys, ["link", str(res_path)])
    assert "rerun resolve" in error
    assert not exposure_path.exists()


def test_link_accepts_a_resolution_with_the_current_engine_relations(res_path, exposure_path):
    assert load(res_path)["engine"]["relations"] == list(CALL_RELATIONS)
    assert cli(["link", str(res_path)]) == 0
    assert load(exposure_path)["engine"]["relations"] == list(CALL_RELATIONS)


@pytest.mark.parametrize("text", ["", "{", "null", "\udcff", "[" * 200000])
def test_unreadable_resolution_exits_2(text, res_path, capsys):
    res_path.write_text(text, encoding="utf-8", errors="surrogatepass")
    assert fails(capsys, ["link", str(res_path)])


def test_missing_resolution_file_exits_2(tmp_path, capsys):
    assert str(tmp_path / "nope.json") in fails(capsys, ["link", str(tmp_path / "nope.json")])


def test_all_offenders_are_named_in_one_error(res_path, capsys):
    def mutate(doc):
        doc["journeys"][0]["node_id"] = "ghost_one"
        doc["journeys"][1]["node_id"] = "ghost_two"

    edit_resolution(res_path, mutate)
    err = fails(capsys, ["link", str(res_path)])
    assert "ghost_one" in err and "ghost_two" in err


def test_out_may_not_overwrite_the_resolution_file(res_path, capsys):
    before = res_path.read_bytes()
    assert "resolution" in fails(capsys, ["link", str(res_path), "--out", str(res_path)])
    assert res_path.read_bytes() == before


def test_out_in_a_missing_directory_exits_2(res_path, tmp_path, capsys):
    assert fails(capsys, ["link", str(res_path), "--out", str(tmp_path / "nodir" / "e.json")])


def test_default_out_is_beside_the_resolution_file_and_printed(res_path, exposure_path, capsys):
    capsys.readouterr()
    assert cli(["link", str(res_path)]) == 0
    assert capsys.readouterr().out.strip() == str(exposure_path)


def test_explicit_out(res_path, tmp_path):
    out = tmp_path / "elsewhere.json"
    assert cli(["link", str(res_path), "--out", str(out)]) == 0
    assert validate(load(out), SCHEMA, base_dir=CONTRACTS) == []


def test_link_is_deterministic_and_resets_reviews(res_path, exposure_path):
    assert cli(["link", str(res_path)]) == 0
    first = exposure_path.read_bytes()
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J2", "service:redis", "corroborated", "read app/cache.py:4")])
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    assert exposure_path.read_bytes() != first
    assert cli(["link", str(res_path)]) == 0
    assert exposure_path.read_bytes() == first


def test_link_writes_only_its_output_and_no_leftovers(res_path, run_dir, repo, exposure_path):
    before_repo, before_run = listing(repo), listing(run_dir)
    assert cli(["link", str(res_path)]) == 0
    assert listing(repo) == before_repo
    assert sorted(set(listing(run_dir)) - set(before_run)) == ["exposure.json"]


def test_a_failed_link_leaves_an_earlier_output_intact(res_path, exposure_path, capsys):
    assert cli(["link", str(res_path)]) == 0
    before = exposure_path.read_bytes()
    edit_resolution(res_path, lambda d: d["journeys"][0].update(node_id="ghost"))
    fails(capsys, ["link", str(res_path)])
    assert exposure_path.read_bytes() == before


def write_review(path, rows):
    reviews = [{"journey_id": j, "dependency_id": d, "review": r, "note": n} for j, d, r, n in rows]
    Path(path).write_text(json.dumps({"reviews": reviews}), encoding="utf-8")


def unreviewed_ids(c, jid):
    for a in c["assumptions"]:
        if a["claim"].startswith(f"Journey {jid} "):
            return a["claim"]
    return None


def test_assumptions_list_unreviewed_not_reached_per_journey(linked):
    claims = [a["claim"] for a in linked["assumptions"]]
    from exposurelib.contract import BOUNDARY_CLAIM

    assert claims[0] == BOUNDARY_CLAIM
    assert any("unconfirmed candidates" in x for x in claims)  # journey_source is candidate
    j2 = unreviewed_ids(linked, "J2")
    not_reached = sorted(link["dependency_id"] for link in linked["links"]
                         if link["journey_id"] == "J2" and link["status"] == "not_reached")  # fmt: skip
    assert j2 and all(dep in j2 for dep in not_reached)
    assert unreviewed_ids(linked, "J6") is None  # no not_reached link
    why = " ".join(a["why_unconfirmed"] for a in linked["assumptions"]).lower()
    for word in ("dynamic dispatch", "dependency injection", "framework routing", "module-level"):
        assert word in why
    assert sum(1 for a in linked["assumptions"] if a["claim"].startswith("Journey J2 ")) == 1


def test_confirmed_source_has_no_candidate_assumption(res_path, exposure_path):
    edit_resolution(res_path, lambda d: d.update(journey_source="confirmed"))
    assert cli(["link", str(res_path)]) == 0
    assert not any("unconfirmed candidates" in a["claim"] for a in load(exposure_path)["assumptions"])


def test_corroborated_review_removes_the_dependency_from_assumptions(linked, res_path, exposure_path):
    dep = next(link["dependency_id"] for link in linked["links"]
               if link["journey_id"] == "J2" and link["status"] == "not_reached")  # fmt: skip
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J2", dep, "corroborated", "read app/x.py:3, no route")])
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    c = load(exposure_path)
    link = find(c, "J2", dep)
    assert link["status"] == "not_reached" and link["review"] == "corroborated"
    assert link["review_note"] == "read app/x.py:3, no route"
    assert dep not in (unreviewed_ids(c, "J2") or "")
    assert validate(c, SCHEMA, base_dir=CONTRACTS) == []
    assert [x["status"] for x in c["links"]] == [x["status"] for x in linked["links"]]


def test_uncorroborated_review_keeps_it_and_stores_the_note(linked, res_path, exposure_path):
    dep = next(link["dependency_id"] for link in linked["links"]
               if link["journey_id"] == "J2" and link["status"] == "not_reached")  # fmt: skip
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J2", dep, "uncorroborated", "app/x.py:9 calls it via a registry")])
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    c = load(exposure_path)
    link = find(c, "J2", dep)
    assert link["review"] == "uncorroborated" and "registry" in link["review_note"]
    assert dep in unreviewed_ids(c, "J2") and link["status"] == "not_reached"


def test_review_of_a_reachable_or_unknown_link_is_rejected(linked, res_path, exposure_path, capsys):
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J1", "service:redis", "corroborated", "n"), ("J9", "service:x", "corroborated", "n"),
                               ("J6", "service:redis", "corroborated", "n")])  # fmt: skip
    before = exposure_path.read_bytes()
    err = fails(capsys, ["review", str(exposure_path), str(review_file)])
    assert "J1" in err and "J9" in err and "J6" in err  # reachable, unknown, unresolved: all named
    assert exposure_path.read_bytes() == before


@pytest.mark.parametrize(
    "rows",
    [
        [("J2", "service:redis", "maybe", "n")],
        [("J2", "service:redis", "none", "n")],
        [("J2", "service:redis", "corroborated", "n"), ("J2", "service:redis", "uncorroborated", "m")],
    ],
)
def test_review_rejects_bad_values_and_duplicates(rows, linked, res_path, exposure_path, capsys):
    assert status(linked, "J2", "service:redis") == "not_reached"
    review_file = res_path.parent / "review.json"
    write_review(review_file, rows)
    assert fails(capsys, ["review", str(exposure_path), str(review_file)])


REVIEW_HOSTILE = [
    "[]",
    "{}",
    '{"reviews": {}}',
    '{"reviews": ["x"]}',
    '{"reviews": [{"journey_id": ["J2"], "dependency_id": "service:redis", "review": "corroborated", "note": "n"}]}',
    '{"reviews": [{"journey_id": "J2", "dependency_id": "service:redis", "review": "corroborated"}]}',
    '{"reviews": [{"journey_id": "J2", "dependency_id": "service:redis", "review": "corroborated", "note": ""}]}',
    '{"reviews": [{"journey_id": "J2", "dependency_id": "service:redis", "review": "corroborated", "note": 3}]}',
    '{"reviews": [{"journey_id": "J2", "dependency_id": "service:redis", "review": "corroborated", "note": "n", "x": 1}]}',
    '{"reviews": [], "extra": 1}',
    "{",
]


@pytest.mark.parametrize("text", REVIEW_HOSTILE)
def test_hostile_review_file_exits_2(text, linked, res_path, exposure_path, capsys):
    review_file = res_path.parent / "review.json"
    review_file.write_text(text, encoding="utf-8")
    before = exposure_path.read_bytes()
    assert fails(capsys, ["review", str(exposure_path), str(review_file)])
    assert exposure_path.read_bytes() == before


def test_review_missing_files_exit_2(linked, res_path, exposure_path, tmp_path, capsys):
    assert "nope" in fails(capsys, ["review", str(exposure_path), str(tmp_path / "nope.json")])
    review_file = res_path.parent / "review.json"
    write_review(review_file, [])
    assert "nope2" in fails(capsys, ["review", str(tmp_path / "nope2.json"), str(review_file)])


EDITED = {
    "reachable_without_path": lambda c: next(x for x in c["links"] if x["status"] == "reachable").update(evidence=[]),
    "not_reached_with_path": lambda c: next(x for x in c["links"] if x["status"] == "not_reached")["evidence"].append(
        {
            "site": "a:1",
            "node_id": "n",
            "outcome": "path",
            "path": {"hops": 1, "text": "t", "confidence": None},
            "structural_hint": None,
        }
    ),
    "unresolved_set_on_reachable": lambda c: next(x for x in c["links"] if x["status"] == "reachable").update(
        unresolved={"end": "dependency", "reason": "r"}
    ),
    "unresolved_missing": lambda c: next(x for x in c["links"] if x["status"] == "unresolved").update(unresolved=None),
    "stats_disagree": lambda c: c["statistics"]["links"].update(reachable=0),
    "journey_stats_disagree": lambda c: c["statistics"]["journeys"].update(resolved=0),
    "covered_by": lambda c: c["links"][0].update(covered_by=["x"]),
    "review_without_note": lambda c: c["links"][0].update(review="corroborated", review_note=None),
    "note_without_review": lambda c: c["links"][0].update(review_note="n"),
    "schema_violation": lambda c: c.update(contract_version=1),
    "unknown_journey": lambda c: c["links"][0].update(journey_id="J99"),
    "duplicate_link": lambda c: c["links"].append(copy.deepcopy(c["links"][0])),
    "hint_on_non_no_path": lambda c: next(x for x in c["links"] if x["status"] == "reachable")["evidence"][0].update(
        structural_hint="h"
    ),
    "not_a_dict": lambda c: c.clear(),
}


@pytest.mark.parametrize("name", sorted(EDITED))
def test_review_rejects_an_edited_contract_that_breaks_the_rules(name, linked, res_path, exposure_path, capsys):
    c = load(exposure_path)
    EDITED[name](c)
    exposure_path.write_text(json.dumps(c), encoding="utf-8")
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J2", "service:redis", "corroborated", "n")])
    before = exposure_path.read_bytes()
    assert str(exposure_path) in fails(capsys, ["review", str(exposure_path), str(review_file)])
    assert exposure_path.read_bytes() == before


def test_review_twice_is_byte_identical(linked, res_path, exposure_path):
    review_file = res_path.parent / "review.json"
    write_review(review_file, [("J2", "service:redis", "corroborated", "n"), ("J1", "service:stripe-api", "uncorroborated", "m")])  # fmt: skip
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    first = exposure_path.read_bytes()
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    assert exposure_path.read_bytes() == first


def test_apply_review_does_not_mutate_its_input(linked):
    from exposurelib.contract import apply_review

    snapshot = copy.deepcopy(linked)
    out = apply_review(linked, {"reviews": [{"journey_id": "J2", "dependency_id": "service:redis",
                                             "review": "corroborated", "note": "n"}]})  # fmt: skip
    assert linked == snapshot and out != linked


def test_producer_enforces_the_cross_field_rules(res_path):
    from exposurelib.codegraph import load_graph
    from exposurelib.contract import ContractError, build_contract, check_contract

    resolution = load(res_path)
    graph = load_graph(Path(resolution["graph"]))
    contract = build_contract(resolution, graph, bfs_runner)
    assert check_contract(contract) == []
    broken = copy.deepcopy(contract)
    next(x for x in broken["links"] if x["status"] == "reachable")["evidence"] = []
    assert any("reachable" in p for p in check_contract(broken))
    assert issubclass(ContractError, ValueError)


def test_resolve_with_a_relative_run_dir_then_link_works(repo, tmp_path, monkeypatch):
    synthesis = tmp_path / "synthesis.json"
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    journeys = tmp_path / "journeys.json"
    journeys.write_text(json.dumps(fixture_journeys()), encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    relrun = os.path.relpath(write_scan(work / "relrun"), work)
    monkeypatch.chdir(work)
    args = ["resolve", "--root", str(repo), "--synthesis", str(synthesis), "--run-dir", relrun,
            "--journeys", str(journeys)]  # fmt: skip
    assert cli(args) == 0
    doc = load(Path(relrun) / "exposure.resolution.json")
    assert Path(doc["graph"]).is_absolute() and Path(doc["calls_graph"]).is_absolute()
    assert cli(["link", f"{relrun}/exposure.resolution.json"]) == 0
    assert (Path(relrun) / "exposure.json").is_file()


def test_resolution_records_the_scan_root(res_path, repo):
    assert load(res_path)["root"] == str(repo.resolve())


def snapshot(*paths):
    return {str(p): Path(p).read_bytes() for p in paths}


def test_out_may_not_overwrite_the_graph_inputs(res_path, run_dir, capsys):
    graph, calls = run_dir / "graphify-out" / "graph.json", run_dir / "graph.calls.json"
    before = snapshot(graph, calls)
    assert "graph" in fails(capsys, ["link", str(res_path), "--out", str(graph)])
    assert "graph" in fails(capsys, ["link", str(res_path), "--out", str(calls)])
    assert snapshot(graph, calls) == before


def test_out_may_not_reach_the_graph_through_a_symlink(res_path, run_dir, tmp_path, capsys):
    graph = run_dir / "graphify-out" / "graph.json"
    alias = tmp_path / "alias.json"
    alias.symlink_to(graph)
    before = snapshot(graph)
    assert "graph" in fails(capsys, ["link", str(res_path), "--out", str(alias)])
    assert snapshot(graph) == before


def test_out_may_not_be_under_the_scan_root(res_path, repo, tmp_path, capsys):
    before = listing(repo)
    assert "scan root" in fails(capsys, ["link", str(res_path), "--out", str(repo / "exposure.json")])
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(repo, target_is_directory=True)
    assert "scan root" in fails(capsys, ["link", str(res_path), "--out", str(link_dir / "e.json")])
    assert listing(repo) == before


def test_a_resolution_without_a_scan_root_is_rejected(res_path, capsys):
    edit_resolution(res_path, lambda d: d.pop("root"))
    assert "root" in fails(capsys, ["link", str(res_path)])


def test_resolution_version_true_is_rejected(res_path, capsys):
    edit_resolution(res_path, lambda d: d.update(resolution_version=True))
    assert "resolution_version" in fails(capsys, ["link", str(res_path)])


def listed_dependencies(c, jid):
    claim = unreviewed_ids(c, jid)
    return [] if claim is None else claim.split(": ", 1)[1].rstrip(".").split(", ")


def test_review_meaning_end_to_end(linked, res_path, exposure_path):
    """A reviewer who finds a route writes `uncorroborated` and the link stays an assumption; one who confirms
    there is no route writes `corroborated` and the link leaves the assumptions."""
    truth = {(r["journey"], r["dependency"]) for r in fixture_gate()["reachable"]}
    not_reached = [(x["journey_id"], x["dependency_id"]) for x in linked["links"] if x["status"] == "not_reached"]
    missed = [pair for pair in not_reached if pair in truth]  # a route exists that the graph did not follow
    clean = [pair for pair in not_reached if pair not in truth]  # no route exists
    assert ("J1", "service:stripe-api") in missed and clean
    for jid, dep in missed + clean:
        assert dep in listed_dependencies(linked, jid)  # unreviewed: every one is an assumption
    rows = [
        (j, d, "uncorroborated" if (j, d) in missed else "corroborated", "app/orders.py:7 read on the entry path")
        for j, d in not_reached
    ]
    review_file = res_path.parent / "review.json"
    write_review(review_file, rows)
    assert cli(["review", str(exposure_path), str(review_file)]) == 0
    c = load(exposure_path)
    for jid, dep in missed:
        assert find(c, jid, dep)["review"] == "uncorroborated"
        assert dep in listed_dependencies(c, jid)
    for jid, dep in clean:
        assert find(c, jid, dep)["review"] == "corroborated"
        assert dep not in listed_dependencies(c, jid)


def test_non_absolute_resolution_root_is_rejected(res_path, capsys):
    edit_resolution(res_path, lambda d: d.update(root="repo"))
    message = fails(capsys, ["link", str(res_path)])
    assert "'root' must be an absolute path" in message and "'repo'" in message


# ---------------------------------------------------------------- #131 minors


def _not_reached(c):
    return next(x for x in c["links"] if x["status"] == "not_reached")


def test_corroborated_review_does_not_settle_a_link_with_an_unchecked_site(linked):
    from exposurelib.contract import apply_review, check_contract

    c = copy.deepcopy(linked)
    link = _not_reached(c)
    dep, jid = link["dependency_id"], link["journey_id"]
    link["evidence"].append(
        {"site": "app/unchecked.py:9", "node_id": None, "outcome": "unresolved", "path": None, "structural_hint": None}
    )
    assert check_contract(c) == []  # one no_path site plus one never-queried site is still not_reached
    review = {"reviews": [{"journey_id": jid, "dependency_id": dep, "review": "corroborated", "note": "read it"}]}
    out = apply_review(c, review)
    assert find(out, jid, dep)["review"] == "corroborated"
    assert dep in (unreviewed_ids(out, jid) or "")  # still an assumption: a site was never queried
    settled = apply_review(linked, review)  # control: with every site queried, the same review settles it
    assert dep not in (unreviewed_ids(settled, jid) or "")


def test_link_ignores_a_calls_graph_that_is_really_the_raw_graph(res_path, run_dir, exposure_path):
    assert cli(["link", str(res_path)]) == 0
    honest = load(exposure_path)
    assert any(hint(honest, x["journey_id"], x["dependency_id"]) for x in honest["links"])  # raw graph connects more
    edit_resolution(res_path, lambda d: d.update(calls_graph=d["graph"]))
    assert cli(["link", str(res_path)]) == 0
    assert load(exposure_path) == honest


def test_review_error_names_the_review_file(linked, res_path, exposure_path, capsys):
    review_file = res_path.parent / "bad.review.json"
    write_review(review_file, [("J1", "service:postgres", "maybe", "n")])
    err = fails(capsys, ["review", str(exposure_path), str(review_file)])
    assert str(review_file) in err and str(exposure_path) in err


def test_link_refuses_out_inside_the_target_of_a_ref_run(res_path, repo, tmp_path, capsys):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()

    def retarget(doc):
        doc["root"] = str(snapshot)
        doc["target"] = str(repo)

    edit_resolution(res_path, retarget)
    before = listing(repo)
    assert "inside the scan root" in fails(capsys, ["link", str(res_path), "--out", str(repo / "exposure.json")])
    assert listing(repo) == before


def test_link_refuses_a_hard_link_to_the_resolution_file_as_out(res_path, tmp_path, capsys):
    alias = tmp_path / "alias.json"
    alias.hardlink_to(res_path)
    before = res_path.read_bytes()
    assert "would be overwritten" in fails(capsys, ["link", str(res_path), "--out", str(alias)])
    assert res_path.read_bytes() == before


def test_link_refuses_a_hard_link_to_the_graph_as_out(res_path, tmp_path, capsys):
    graph = Path(load(res_path)["graph"])
    alias = tmp_path / "graph-alias.json"
    alias.hardlink_to(graph)
    before = graph.read_bytes()
    assert "would be overwritten" in fails(capsys, ["link", str(res_path), "--out", str(alias)])
    assert graph.read_bytes() == before


def test_link_refuses_a_case_variant_scan_root_out(repo, res_path, capsys):
    flipped = Path(str(repo).swapcase())
    if flipped == repo or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    before = listing(repo)
    assert "inside the scan root" in fails(capsys, ["link", str(res_path), "--out", str(flipped / "exposure.json")])
    assert listing(repo) == before
