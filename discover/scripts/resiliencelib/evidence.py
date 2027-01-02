"""Deterministic worklist for the resilience gap analysis.

Pure function of the synthesis document, the depscan.py index and the mode
table: one item per run dependency and applicable failure mode, with the scan
records that correlate to it (decision B2) and the facts the skill needs to
choose a status. Nothing here reads the target or judges handling. The inputs
belong together because they are files of one run: `load_run_inputs` reads them
through the resolver, which refuses a file of another run.
"""

import re

import runfiles
from depgraphlib.ids import slug
from depscanlib.source import OTHER_LANGUAGES, SOURCE_LANGUAGES
from resiliencelib.modes import CATEGORIES, applicable_modes

SWEEP_FILES_PER_DEPENDENCY = 20
SWEEP_FILES_TOTAL = 200

SOURCE_KEYS = ("resilience_calls", "instrumentation_calls", "fallback_calls")
MIN_NAME_SLUG = 3
LINE_RE = re.compile(r"(.*):([0-9]{1,9})")


class EvidenceError(ValueError):
    """An input cannot be used; the message says why."""


def _split(evidence: str) -> tuple[str, int | None]:
    m = LINE_RE.fullmatch(evidence)
    return (m.group(1), int(m.group(2))) if m else (evidence, None)


def _conditions(health: list[dict], dependency_id: str) -> list[tuple[str, dict]]:
    """(anchor_id, condition) for every health condition whose subject is the dependency."""
    return [
        (entry["service_id"], cond)
        for entry in health
        for cond in entry.get("conditions", [])
        if cond.get("subject_id") == dependency_id
    ]


def call_site_files(dependency: dict, health: list[dict]) -> list[str]:
    """Sorted unique files named by the dependency's evidence and its health conditions."""
    cites = list(dependency.get("evidence", []))
    for used in (dependency.get("details") or {}).get("used_by", []):
        cites += used.get("evidence", [])
    for fact in (dependency.get("resilience") or {}).values():
        if isinstance(fact, dict):
            cites += fact.get("evidence", [])
    for _, cond in _conditions(health, dependency["id"]):
        cites += cond.get("evidence", [])
        cites += (cond.get("expectation") or {}).get("evidence", [])
    return sorted({_split(c)[0] for c in cites})


def _suffix(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name[name.rfind(".") :].lower() if "." in name else ""


def _languages(sites: list[str]) -> dict:
    suffixes = {_suffix(s) for s in sites}
    return {
        "scanned": sorted({SOURCE_LANGUAGES[s] for s in suffixes if s in SOURCE_LANGUAGES}),
        "skipped": sorted({OTHER_LANGUAGES[s] for s in suffixes if s in OTHER_LANGUAGES}),
    }


def _correlate(dep: dict, sites: set[str], scan: dict, seen: set[int]) -> list[dict]:
    """Scan records that correlate to the dependency (decision B2), first-party only."""
    findings = scan["findings"]
    out = []
    for key in SOURCE_KEYS:
        for rec in findings[key]:
            if rec.get("path_class") == "first-party" and rec["file"] in sites:
                seen.add(id(rec))
                out.append({"key": key, "kind": rec["kind"], "file": rec["file"], "line": rec["line"]})
    name = slug(dep["name"])
    if len(name) >= MIN_NAME_SLUG:
        for rec in findings["alarm_defs"]:
            if rec.get("path_class") != "first-party":
                continue
            if any(name in slug(rec[f]) for f in ("name", "resource") if rec.get(f)):
                seen.add(id(rec))
                out.append({"key": "alarm_defs", "kind": "alarm", "file": rec["file"], "line": rec["line"]})
    cites = [_split(c) for c in dep.get("evidence", [])]
    for rec in findings["health_checks"]:
        if rec.get("path_class") != "first-party":
            continue
        if any(f == rec["file"] and n is not None and rec["block_start"] <= n <= rec["block_end"] for f, n in cites):
            seen.add(id(rec))
            out.append({"key": "health_checks", "kind": "health_check", "file": rec["file"], "line": rec["line"]})
    return sorted(out, key=lambda r: (r["file"], r["line"], r["key"], r["kind"]))


def _coverage(synthesis: dict, scan: dict) -> dict:
    cats = synthesis["inventory"]["categories"]
    prov = synthesis["inventory"]["provenance"]
    categories = {}
    for name in sorted((*CATEGORIES, "package")):
        if name in cats:
            confidence = (prov.get(name) or {}).get("confidence")
            categories[name] = {"status": cats[name]["status"], "confidence": confidence}
        else:
            categories[name] = {"status": "not-run", "confidence": None}
    return {
        "skipped": scan["coverage"]["skipped"],
        "alarm_formats": scan["coverage"]["alarm_formats"],
        "categories": categories,
        "excluded": {"package": 0, "build": 0, "not_applicable": 0},
        "sweep": {
            "per_dependency_limit": SWEEP_FILES_PER_DEPENDENCY,
            "total_limit": SWEEP_FILES_TOTAL,
            "swept": [],
        },
    }


def _item(dep, category, mode, anchors, sites, correlated) -> dict:
    kinds = [c for _, c in anchors if c["kind"] in mode["condition_kinds"]]
    conditions = sorted({(a, c["kind"], c["subject_id"]) for a, c in anchors if c["kind"] in mode["condition_kinds"]})
    floor = any(r["kind"] in mode["floor_kinds"] for r in correlated)
    langs = _languages(sites)
    suffixes = {_suffix(s) for s in sites}
    return {
        "id": f"{dep['id']}/{mode['mode']}",
        "dependency_id": dep["id"],
        "dependency_name": dep["name"],
        "category": category,
        "failure_mode": mode["mode"],
        "requirement": {
            "source": "condition" if kinds else "baseline",
            "baseline": mode["baseline"],
            "conditions": [{"anchor_id": a, "kind": k, "subject_id": s} for a, k, s in conditions],
        },
        "sites": sites,
        "languages": langs,
        "unscanned_language": bool(suffixes & set(OTHER_LANGUAGES)) and not suffixes & set(SOURCE_LANGUAGES),
        "scanned": correlated,
        "floor_evidence": floor,
        "needs_sweep": not floor,
    }


def load_run_inputs(run) -> tuple[dict, dict]:
    """The run's synthesis and scan.

    Each file is read through the resolver, so one that carries another run's id (or none) raises
    `runfiles.RunFilesError` naming both ids.
    """
    return runfiles.read_json(run, "synthesis.json"), runfiles.read_json(run, "depscan.json")


def build_worklist(synthesis: dict, scan: dict, modes: list[dict]) -> dict:
    """Return the worklist; raise EvidenceError for a synthesis without scan provenance."""
    if "provenance" not in synthesis["inventory"]:  # its schema lets it be left out
        raise EvidenceError("not a synthesis document: missing 'provenance'")
    coverage = _coverage(synthesis, scan)
    health = synthesis["health"]
    items, seen = [], set()
    for category, cat in sorted(synthesis["inventory"]["categories"].items()):
        if cat["status"] != "discovered":
            continue
        for dep in cat.get("dependencies", []):
            if category == "package":
                coverage["excluded"]["package"] += 1
                continue
            if dep["lifecycle"] != "run":
                coverage["excluded"]["build"] += 1
                continue
            applicable = applicable_modes(modes, category, dep.get("details") or {})
            if not applicable:
                coverage["excluded"]["not_applicable"] += 1
                continue
            sites = call_site_files(dep, health)
            correlated = _correlate(dep, set(sites), scan, seen)
            anchors = _conditions(health, dep["id"])
            items += [_item(dep, category, m, anchors, sites, correlated) for m in applicable]
    items.sort(key=lambda i: i["id"])

    def loose(key):
        rows = [r for r in scan["findings"][key] if r.get("path_class") == "first-party" and id(r) not in seen]
        return sorted(rows, key=lambda r: (r["file"], r["line"]))

    inputs = {
        "synthesis_contract_version": synthesis["contract_version"],
        "scan": {"scan_version": scan["scan_version"], "confidence": scan["coverage"]["confidence"]},
    }
    return {
        "target": synthesis["target"],
        "ref": scan.get("ref"),
        "inputs": inputs,
        "coverage": coverage,
        "sweep_limits": {"per_dependency": SWEEP_FILES_PER_DEPENDENCY, "total": SWEEP_FILES_TOTAL},
        "items": items,
        "uncorrelated": {"alarm_defs": loose("alarm_defs"), "health_checks": loose("health_checks")},
    }
