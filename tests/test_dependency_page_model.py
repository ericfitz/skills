"""deppagelib.model: contracts to the dependency page's data (#196)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "discover" / "scripts"))

from deppagelib.model import build_model
from resiliencelib.modes import load_modes

EXAMPLES = ROOT / "discover" / "references" / "contracts" / "examples"
MODES = load_modes()
API, WEB = "component:api", "component:web"
PG = "service:pg"


def dep(item_id, lifecycle="run", on_path=(), details=None, **declared):
    empty = {"timeout": None, "retry": None, "fallback": None, "health_check": None}
    return {
        "id": item_id,
        "name": item_id.partition(":")[2].partition("@")[0],
        "lifecycle": lifecycle,
        "evidence": ["x:1"],
        "resilience": {**empty, "on_path": list(on_path), **declared},
        "details": details or {},
    }


def edge(a, b, kind="depends_on"):
    return {"from": a, "to": b, "kind": kind, "lifecycle": "run"}


def synthesis(*deps, edges=(), parts=(API,), health=(), **extra):
    categories = {}
    for d in deps:
        block = categories.setdefault(d["id"].partition(":")[0], {"status": "discovered", "dependencies": []})
        block["dependencies"].append(d)
    return {
        "run_id": "20261224T003437Z-288067",
        "target": "/repos/shop",
        "components": [{"id": p, "name": p[10:], "role": None, "evidence": []} for p in parts],
        "inventory": {"categories": categories},
        "graph": {"nodes": [], "edges": list(edges), "cycles": []},
        "health": list(health),
        "assumptions": [],
        **extra,
    }


def finding(mode, status, *handling, item=PG, proposed=False, confidence="high"):
    return {
        "id": f"{item}/{mode}",
        "dependency_id": item,
        "failure_mode": mode,
        "status": status,
        "proposed": proposed,
        "confidence": confidence,
        "handling": [{"kind": k, "evidence": e, "source": "scan"} for k, e in handling],
    }


def model(document, *findings):
    return build_model(document, {"findings": list(findings), "assumptions": []}, MODES)


def items(result):
    return {i["id"]: i for i in result["items"]}


def statuses(*findings, **declared):
    result = model(synthesis(dep(PG, **declared)), *findings)
    return [column["status"] for column in items(result)[PG]["protection"]]


@pytest.mark.parametrize(
    ("findings", "declared", "expected"),
    [
        # Columns: time limits, error handling, logging and metrics, health check, alarms.
        # No findings: the item was never analyzed.
        ([], {}, ["unknown", "unknown", "unknown", "unknown", "unknown"]),
        ([finding("high_latency", "covered", ("timeout", "a:1"))], {}, ["found", "na", "na", "na", "na"]),
        ([finding("high_latency", "gap")], {}, ["none", "na", "na", "na", "na"]),
        ([finding("high_latency", "not_assessable")], {}, ["unknown", "na", "na", "na", "na"]),
        ([finding("error_response", "partial", ("log", "a:1"))], {}, ["none", "none", "partial", "na", "none"]),
        # A proposed finding asks for nothing, but what it cites is still found.
        ([finding("unavailable", "gap", proposed=True)], {}, ["na", "na", "na", "na", "na"]),
        (
            [finding("odd", "covered", ("validation", "a:1"), proposed=True)],
            {},
            ["na", "found", "na", "na", "na"],
        ),
        # Declared in synthesis and cited by no finding.
        (
            [],
            {"timeout": {"value": "5s", "evidence": ["p:4"]}},
            ["partial", "unknown", "unknown", "unknown", "unknown"],
        ),
    ],
)
def test_protection_rules(findings, declared, expected):
    assert statuses(*findings, **declared) == expected


def test_protection_evidence():
    declared = {
        "timeout": {"value": "5s", "evidence": ["p:4"]},
        "health_check": {"description": "pg_isready", "evidence": ["compose:19"]},
    }
    result = model(
        synthesis(dep(PG, **declared)),
        finding("unavailable", "covered", ("health_check", "compose:19"), ("other", "o:1")),
        finding("error_response", "partial", ("log", "a:1"), ("log", "a:1")),
    )
    item = items(result)[PG]
    time_limits, _, logging, health_check, _ = item["protection"]
    assert time_limits["evidence"] == [{"kind": "timeout", "text": "5s", "evidence": ["p:4"]}]
    assert logging["evidence"] == [{"kind": "log", "text": None, "evidence": ["a:1"]}]
    assert health_check["evidence"] == [{"kind": "health_check", "text": None, "evidence": ["compose:19"]}]
    assert item["other_handling"] == [{"kind": "other", "text": None, "evidence": ["o:1"]}]


@pytest.mark.parametrize(
    ("findings", "expected"),
    [
        # Time limits only: low when every finding the status rests on is low.
        ([finding("high_latency", "gap", confidence="low")], True),
        ([finding("high_latency", "gap", confidence="low"), finding("odd", "covered", ("timeout", "a:1"))], False),
        ([finding("high_latency", "partial", ("timeout", "a:1"), confidence="low")], True),
        ([], False),
    ],
)
def test_low_confidence(findings, expected):
    result = model(synthesis(dep(PG)), *findings)
    assert items(result)[PG]["protection"][0]["low_confidence"] is expected


def test_which_items_can_fail_and_their_checks():
    site = [{"kind": "dynamic-import", "evidence": ["p.py:3"]}]
    deps = [
        dep(PG),
        dep("security:key"),
        dep("network:dns"),
        dep("platform:memory", details={"kind": "memory"}),
        dep("platform:python", details={"kind": "runtime-version"}),
        dep("config:env", details={"mechanism": "env"}),
        dep("config:flags", details={"mechanism": "remote"}),
        dep("package:plugin", details={"loading_sites": site}),
        dep("package:plain"),
        dep("service:ci", lifecycle="build"),
    ]
    conditions = [
        {"kind": "presence", "subject_id": s, "expectation": None, "evidence": ["x:1"]}
        for s in ("config:env", "config:flags", "platform:python", API)
    ]
    conditions.append({"kind": "bound", "subject_id": PG, "expectation": {"value": "timeout: 5s"}, "evidence": ["p:4"]})
    result = model(synthesis(*deps, health=[{"service_id": API, "conditions": conditions}]))
    assert {i for i, item in items(result).items() if item["can_fail"]} == {
        PG,
        "security:key",
        "network:dns",
        "platform:memory",
        "config:flags",
        "package:plugin",
    }
    assert [i["protection"] is None for i in result["items"]] == [not i["can_fail"] for i in result["items"]]
    assert [s["status"] for s in items(result)["package:plugin"]["protection"]] == ["unknown"] * 5
    assert [(c["subject"], c["limit"]) for c in result["checks"]] == [
        (API, None),
        ("config:flags", None),
        (PG, "timeout: 5s"),
    ]
    assert result["checks_left_out"] == {"config": 1, "platform": 1}


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (dep("config:a", on_path=["request", "startup"]), ["startup", "runtime"]),
        (dep("service:a", lifecycle="build"), ["build"]),
        (dep("service:a", on_path=["background", "build"]), ["build", "runtime"]),
        (dep("service:a"), []),
        (dep("package:a"), ["build", "startup"]),
        (dep("package:a", lifecycle="build"), ["build"]),
        (
            dep("package:a", details={"loading_sites": [{"kind": "dynamic-import", "evidence": ["a:1"]}]}),
            ["build", "startup", "runtime"],
        ),
    ],
)
def test_stages(item, expected):
    assert model(synthesis(item))["items"][0]["stages"] == expected


def test_parts_and_routes_beyond_libraries():
    deps = [dep(PG), dep("network:front"), dep("network:back"), dep("security:password"), dep("config:lost")]
    edges = [
        edge(API, PG),
        edge(API, "network:front"),
        edge("network:front", "network:back", "relates_to"),
        edge(PG, "security:password"),
        edge(WEB, API, "relates_to"),
    ]
    result = model(synthesis(*deps, edges=edges, parts=(WEB, API)))
    got = items(result)
    assert got["security:password"]["route"] == [API, PG, "security:password"]
    assert got["network:back"]["route"] == [API, "network:front", "network:back"]
    assert got["security:password"]["parts"] == [API]
    assert got["config:lost"]["parts"] == []
    assert got["config:lost"]["route"] is None
    assert got[PG]["needs"] == ["security:password"]
    assert got["network:back"]["related"] == ["network:front"]
    assert result["part_needs"] == {API: ["network:front", PG], WEB: []}


def package_graph(*edges, unlisted=()):
    """Edges are (from, to, kind, profile); a name starting `pkg:` is a package node."""
    names = {n for e in edges for n in e[:2] if n.startswith("pkg:")} | set(unlisted)
    nodes = []
    for n in sorted(names):
        name, _, version = n.removeprefix("pkg:npm/").partition("@")
        pinned = sorted({e[3] for e in edges if n in e[:2]})
        nodes.append({"id": n, "kind": "package", "name": name, "version": version, "profiles": pinned})
    return {
        "profiles": [{"id": p} for p in sorted({e[3] for e in edges if e[3]})],
        "nodes": nodes,
        "edges": [
            {"from": a, "to": b, "kind": kind, "evidence": [f"{a.removeprefix('file:')}:{n}"], "profile": profile}
            for n, (a, b, kind, profile) in enumerate(edges, 1)
        ],
    }


def library(name, **details):
    return dep(f"package:{name}@1.0.0", details={"version": "v1.0.0", **details})


def test_library_routes_never_join_two_lockfiles():
    a, b, c, hidden = ("pkg:npm/a@1.0.0", "pkg:npm/b@1.0.0", "pkg:npm/c@1.0.0", "pkg:npm/hidden@1.0.0")
    files = [f"file:api/{n}.js" for n in range(7)]
    graph = package_graph(
        *((API, f, "contains", "") for f in files),
        (WEB, "file:web/w.js", "contains", ""),
        *((f, a, "imports", "one.lock") for f in files),
        ("file:web/w.js", c, "declares", "two.lock"),
        (a, hidden, "depends_on", "one.lock"),
        (hidden, b, "depends_on", "one.lock"),
        (b, c, "depends_on", "two.lock"),
        unlisted=[hidden],
    )
    # `a` joins by purl, the others by name and version ignoring a leading v.
    deps = [library("a", purl=a), library("b"), library("c"), library("unused")]
    result = model(synthesis(*deps, parts=(API, WEB), package_graph=graph))
    got = items(result)
    ida, idb, idc = (d["id"] for d in deps[:3])
    assert got[idb]["route"] == [API, ida, idb]  # the unlisted package passes through
    assert got[idb]["parts"] == [API]
    assert got[idb]["needs"] == [idc]
    assert got[idc]["parts"] == [WEB]  # not reached from api through b
    assert got[idc]["route"] == [WEB, idc]
    assert got[idb]["imports"] == {"shown": [f"api/{n}.js:{n + 9}" for n in range(5)], "total": 7}
    assert got[idc]["imports"] == {"shown": ["web/w.js:16"], "total": 1}
    assert got[idc]["lockfiles"] == ["two.lock"]
    assert got["package:unused@1.0.0"]["route"] is None
    assert result["part_needs"] == {API: [ida], WEB: [idc]}
    assert result["through"] == {ida: {idb: ["hidden"]}}


def test_a_file_held_by_two_parts_counts_for_each():
    a, shared = "pkg:npm/a@1.0.0", "file:cmd/main.js"
    graph = package_graph(
        (API, shared, "contains", ""), (WEB, shared, "contains", ""), (shared, a, "imports", "one.lock")
    )
    item = library("a")
    result = model(synthesis(item, parts=(API, WEB), package_graph=graph))
    assert items(result)[item["id"]]["parts"] == [API, WEB]
    assert result["part_needs"] == {API: [item["id"]], WEB: [item["id"]]}


@pytest.mark.parametrize(("purl", "parts"), [("pkg:npm/a@1.0.0?x=y", [API]), ("pkg:pypi/a@1.0.0", []), (None, [API])])
def test_a_library_is_matched_by_name_only_within_its_ecosystem(purl, parts):
    graph = package_graph((API, "file:a.js", "contains", ""), ("file:a.js", "pkg:npm/a@1.0.0", "imports", "one.lock"))
    result = model(synthesis(library("a", purl=purl), package_graph=graph))
    assert result["items"][0]["parts"] == parts


def test_a_cycle_through_a_part_is_kept():
    document = synthesis(dep(PG))
    document["graph"]["cycles"] = [[API, PG]]
    assert model(document)["cycles"] == [[API, PG]]


def test_libraries_without_a_package_graph():
    deps = [library("a"), library("b")]
    ida, idb = (d["id"] for d in deps)
    result = model(synthesis(*deps, edges=[edge(API, ida), edge(ida, idb)]))
    got = items(result)
    assert got[idb]["route"] == [API, ida, idb]
    assert got[ida]["needs"] == [idb]
    assert got[idb]["imports"] == {"shown": [], "total": 0}
    assert result["part_needs"] == {API: [ida]}


def test_no_parts():
    result = model(synthesis(dep(PG), library("a"), parts=()))
    assert result["parts"] == []
    assert result["part_needs"] == {}
    assert [(i["parts"], i["route"]) for i in result["items"]] == [([], None)] * 2


def test_scan_states():
    document = synthesis(dep(PG))
    categories = document["inventory"]["categories"]
    categories["config"] = {"status": "failed", "dependencies": []}
    categories["network"] = {"status": "not-applicable", "dependencies": []}
    categories["security"] = {"status": "discovered", "dependencies": []}
    document["inventory"]["provenance"] = {"service": {"confidence": "partial"}, "security": {"confidence": None}}
    assert [(t["id"], t["state"], t["confidence"]) for t in model(document)["types"]] == [
        ("package", "missing", None),
        ("service", "discovered", "partial"),
        ("config", "failed", None),
        ("security", "discovered", None),
        ("network", "not-applicable", None),
        ("platform", "missing", None),
    ]


def test_contract_examples_give_the_same_bytes_in_any_order():
    document = json.loads((EXAMPLES / "synthesis.example.json").read_text())
    resilience = json.loads((EXAMPLES / "resilience.example.json").read_text())
    first = build_model(document, resilience, MODES)
    assert first["findings"]["total"] == len(resilience["findings"])
    assert [a["claim"] for a in first["assumptions"] if a["from_protection"]] == sorted(
        a["claim"] for a in resilience["assumptions"]
    )
    assert first["system"]["name"] == "repo"
    assert len(first["system"]["summary"]) == 2
    assert items(first)["package:puddle-v2-2.2.1"]["route"] == [
        API,
        "package:pgx-v5-5.5.0",
        "package:puddle-v2-2.2.1",
    ]
    for block in document["inventory"]["categories"].values():
        block["dependencies"].reverse()
    for key in ("nodes", "edges"):
        document["graph"][key].reverse()
    resilience["findings"].reverse()
    assert json.dumps(build_model(document, resilience, MODES)) == json.dumps(first)
