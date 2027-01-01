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


def model(document, *findings, **resilience):
    return build_model(document, {"findings": list(findings), "assumptions": [], **resilience}, MODES)


def error_path(name, result, reason=None, stops=None):
    return {
        "id": name,
        "kind": "top",
        "through": [],
        "steps": [f"{name}.go:1"],
        "result": result,
        "reason": reason,
        "cite": f"{name}.go:1",
        "stops": stops,
    }


def error_entry(groups, *paths, item=PG):
    return {
        "dependency_id": item,
        "packages": ["pgx"],
        "groups": [dict(zip(("calls", "paths", "rest", "reason"), g, strict=True)) for g in groups],
        "paths": list(paths),
    }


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
    ],
)
def test_stages(item, expected):
    assert model(synthesis(item))["items"][0]["stages"] == expected


SITES = [{"kind": "dynamic-import", "evidence": ["a:1"]}]


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (dep("package:a", lifecycle="build"), ["build"]),
        (dep("package:a"), ["runtime"]),
        (dep("package:a", on_path=["startup"], details={"loading_sites": SITES}), ["runtime"]),
        (dep("package:a", details={"ecosystem": "github-actions"}), ["build"]),
    ],
)
def test_a_library_has_one_stage(item, expected):
    assert model(synthesis(item))["items"][0]["stages"] == expected


def test_page_types_come_from_the_ecosystem():
    ecosystems = ("npm", "apk", "deb", "rpm", "github-actions", "terraform")
    deps = [dep(f"package:{e}", details={"ecosystem": e}) for e in ecosystems]
    conditions = [
        {"kind": "presence", "subject_id": d["id"], "expectation": None, "evidence": ["x:1"]} for d in deps[:2]
    ]
    document = synthesis(*deps, health=[{"service_id": API, "conditions": conditions}])
    document["inventory"]["provenance"] = {"package": {"confidence": "partial"}}
    result = model(document)
    assert {i["id"].partition(":")[2]: i["type"] for i in result["items"]} == {
        "npm": "package",
        "apk": "ospkg",
        "deb": "ospkg",
        "rpm": "ospkg",
        "github-actions": "buildtool",
        "terraform": "buildtool",
    }
    assert result["checks_left_out"] == {"package": 1, "ospkg": 1}
    assert [(t["id"], t["state"], t["confidence"]) for t in result["types"][:3]] == [
        ("package", "discovered", "partial"),
        ("ospkg", "discovered", "partial"),
        ("buildtool", "discovered", "partial"),
    ]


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
        "profiles": [{"id": p, "relationships": "lockfile"} for p in sorted({e[3] for e in edges if e[3]})],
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


def test_an_unpinned_package_takes_its_links_from_the_graph():
    graph = package_graph(
        (API, "file:a.js", "contains", ""),
        ("file:a.js", "pkg:npm/a@1.0.0", "imports", "one.lock"),
        ("file:a.js", "pkg:npm/b@1.0.0", "imports", "one.lock"),
    )
    pinned, other, curl = library("a"), library("b"), dep("package:apk-curl", details={"ecosystem": "apk"})
    libcurl = dep("package:apk-libcurl", details={"ecosystem": "apk"})
    edges = [
        edge(API, curl["id"], "relates_to"),
        edge(curl["id"], libcurl["id"]),
        # A pinned package takes neither a part nor a link between pinned ones from graph.edges.
        edge(WEB, pinned["id"], "relates_to"),
        edge(pinned["id"], other["id"]),
    ]
    result = model(synthesis(pinned, other, curl, libcurl, parts=(API, WEB), edges=edges, package_graph=graph))
    got = items(result)
    assert got[curl["id"]]["parts"] == [API]
    assert got[libcurl["id"]]["route"] == [API, curl["id"], libcurl["id"]]
    assert got[curl["id"]]["needs"] == [libcurl["id"]]
    assert got[pinned["id"]]["parts"] == [API]
    assert got[pinned["id"]]["needs"] == []
    assert result["part_needs"] == {API: [pinned["id"], curl["id"], other["id"]], WEB: []}


def test_an_unpinned_library_behind_a_pinned_one_is_the_parts_too():
    graph = package_graph((API, "file:a.js", "contains", ""), ("file:a.js", "pkg:npm/a@1.0.0", "imports", "one.lock"))
    pinned, loose = library("a"), dep("package:loose")
    edges = [edge(pinned["id"], loose["id"])]
    got = items(model(synthesis(pinned, loose, edges=edges, package_graph=graph)))
    assert got[loose["id"]]["parts"] == [API]
    assert got[loose["id"]]["route"] == [API, pinned["id"], loose["id"]]


@pytest.mark.parametrize(("ecosystem", "state"), [("apk", "discovered"), ("npm", "failed")])
def test_a_failed_library_scan_does_not_fail_the_listed_os_packages(ecosystem, state):
    document = synthesis(dep("package:x", details={"ecosystem": ecosystem}))
    document["inventory"]["categories"]["package"]["status"] = "failed"
    assert [t["state"] for t in model(document)["types"][:3]] == ["failed", state, "failed"]


@pytest.mark.parametrize(
    ("item", "relationships", "expected"),
    [
        (dep(PG), None, True),
        (library("a", purl="pkg:npm/a@1.0.0"), "unavailable", True),
        (library("a"), "cataloger", False),
        (library("a"), None, True),
        (library("a", purl="pkg:npm/a@1.0.0"), None, False),
        (dep("package:a", details={"ecosystem": "terraform"}), None, False),
    ],
)
def test_needs_unknown(item, relationships, expected):
    """`relationships` is that of the one profile that pins library `a`; None when none does."""
    node = "pkg:npm/a@1.0.0"
    graph = package_graph((API, "file:a.js", "contains", ""), unlisted=[])
    if relationships:
        graph = package_graph((API, "file:a.js", "contains", ""), ("file:a.js", node, "imports", "one.lock"))
        graph["profiles"][0]["relationships"] = relationships
    assert model(synthesis(item, package_graph=graph))["items"][0]["needs_unknown"] is expected


def test_no_parts():
    result = model(synthesis(dep(PG), library("a"), parts=()))
    assert result["parts"] == []
    assert result["part_needs"] == {}
    assert [(i["parts"], i["route"]) for i in result["items"]] == [([], None)] * 2


def test_the_scanned_image_is_passed_through():
    image = {"ref": "demo:1", "digest": "sha256:" + "a" * 64}
    assert model(synthesis(dep(PG), scanned_image=image))["system"]["image"] == image
    assert model(synthesis(dep(PG)))["system"]["image"] is None


def test_scan_states():
    document = synthesis(dep(PG))
    categories = document["inventory"]["categories"]
    categories["config"] = {"status": "failed", "dependencies": []}
    categories["network"] = {"status": "not-applicable", "dependencies": []}
    categories["security"] = {"status": "discovered", "dependencies": []}
    document["inventory"]["provenance"] = {"service": {"confidence": "partial"}, "security": {"confidence": None}}
    assert [(t["id"], t["state"], t["confidence"]) for t in model(document)["types"]] == [
        ("package", "missing", None),
        ("ospkg", "missing", None),
        ("buildtool", "missing", None),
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


UP, DROP = error_path("up", "uncaught", stops="request"), error_path("drop", "ignored")
UNSEEN = error_path("unseen", "not_determined", reason="unseen-handler")
HELD = error_path("held", "caught")


@pytest.mark.parametrize(
    ("entry", "results", "reasons", "shown"),
    [
        (
            error_entry(
                [
                    (1, ["unseen", "drop", "up"], "caught", None),
                    (2, ["unseen", "drop"], "not_determined", "limit"),
                    (3, ["unseen"], "caught", None),
                    (4, ["unseen"], "not_determined", "unclear-caller"),
                    (5, ["held"], "caught", None),
                ],
                UNSEEN,
                HELD,
                DROP,
                UP,
            ),
            {"uncaught": 1, "ignored": 2, "not_determined": 7, "caught": 5},
            {"unclear-caller": 4, "unseen-handler": 3},
            [("uncaught", 1), ("ignored", 3)],
        ),
        (
            error_entry([(0, [], "not_determined", "no-client-call")]),
            {"uncaught": 0, "ignored": 0, "not_determined": 0, "caught": 0},
            {"no-client-call": 0},
            [],
        ),
        (error_entry([], item="service:other"), None, None, None),
    ],
)
def test_what_becomes_of_a_dependencys_errors(entry, results, reasons, shown):
    result = model(synthesis(dep(PG)), errors=[entry])
    found = items(result)[PG]["errors"]
    got = found and (found["results"], found["reasons"], [(p["result"], p["calls"]) for p in found["paths"]])
    assert got == (None if results is None else (results, reasons, shown))


def test_a_record_names_the_services_that_count_its_calls():
    found = items(model(synthesis(dep(PG)), errors=[{**error_entry([]), "counted_at": [API]}]))[PG]["errors"]
    assert (found["calls"], found["counted_at"]) == (0, [API])
    assert items(model(synthesis(dep(PG)), errors=[error_entry([])]))[PG]["errors"]["counted_at"] == []
