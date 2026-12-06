"""Deterministic worklist for the resilience gap analysis.

Pure function of the synthesis document, the depscan.py index and the mode
table: one item per run dependency and applicable failure mode, with the scan
records that correlate to it (decision B2) and the facts the skill needs to
choose a status. Nothing here reads the target or judges handling. The inputs
belong together because they are files of one run: `load_run_inputs` reads them
through the resolver, which refuses a file of another run.
"""

import copy
import hashlib
import json
import re

import runfiles
from depgraphlib.ids import slug
from depscanlib.source import OTHER_LANGUAGES, SOURCE_LANGUAGES
from resiliencelib.modes import CATEGORIES, PLATFORM_KINDS, applicable_modes

SWEEP_FILES_PER_DEPENDENCY = 20
SWEEP_FILES_TOTAL = 200

SOURCE_KEYS = ("resilience_calls", "instrumentation_calls", "fallback_calls")
REQUIRED_FINDINGS = (*SOURCE_KEYS, "alarm_defs", "health_checks")
CATEGORY_STATUSES = ("discovered", "not-applicable", "failed", "not-run")
LIFECYCLES = ("build", "run")
MIN_NAME_SLUG = 3
LINE_RE = re.compile(r"(.*):([0-9]{1,9})")
STALE = "the scan index predates the resilience scans (missing {what}); re-run depscan.py to rebuild it"


class EvidenceError(ValueError):
    """An input is stale, mismatched or malformed; the message says how to fix it."""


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


def _without_journeys(doc: dict) -> dict:
    """The document with the journey:<id> entries `exposure.py enrich` appends to required_for[] removed."""
    out = copy.deepcopy(doc)
    for entry in out.get("health") or []:
        for cond in (entry.get("conditions") or []) if isinstance(entry, dict) else []:
            if isinstance(cond, dict) and isinstance(cond.get("required_for"), list):
                cond["required_for"] = [r for r in cond["required_for"] if not str(r).startswith("journey:")]
    return out


def _check_health(health: object, label: str) -> None:
    if health is None:
        raise EvidenceError(f"{label} is not a synthesis document: missing 'health'")
    if not isinstance(health, list):
        raise EvidenceError(f"{label} 'health' must be a list, not {type(health).__name__}")
    for i, entry in enumerate(health):
        if not isinstance(entry, dict):
            raise EvidenceError(f"{label} health[{i}]: not an object")
        if not isinstance(entry.get("service_id"), str):
            raise EvidenceError(f"{label} health[{i}]: missing 'service_id'")


def _check_scan_records(findings: object) -> None:
    """Reject alarm/health-check records the worklist sorts and correlates on when file or line is unusable."""
    if not isinstance(findings, dict):
        raise EvidenceError("not a depscan.py document: 'findings' must be an object")
    for key in ("alarm_defs", "health_checks"):
        rows = findings.get(key)
        if rows is None:
            continue  # reported as a stale index below
        if not isinstance(rows, list):
            raise EvidenceError(f"scan findings.{key} must be a list, not {type(rows).__name__}")
        for i, rec in enumerate(rows):
            if not isinstance(rec, dict):
                raise EvidenceError(f"scan findings.{key}[{i}]: not an object")
            if not isinstance(rec.get("file"), str) or type(rec.get("line")) is not int:
                raise EvidenceError(f"scan findings.{key}[{i}]: needs a string 'file' and an integer 'line'")


def _check_inputs(synthesis: dict, scan: dict, exposure: dict | None) -> None:
    try:
        categories = synthesis["inventory"]["categories"]
        synthesis["inventory"]["provenance"]
        synthesis["contract_version"]
        synthesis["health"]
        synthesis["target"]
    except (KeyError, TypeError) as exc:
        raise EvidenceError(f"not a synthesis document: missing {exc}") from exc
    for name, cat in categories.items():
        if name not in (*CATEGORIES, "package") or cat.get("status") not in CATEGORY_STATUSES:
            raise EvidenceError(f"synthesis category {name!r} has an unrecognized name or status")
    _check_health(synthesis["health"], "synthesis")
    try:
        findings, coverage = scan["findings"], scan["coverage"]
        scan["target"], scan["scan_version"]
        coverage["skipped"], coverage["confidence"]
    except (KeyError, TypeError) as exc:
        raise EvidenceError(f"not a depscan.py document: missing {exc}") from exc
    _check_scan_records(findings)
    missing = [k for k in REQUIRED_FINDINGS if k not in findings]
    if "alarm_formats" not in coverage:
        missing.append("coverage.alarm_formats")
    if missing:
        raise EvidenceError(STALE.format(what=", ".join(missing)))
    if exposure is not None:
        _check_health(exposure.get("health"), "exposure")
        if _without_journeys(exposure) != _without_journeys(synthesis):
            raise EvidenceError(
                "exposure is stale: it is not an enriched copy of this synthesis (synthesis was rerun or changed "
                "after 'exposure.py enrich'); rerun enrich"
            )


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


def _journeys(exposure: dict | None, dependency_id: str) -> list[str]:
    if exposure is None:
        return []
    return sorted(
        {
            r
            for _, cond in _conditions(exposure["health"], dependency_id)
            for r in cond.get("required_for", [])
            if r.startswith("journey:")
        }
    )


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


def _item(dep, category, mode, anchors, sites, correlated, journeys) -> dict:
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
        "journeys": journeys,
    }


def load_run_inputs(run) -> tuple[dict, dict, dict | None, str]:
    """The run's synthesis, scan and (when sealed) enriched synthesis, and the SHA-256 of the synthesis file.

    Each file is read through the resolver, so one that carries another run's id (or none) raises
    `runfiles.RunFilesError` naming both ids. The enriched `synthesis.exposure.json` is the worklist's `exposure`
    input when the run has sealed it. The digest is of `synthesis.json`'s bytes, which is what the chaos plan
    compares (#154).
    """
    path = runfiles.sealed_path(run, "synthesis.json")
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except FileNotFoundError:
        raise runfiles.RunFilesError(
            f"run {run.run_id}: {path.name} is not sealed in this run; produce it or start a new run"
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise runfiles.RunFilesError(f"run {run.run_id}: {path.name} is unreadable ({exc}); start a new run") from exc
    runfiles.check_document(run, runfiles.TABLE["synthesis.json"], path, text)  # refuses another run's file
    synthesis = json.loads(text)
    scan = runfiles.read_json(run, "depscan.json")
    exposure = None
    if runfiles.sealed_path(run, "synthesis.exposure.json").exists():
        exposure = runfiles.read_json(run, "synthesis.exposure.json")
    return synthesis, scan, exposure, hashlib.sha256(raw).hexdigest()


def build_worklist(
    synthesis: dict,
    scan: dict,
    modes: list[dict],
    exposure: dict | None = None,
    *,
    synthesis_sha256: str | None = None,
) -> dict:
    """Return the worklist; raise EvidenceError for a stale, mismatched or malformed input.

    synthesis_sha256 is the digest of the synthesis file's bytes; None (a caller holding no file) omits it.
    """
    _check_inputs(synthesis, scan, exposure)
    coverage = _coverage(synthesis, scan)
    health = synthesis["health"]
    items, seen = [], set()
    for category, cat in sorted(synthesis["inventory"]["categories"].items()):
        if cat["status"] != "discovered":
            continue
        for dep in cat.get("dependencies", []):
            if dep["lifecycle"] not in LIFECYCLES:
                raise EvidenceError(f"{dep['id']}: lifecycle {dep['lifecycle']!r} is not one of {list(LIFECYCLES)}")
            if category == "platform":
                kind = (dep.get("details") or {}).get("kind")
                if kind not in PLATFORM_KINDS:
                    raise EvidenceError(
                        f"{dep['id']}: platform details.kind {kind!r} is not one of {list(PLATFORM_KINDS)}"
                    )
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
            journeys = _journeys(exposure, dep["id"])
            items += [_item(dep, category, m, anchors, sites, correlated, journeys) for m in applicable]
    items.sort(key=lambda i: i["id"])

    def loose(key):
        rows = [r for r in scan["findings"][key] if r.get("path_class") == "first-party" and id(r) not in seen]
        return sorted(rows, key=lambda r: (r["file"], r["line"]))

    inputs = {
        "synthesis_contract_version": synthesis["contract_version"],
        "scan": {"scan_version": scan["scan_version"], "confidence": scan["coverage"]["confidence"]},
        "exposure": exposure is not None,
    }
    if synthesis_sha256 is not None:
        inputs["synthesis_sha256"] = synthesis_sha256
    return {
        "target": synthesis["target"],
        "ref": scan.get("ref"),
        "inputs": inputs,
        "coverage": coverage,
        "sweep_limits": {"per_dependency": SWEEP_FILES_PER_DEPENDENCY, "total": SWEEP_FILES_TOTAL},
        "items": items,
        "uncorrelated": {"alarm_defs": loose("alarm_defs"), "health_checks": loose("health_checks")},
    }
