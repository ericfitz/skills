"""Feasibility gate for discover:exposure: measures graph resolution and reachability against labeled input.

CLI:
    exposure_gate.py record
    exposure_gate.py run --root R --input GATE.json --out RESULT.json [--sem]
    exposure_gate.py fixture --out RESULT.json [--sem]
Exit 0 PASS, 1 FAIL, 2 error.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposurelib.codegraph import (
    CodeGraph,
    GraphBuildError,
    build_graph,
    graphify_version,
    load_graph,
    write_calls_graph,
)
from exposurelib.entrypoints import resolve_entry
from exposurelib.pathquery import PathQueryError, graphify_path

THRESHOLDS = {
    "sites": 0.90,
    "entries": 0.60,
    "wrong_entries": 0,
    "static_recall": 0.90,
    "false_reachable": 0.05,
    "overall_recall": 0.60,
}
NODE_KEYS = ("id", "label", "source_file", "source_location", "file_type", "_callable")
LINK_KEYS = ("source", "target", "relation", "source_file", "source_location", "confidence")
TOP_KEYS = ("directed", "multigraph", "graph", "hyperedges", "nodes", "links")
_SITE = re.compile(r"^(?P<file>.+):(?P<line>\d+)$")


class GateInputError(ValueError):
    """The labeled gate input does not match the repository or the graph."""


def record(out: Path | None = None) -> Path:
    """Build the fixture repository, run graphify on it, and write the trimmed recorded graph."""
    from exposure_fixture import FIXTURE_FILES, RECORDED_GRAPH
    from repobuilder import build_repo

    out = out or RECORDED_GRAPH
    with tempfile.TemporaryDirectory() as tmp:
        repo = build_repo(Path(tmp) / "repo", FIXTURE_FILES)
        graph_json = build_graph(repo, Path(tmp) / "out")
        doc = json.loads(graph_json.read_text(encoding="utf-8"))
    trimmed = {k: doc[k] for k in TOP_KEYS}
    trimmed["nodes"] = sorted(({k: n.get(k) for k in NODE_KEYS} for n in doc["nodes"]), key=lambda n: n["id"])
    trimmed["links"] = sorted(
        ({k: link.get(k) for k in LINK_KEYS} for link in doc["links"]),
        key=lambda link: tuple(str(link[k]) for k in LINK_KEYS),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(trimmed, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out


def _bare(label: str) -> str:
    return label.removesuffix("()").lstrip(".")


def _matches(graph: CodeGraph, node_id: str | None, expect: dict) -> bool:
    node = graph.nodes.get(node_id) if node_id else None
    return node is not None and node.file == expect["file"] and _bare(node.label) == expect["name"]


def _expected_id(graph: CodeGraph, expect: dict) -> str:
    found = [n.id for n in graph.nodes.values() if n.file == expect["file"] and _bare(n.label) == expect["name"]]
    if len(found) != 1:
        raise GateInputError(f"expected node {expect['file']} {expect['name']!r} matches {len(found)} graph nodes")
    return found[0]


def _line_text(root: Path, file: str, line: int) -> str | None:
    try:
        lines = (root / file).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    return lines[line - 1] if 1 <= line <= len(lines) else None


def _check(root: Path, site: str, text: str, offenders: list[str]) -> None:
    match = _SITE.match(site)
    found = _line_text(root, match["file"], int(match["line"])) if match else None
    if found is None or text not in found:
        offenders.append(f"{site} does not contain {text}")


def check_expect_text(root: Path, gate: dict) -> list[str]:
    """One '<file>:<line> does not contain <text>' per offender; empty when the input matches the tree."""
    root = Path(root)
    offenders: list[str] = []
    for journey in gate["journeys"]:
        text = journey.get("expect_text")
        if not text:
            continue
        file = (journey.get("expect_node") or {}).get("file")
        anchored = [e for e in journey["evidence"] if (m := _SITE.match(e)) and m["file"] == file]
        if not anchored:
            offenders.append(f"journey {journey['id']}: no evidence in {file} to check for {text}")
        for item in anchored:
            _check(root, item, text, offenders)
    for dep in gate["dependencies"]:
        for site in dep["sites"]:
            if site.get("expect_text"):
                _check(root, site["site"], site["expect_text"], offenders)
    return offenders


def _ratio(pair):
    k, n = pair
    return None if n == 0 else k / n


def verdict(result: dict) -> dict:
    calls = result["calls"]
    sites, entries = _ratio(result["sites"]), _ratio(result["entries"])
    static, overall = _ratio(calls["static_recall"]), _ratio(calls["overall_recall"])
    false = _ratio(calls["false_reachable"])
    out = {
        "threshold_1": sites is not None and sites >= THRESHOLDS["sites"],
        "threshold_2": entries is not None
        and entries >= THRESHOLDS["entries"]
        and result["wrong_entries"] == THRESHOLDS["wrong_entries"],
        "threshold_3": static is not None and static >= THRESHOLDS["static_recall"],
        "threshold_4": false is None or false <= THRESHOLDS["false_reachable"],
        "threshold_5": overall is not None and overall >= THRESHOLDS["overall_recall"],
    }
    out["pass"] = all(out.values())
    return out


def measure(root: Path, gate: dict, work: Path, build=build_graph, runner=graphify_path) -> dict:
    root, work = Path(root), Path(work)
    graph_json = build(root, work / "graphify-out")
    calls_json = write_calls_graph(graph_json, work / "graph.calls.json")
    graph = load_graph(calls_json)
    try:
        version = graphify_version()
    except GraphBuildError:
        version = "unknown"

    journeys = {j["id"]: j for j in gate["journeys"]}
    entry_ids: dict[str, str | None] = {}
    entries_ok = entries_total = wrong = 0
    for j in gate["journeys"]:
        res = resolve_entry(graph, root, j["entry_point"], j["evidence"])
        entry_ids[j["id"]] = res.node_id
        expect = j["expect_node"]
        if j["expect_resolved"]:
            entries_total += 1
            entries_ok += res.node_id is not None and _matches(graph, res.node_id, expect)
        if res.node_id is not None and not (expect and _matches(graph, res.node_id, expect)):
            wrong += 1

    sites_ok = sites_total = 0
    dep_nodes: dict[str, list[str]] = {}
    for dep in gate["dependencies"]:
        dep_nodes[dep["id"]] = []
        for s in dep["sites"]:
            res = graph.site_node(s["site"])
            expect = s["expect_node"]
            if expect is None:  # labeled not-code: outside the denominator when it comes back not_code
                if res.reason != "not_code":
                    sites_total += 1
                continue
            sites_total += 1
            sites_ok += _matches(graph, res.node_id, expect)
            dep_nodes[dep["id"]].append(res.node_id or _expected_id(graph, expect))

    truth = {(r["journey"], r["dependency"]): r["blind_spot"] for r in gate["reachable"]}
    queries = 0
    spent = 0.0

    def reached(src: str, targets: list[str], graph_file: Path) -> str:
        nonlocal queries, spent
        outcome = "no_path"
        for target in targets:
            started = time.perf_counter()
            result = runner(src, target, graph_file)
            spent += time.perf_counter() - started
            queries += 1
            if result.outcome == "path":
                return "path"
            if result.outcome != "no_path":
                outcome = result.outcome
        return outcome

    pairs = []
    for jid, j in journeys.items():
        if j["expect_node"] is None:
            continue  # no expected node: pairs of this journey are excluded
        src = entry_ids[jid] or _expected_id(graph, j["expect_node"])
        for dep in gate["dependencies"]:
            targets = dep_nodes[dep["id"]]
            calls_outcome = reached(src, targets, calls_json)
            raw_outcome = "path" if calls_outcome == "path" else reached(src, targets, graph_json)
            pairs.append(
                {
                    "journey": jid,
                    "dependency": dep["id"],
                    "truly_reachable": (jid, dep["id"]) in truth,
                    "blind_spot": truth.get((jid, dep["id"])),
                    "calls": calls_outcome,
                    "raw": raw_outcome,
                }
            )

    def block(key: str) -> dict:
        def pick(rows):
            hit = sum(1 for p in rows if p[key] == "path")
            return [hit, len(rows)]

        reachable = [p for p in pairs if p["truly_reachable"]]
        return {
            "static_recall": pick([p for p in reachable if p["blind_spot"] is None]),
            "overall_recall": pick(reachable),
            "false_reachable": pick([p for p in pairs if not p["truly_reachable"]]),
        }

    return {
        "repo": root.name,
        "graphify_version": version,
        "sites": [sites_ok, sites_total],
        "entries": [entries_ok, entries_total],
        "wrong_entries": wrong,
        "calls": block("calls"),
        "raw": block("raw"),
        "seconds_per_query": round(spent / queries, 4) if queries else 0.0,
        "pairs": pairs,
        "sem": {"measured": False},
    }


def _innermost(entities: list[dict], file: str, line: int) -> dict | None:
    inside = [
        e
        for e in entities
        if e.get("filePath") == file
        and e.get("entityType") in ("function", "class")
        and e["startLine"] <= line <= e["endLine"]
    ]
    return min(inside, key=lambda e: e["endLine"] - e["startLine"]) if inside else None


def sem_site_disagreements(root: Path, graph: CodeGraph, sites: list[str], run=subprocess.run) -> dict:
    """Compare graphify's site attribution with sem's innermost function or class containing the line."""
    with tempfile.TemporaryDirectory() as home:  # sem writes telemetry under $HOME/.sem; contain it
        env = {**os.environ, "HOME": home}
        try:
            proc = run(["sem", "graph", "--json", str(root)], capture_output=True, text=True, env=env)
        except FileNotFoundError:
            return {"measured": False, "sites": 0, "disagreements": 0}
    if proc.returncode != 0:
        return {"measured": False, "sites": 0, "disagreements": 0, "error": f"sem exit {proc.returncode}"}
    entities = json.loads(proc.stdout)["entities"]
    total = bad = 0
    for site in sites:
        res = graph.site_node(site)
        if res.node_id is None:
            continue  # not code, malformed or unknown: graphify made no attribution to compare
        match = _SITE.match(site)
        file, line = match["file"], int(match["line"])
        node = graph.nodes[res.node_id]
        entity = _innermost(entities, file, line)
        total += 1
        if node.function_like:
            agree = entity is not None and node.file == file and _bare(node.label) == entity["name"].rsplit(".", 1)[-1]
        else:
            agree = entity is None
        bad += not agree
    return {"measured": True, "sites": total, "disagreements": bad}


def _summary(result: dict, v: dict) -> list[str]:
    c = result["calls"]
    lines = [
        f"repo={result['repo']} graphify={result['graphify_version']} s/query={result['seconds_per_query']}",
        f"threshold_1 sites {result['sites']} (>= 0.90): {'ok' if v['threshold_1'] else 'FAIL'}",
        f"threshold_2 entries {result['entries']} wrong={result['wrong_entries']} (>= 0.60, 0): "
        f"{'ok' if v['threshold_2'] else 'FAIL'}",
        f"threshold_3 static_recall {c['static_recall']} (>= 0.90): {'ok' if v['threshold_3'] else 'FAIL'}",
        f"threshold_4 false_reachable {c['false_reachable']} (<= 0.05): {'ok' if v['threshold_4'] else 'FAIL'}",
        f"threshold_5 overall_recall {c['overall_recall']} (>= 0.60): {'ok' if v['threshold_5'] else 'FAIL'}",
        f"sem {result['sem']}",
        "PASS" if v["pass"] else "FAIL",
    ]
    return lines


def _gate_sem(root: Path, gate: dict, work: Path, result: dict) -> None:
    if shutil.which("sem") is None:
        return
    graph = load_graph(work / "graph.calls.json")
    sites = [s["site"] for dep in gate["dependencies"] for s in dep["sites"]]
    result["sem"] = sem_site_disagreements(root, graph, sites)


def _run_gate(root: Path, gate: dict, out: Path, with_sem: bool) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        result = measure(root, gate, work)
        if with_sem:
            _gate_sem(root, gate, work, result)
    v = verdict(result)
    result["verdict"] = v
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("\n".join(_summary(result, v)))
    return 0 if v["pass"] else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="exposure_gate.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("record")
    run_p = sub.add_parser("run")
    run_p.add_argument("--root", required=True, type=Path)
    run_p.add_argument("--input", required=True, type=Path)
    run_p.add_argument("--out", required=True, type=Path)
    run_p.add_argument("--sem", action="store_true")
    fix_p = sub.add_parser("fixture")
    fix_p.add_argument("--out", required=True, type=Path)
    fix_p.add_argument("--sem", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "record":
            print(record())
            return 0
        if args.cmd == "run":
            gate = json.loads(args.input.read_text(encoding="utf-8"))
            stale = check_expect_text(args.root, gate)
            if stale:
                print(json.dumps({"error": "stale gate input", "offenders": stale}), file=sys.stderr)
                return 2
            return _run_gate(args.root.resolve(), gate, args.out, args.sem)
        from exposure_fixture import FIXTURE_FILES, fixture_gate
        from repobuilder import build_repo

        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(Path(tmp) / "repo", FIXTURE_FILES)
            return _run_gate(repo, fixture_gate(), args.out, args.sem)
    except (GraphBuildError, PathQueryError, GateInputError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
