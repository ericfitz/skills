"""Feasibility gate for discover:exposure: measures graph resolution and reachability against labeled input.

CLI:
    exposure_gate.py record [--set base|wide]
    exposure_gate.py run --root R --input GATE.json --out RESULT.json [--sem]
    exposure_gate.py fixture --out RESULT.json [--set base|wide] [--sem]
    exposure_gate.py compare --out-dir DIR [--sem]
Exit 0 PASS, 1 FAIL, 2 error. compare exits 0 when a candidate relation set passes every gate, 1 when none does.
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
    CALL_RELATIONS,
    CodeGraph,
    GraphBuildError,
    build_graph,
    graphify_version,
    load_graph,
    write_calls_graph,
)
from exposurelib.entrypoints import LineCache, resolve_entry
from exposurelib.pathquery import PathQueryError, graphify_path

CANDIDATES = {
    "current": ("calls", "indirect_call", "inherits", "method", "references", "uses"),
    "calls_only": ("calls", "indirect_call"),
    "constructor": ("calls", "indirect_call", "inherits", "method:constructor"),
}
GATES = ("base", "wide", "repo")  # the two fixtures and this repository with tests/fixtures/exposure/gate_skills.json
REPO_LABEL = "skills"  # the public name of this repository, recorded for the repo gate
GATE_INPUT = Path(__file__).resolve().parent / "fixtures" / "exposure" / "gate_skills.json"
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


def _need(cond: bool, where: str, what: str) -> None:
    if not cond:
        raise GateInputError(f"{where}: {what}")


def _node_ok(node: object) -> bool:
    return node is None or (isinstance(node, dict) and "file" in node and "name" in node)


def _text_ok(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(value.strip()))


def validate_gate(gate: object) -> None:
    """Reject a malformed labeled gate input, naming the first offender."""
    _need(isinstance(gate, dict), "gate", "top level must be an object")
    for key in ("journeys", "dependencies", "reachable"):
        _need(isinstance(gate.get(key), list), "gate", f"{key} must be a list")
    for j in gate["journeys"]:
        _need(isinstance(j, dict), "journey", "must be an object")
        where = f"journey {j.get('id')}"
        for key in ("id", "entry_point", "evidence", "expect_resolved", "expect_node"):
            _need(key in j, where, f"missing {key}")
        _need(isinstance(j["evidence"], list), where, "evidence must be a list")
        _need(isinstance(j["expect_resolved"], bool), where, "expect_resolved must be true or false")
        _need(_text_ok(j.get("expect_text")), where, "expect_text must be absent, null or a non-empty string")
        _need(_node_ok(j["expect_node"]), where, "expect_node must be null or an object with file and name")
        _need(
            not (j["expect_resolved"] is True and j["expect_node"] is None),
            where,
            "expect_resolved is true but expect_node is null",
        )
    for d in gate["dependencies"]:
        _need(isinstance(d, dict), "dependency", "must be an object")
        where = f"dependency {d.get('id')}"
        _need("id" in d and isinstance(d.get("sites"), list), where, "needs id and a sites list")
        for s in d["sites"]:
            _need(
                isinstance(s, dict) and "site" in s and "expect_node" in s,
                where,
                "each site needs site and expect_node",
            )
            _need(_node_ok(s["expect_node"]), where, "expect_node must be null or an object with file and name")
            _need(_text_ok(s.get("expect_text")), where, "expect_text must be absent, null or a non-empty string")
    for r in gate["reachable"]:
        _need(
            isinstance(r, dict)
            and isinstance(r.get("journey"), str)
            and isinstance(r.get("dependency"), str)
            and "blind_spot" in r,
            "reachable",
            "each item needs string journey and dependency, and blind_spot",
        )


def record(out: Path | None = None, which: str = "base") -> Path:
    """Build a fixture repository ("base" or "wide"), run graphify on it, and write the trimmed recorded graph."""
    from exposure_fixture import FIXTURE_FILES, RECORDED_GRAPH, RECORDED_WIDE_GRAPH, WIDE_FILES
    from repobuilder import build_repo

    files, default = {"base": (FIXTURE_FILES, RECORDED_GRAPH), "wide": (WIDE_FILES, RECORDED_WIDE_GRAPH)}[which]
    out = out or default
    with tempfile.TemporaryDirectory() as tmp:
        repo = build_repo(Path(tmp) / "repo", files)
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


def _contains(line: str, text: str) -> bool:
    """text occurs in line; a word boundary is required on a side only when the needle's edge there is a word character."""
    if not text:
        return False
    head = r"\b" if re.match(r"\w", text[0]) else ""
    tail = r"\b" if re.match(r"\w", text[-1]) else ""
    return re.search(head + re.escape(text) + tail, line) is not None


def _check(root: Path, site: str, text: str, offenders: list[str]) -> None:
    match = _SITE.match(site)
    found = _line_text(root, match["file"], int(match["line"])) if match else None
    if found is None or not _contains(found, text):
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
        "threshold_4": false is not None and false <= THRESHOLDS["false_reachable"],
        "threshold_5": overall is not None and overall >= THRESHOLDS["overall_recall"],
    }
    out["pass"] = all(out.values())
    return out


def _links_kept(calls_json: Path) -> dict[str, dict[str, int]]:
    """{relation: {confidence: count}} over the links in the call-only graph."""
    kept: dict[str, dict[str, int]] = {}
    for link in json.loads(calls_json.read_text(encoding="utf-8"))["links"]:
        by = kept.setdefault(link["relation"], {})
        confidence = link.get("confidence") or "unknown"
        by[confidence] = by.get(confidence, 0) + 1
    return {rel: dict(sorted(by.items())) for rel, by in sorted(kept.items())}


def measure(
    root: Path,
    gate: dict,
    work: Path,
    build=build_graph,
    runner=graphify_path,
    relations=CALL_RELATIONS,
) -> dict:
    root, work = Path(root), Path(work)
    graph_json = build(root, work / "graphify-out")
    calls_json = write_calls_graph(graph_json, work / "graph.calls.json", relations)
    graph = load_graph(graph_json)  # the full graph, as production resolves; queries run on the call-only copy
    try:
        version = graphify_version()
    except GraphBuildError:
        version = "unknown"

    journeys = {j["id"]: j for j in gate["journeys"]}
    entry_ids: dict[str, str | None] = {}
    entries_ok = entries_total = wrong = 0
    cache = LineCache(root)
    for j in gate["journeys"]:
        res = resolve_entry(graph, root, j["entry_point"], j["evidence"], cache)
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

    def reached(src: str, targets: list[str], graph_file: Path) -> tuple[str, str | None]:
        nonlocal queries, spent
        outcome = "no_path"
        for target in targets:
            started = time.perf_counter()
            result = runner(src, target, graph_file)
            spent += time.perf_counter() - started
            queries += 1
            if result.outcome == "path":
                return "path", result.confidence
            if result.outcome != "no_path":
                outcome = result.outcome
        return outcome, None

    pairs = []
    for jid, j in journeys.items():
        if j["expect_node"] is None:
            continue  # no expected node: pairs of this journey are excluded
        src = entry_ids[jid] or _expected_id(graph, j["expect_node"])
        for dep in gate["dependencies"]:
            targets = dep_nodes[dep["id"]]
            calls_outcome, confidence = reached(src, targets, calls_json)
            raw_outcome = "path" if calls_outcome == "path" else reached(src, targets, graph_json)[0]
            pairs.append(
                {
                    "journey": jid,
                    "dependency": dep["id"],
                    "truly_reachable": (jid, dep["id"]) in truth,
                    "blind_spot": truth.get((jid, dep["id"])),
                    "calls": calls_outcome,
                    "raw": raw_outcome,
                    "confidence": confidence,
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
        "repo": "unlabeled",  # the caller names the repository; the checkout directory is never recorded here
        "graphify_version": version,
        "relations": list(relations),
        "links_kept": _links_kept(calls_json),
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


def sem_status(requested: bool, installed: bool, sem: dict) -> str:
    if not requested:
        return "not_requested"
    if not installed:
        return "not_installed"
    return "measured" if sem.get("measured") else "failed"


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
        f"sem {result['sem_status']} {result['sem']}",
        "PASS" if v["pass"] else "FAIL",
    ]
    return lines


def _gate_sem(root: Path, gate: dict, work: Path, result: dict) -> None:
    if shutil.which("sem") is None:
        return
    graph = load_graph(work / "graphify-out" / "graph.json")  # the full graph, as production resolves
    sites = [s["site"] for dep in gate["dependencies"] for s in dep["sites"]]
    result["sem"] = sem_site_disagreements(root, graph, sites)


def _run_gate(root: Path, gate: dict, out: Path, with_sem: bool) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        result = measure(root, gate, work)
        result["repo"] = root.name
        if with_sem:
            _gate_sem(root, gate, work, result)
        result["sem_status"] = sem_status(with_sem, shutil.which("sem") is not None, result["sem"])
    v = verdict(result)
    result["verdict"] = v
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("\n".join(_summary(result, v)))
    return 0 if v["pass"] else 1


def choose(results: dict[str, dict[str, dict]]) -> str | None:
    """The candidate relation set to adopt, from {candidate: {gate: result}}; None when no candidate qualifies.

    Qualifies: a result for every gate in GATES, and the verdict passes on every one. Then the fewest false `reachable` pairs summed over the gates,
    then the most truly reachable pairs reached, then the fewest relation tokens.
    """
    qualified = {
        name: by_gate
        for name, by_gate in results.items()
        if set(by_gate) == set(GATES) and all(r["verdict"]["pass"] for r in by_gate.values())
    }

    def rank(name: str):
        rows = [r["calls"] for r in qualified[name].values()]
        false = sum(c["false_reachable"][0] for c in rows)
        reached = sum(c["overall_recall"][0] for c in rows)
        return false, -reached, len(CANDIDATES.get(name, ())), name

    return min(qualified, key=rank) if qualified else None


def _table_row(result: dict) -> dict:
    c = result["calls"]
    return {
        "sites": result["sites"],
        "entries": result["entries"],
        "wrong_entries": result["wrong_entries"],
        "static_recall": c["static_recall"],
        "false_reachable": c["false_reachable"],
        "overall_recall": c["overall_recall"],
        "pass": result["verdict"]["pass"],
    }


def _gate_inputs(tmp: Path) -> dict[str, tuple[Path, dict]]:
    from exposure_fixture import FIXTURE_FILES, WIDE_FILES, fixture_gate, wide_gate
    from repobuilder import build_repo

    repo_gate = json.loads(GATE_INPUT.read_text(encoding="utf-8"))
    base_repo = build_repo(tmp / "base" / "repo", FIXTURE_FILES)
    wide_repo = build_repo(tmp / "wide" / "repo", WIDE_FILES)
    root = Path(__file__).resolve().parents[1]
    inputs = {"base": (base_repo, fixture_gate()), "wide": (wide_repo, wide_gate()), "repo": (root, repo_gate)}
    for _, gate in inputs.values():
        validate_gate(gate)
    stale = check_expect_text(root, repo_gate)
    if stale:
        raise GateInputError(f"stale gate input: {'; '.join(stale)}")
    return inputs


def compare(out_dir: Path, with_sem: bool = False) -> int:
    """Measure every candidate relation set on every gate, keep the nine results and summary.json."""
    results: dict[str, dict[str, dict]] = {name: {} for name in CANDIDATES}
    with tempfile.TemporaryDirectory() as tmp:
        inputs = _gate_inputs(Path(tmp))
        for gate_name in GATES:
            root, gate = inputs[gate_name]
            for name, relations in CANDIDATES.items():
                work = Path(tmp) / gate_name / name
                result = measure(root, gate, work, relations=relations)
                result["repo"] = REPO_LABEL if gate_name == "repo" else root.name  # never the checkout's name
                if with_sem:
                    _gate_sem(root, gate, work, result)
                result["sem_status"] = sem_status(with_sem, shutil.which("sem") is not None, result["sem"])
                result["verdict"] = verdict(result)
                results[name][gate_name] = result
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, by_gate in results.items():
        for gate_name, result in by_gate.items():
            path = out_dir / f"{gate_name}-{name}.json"
            path.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    chosen = choose(results)
    table = {name: {g: _table_row(r) for g, r in by_gate.items()} for name, by_gate in results.items()}
    summary = {
        "graphify_version": next(iter(results["current"].values()))["graphify_version"],
        "candidates": {name: list(rel) for name, rel in CANDIDATES.items()},
        "table": table,
        "chosen": chosen,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for name, rows in table.items():
        for gate_name, row in rows.items():
            fields = " ".join(f"{k}={row[k]}" for k in row if k != "pass")
            print(f"{name:12} {gate_name:5} {'PASS' if row['pass'] else 'FAIL'} {fields}")
    print(f"chosen: {chosen}")
    return 0 if chosen else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="exposure_gate.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec_p = sub.add_parser("record")
    rec_p.add_argument("--set", dest="which", choices=("base", "wide"), default="base")
    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("--out-dir", required=True, type=Path)
    cmp_p.add_argument("--sem", action="store_true")
    run_p = sub.add_parser("run")
    run_p.add_argument("--root", required=True, type=Path)
    run_p.add_argument("--input", required=True, type=Path)
    run_p.add_argument("--out", required=True, type=Path)
    run_p.add_argument("--sem", action="store_true")
    fix_p = sub.add_parser("fixture")
    fix_p.add_argument("--out", required=True, type=Path)
    fix_p.add_argument("--set", dest="which", choices=("base", "wide"), default="base")
    fix_p.add_argument("--sem", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "record":
            print(record(which=args.which))
            return 0
        if args.cmd == "compare":
            return compare(args.out_dir, args.sem)
        if args.cmd == "run":
            gate = json.loads(args.input.read_text(encoding="utf-8"))
            validate_gate(gate)
            stale = check_expect_text(args.root, gate)
            if stale:
                print(json.dumps({"error": "stale gate input", "offenders": stale}), file=sys.stderr)
                return 2
            return _run_gate(args.root.resolve(), gate, args.out, args.sem)
        from exposure_fixture import FIXTURE_FILES, WIDE_FILES, fixture_gate, wide_gate
        from repobuilder import build_repo

        files, make_gate = {"base": (FIXTURE_FILES, fixture_gate), "wide": (WIDE_FILES, wide_gate)}[args.which]
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(Path(tmp) / "repo", files)
            gate = make_gate()
            validate_gate(gate)
            return _run_gate(repo, gate, args.out, args.sem)
    except (GraphBuildError, PathQueryError, GateInputError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
