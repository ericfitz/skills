"""Build the exposure contract from a resolution file, and apply reviews to it.

The resolution file may have been edited by an LLM, so it is validated in full here: `resolve` never reads it back.
The schema cannot express the cross-field rules (reachable needs path evidence, `unresolved` only on unresolved
links, statistics agree with the arrays); `check_contract` enforces them, and both the producer and `review` call it.
"""

from __future__ import annotations

import copy
from pathlib import Path

from validate import CONTRACTS, validate

from depscanlib.source import SOURCE_LANGUAGES

from .codegraph import CALL_RELATIONS, CodeGraph
from .pathquery import PathResult

CONTRACT_VERSION = "1.0.0"
RESOLUTION_VERSION = 1
BOUNDARY_CLAIM = (
    "A journey that reaches a dependency only through another component over the network is reported not_reached."
)
CRITICALITIES = ("critical", "high", "medium", "low")
JOURNEY_RESOLVERS = ("heuristic", "llm")
SITE_RESOLVERS = ("heuristic", "llm", "edge", "enclosing")
SITE_SKIP_REASONS = ("not_code", "malformed")
SITE_UNRESOLVED_REASONS = ("file_not_in_graph",)
REVIEW_VALUES = ("corroborated", "uncorroborated")

_SCHEMA_CACHE: dict = {}


class ResolutionError(ValueError):
    """The resolution file is malformed or names something the graph does not hold."""


class ReviewError(ValueError):
    """A review file is malformed or reviews a link it may not."""


class ContractError(ValueError):
    """A contract document breaks the schema or a cross-field rule."""


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _named(prefix: str, index: int, entry) -> str:
    ident = entry.get("id") if isinstance(entry, dict) else None
    return f"{prefix}[{index}] ({ident})" if _text(ident) else f"{prefix}[{index}]"


# ---------------------------------------------------------------- resolution validation


def _journey_problems(i: int, entry, graph: CodeGraph | None, seen: set) -> list[str]:
    where = _named("journeys", i, entry)
    if not isinstance(entry, dict):
        return [f"{where}: expected an object, got {type(entry).__name__}"]
    problems = []
    for key in ("id", "name", "entry_point"):
        if not _text(entry.get(key)):
            problems.append(f"{where}: '{key}' must be a non-empty string")
    if entry.get("business_criticality") not in CRITICALITIES:
        problems.append(
            f"{where}: business_criticality {entry.get('business_criticality')!r} is not one of {CRITICALITIES}"
        )
    if _text(entry.get("id")):
        if entry["id"] in seen:
            problems.append(f"{where}: duplicate journey id {entry['id']!r}")
        seen.add(entry["id"])
    node_id, by, reason = entry.get("node_id"), entry.get("resolved_by"), entry.get("reason")
    if node_id is None:
        if not _text(reason):
            problems.append(f"{where}: a null node_id needs a 'reason' string")
        if by is not None:
            problems.append(f"{where}: resolved_by {by!r} with a null node_id (must be null)")
    else:
        if not _text(node_id):
            problems.append(f"{where}: node_id must be a non-empty string or null")
        elif graph is not None and node_id not in graph.nodes:
            problems.append(f"{where}: node_id {node_id!r} is not in the graph")
        if by not in JOURNEY_RESOLVERS:
            problems.append(f"{where}: resolved_by {by!r} is not one of {JOURNEY_RESOLVERS}")
    return problems


def _site_problems(where: str, site, graph: CodeGraph | None, seen: set) -> list[str]:
    if not isinstance(site, dict):
        return [f"{where}: expected an object, got {type(site).__name__}"]
    problems = []
    text = site.get("site")
    if not _text(text):
        problems.append(f"{where}: 'site' must be a non-empty string")
    else:
        if text in seen:
            problems.append(f"{where}: duplicate site {text!r}")
        seen.add(text)
        where = f"{where} ({text})"
    node_id, by, reason = site.get("node_id"), site.get("resolved_by"), site.get("reason")
    if node_id is None:
        allowed = SITE_SKIP_REASONS + SITE_UNRESOLVED_REASONS
        if reason not in allowed:
            problems.append(f"{where}: a null node_id needs a reason in {allowed}, got {reason!r}")
        if by is not None:
            problems.append(f"{where}: resolved_by {by!r} with a null node_id (must be null)")
    else:
        if not _text(node_id):
            problems.append(f"{where}: node_id must be a non-empty string or null")
        elif graph is not None and node_id not in graph.nodes:
            problems.append(f"{where}: node_id {node_id!r} is not in the graph")
        if by not in SITE_RESOLVERS:
            problems.append(f"{where}: resolved_by {by!r} is not one of {SITE_RESOLVERS}")
    return problems


def _ref_problem(ref) -> str | None:
    if ref is None:
        return None
    if isinstance(ref, dict) and _text(ref.get("name")) and _text(ref.get("commit")):
        return None
    return "'ref' must be null or an object with string 'name' and 'commit'"


def validate_resolution(resolution, graph: CodeGraph | None = None) -> None:
    """Raise one ResolutionError naming every offender. With a graph, node ids are looked up in it too."""
    if not isinstance(resolution, dict):
        raise ResolutionError(f"expected a resolution object, got {type(resolution).__name__}")
    problems = []
    version = resolution.get("resolution_version")
    if isinstance(version, bool) or version != RESOLUTION_VERSION:
        problems.append(
            f"resolution_version must be {RESOLUTION_VERSION}, got {resolution.get('resolution_version')!r}"
        )
    if not _text(resolution.get("target")):
        problems.append("'target' must be a non-empty string")
    if (problem := _ref_problem(resolution.get("ref"))) is not None:
        problems.append(problem)
    if resolution.get("journey_source") not in ("confirmed", "candidate"):
        problems.append(f"journey_source {resolution.get('journey_source')!r} is not 'confirmed' or 'candidate'")
    engine = resolution.get("engine")
    if not (
        isinstance(engine, dict)
        and engine.get("tool") == "graphify"
        and _text(engine.get("version"))
        and isinstance(engine.get("relations"), list)
        and all(_text(r) for r in engine["relations"])
    ):
        problems.append("'engine' must be {tool: 'graphify', version: string, relations: [string]}")
    elif engine["relations"] != list(CALL_RELATIONS):
        problems.append(
            f"engine relations {engine['relations']!r} are not the relations this tool searches "
            f"{list(CALL_RELATIONS)!r}; the resolution is stale, rerun resolve (--force) to rebuild it"
        )
    for key in ("root", "graph", "calls_graph"):
        if not _text(resolution.get(key)):
            problems.append(f"'{key}' must be a path string")
    if _text(resolution.get("root")) and not Path(resolution["root"]).is_absolute():
        problems.append(f"'root' must be an absolute path, got {resolution['root']!r}")
    journeys, dependencies = resolution.get("journeys"), resolution.get("dependencies")
    if not isinstance(journeys, list):
        problems.append("'journeys' must be a list")
        journeys = []
    if not isinstance(dependencies, list):
        problems.append("'dependencies' must be a list")
        dependencies = []
    seen: set = set()
    for i, entry in enumerate(journeys):
        problems += _journey_problems(i, entry, graph, seen)
    seen = set()
    for i, dep in enumerate(dependencies):
        where = _named("dependencies", i, dep)
        if not isinstance(dep, dict):
            problems.append(f"{where}: expected an object, got {type(dep).__name__}")
            continue
        if not _text(dep.get("id")):
            problems.append(f"{where}: 'id' must be a non-empty string")
        else:
            if dep["id"] in seen:
                problems.append(f"{where}: duplicate dependency id {dep['id']!r}")
            seen.add(dep["id"])
        sites = dep.get("sites")
        if not isinstance(sites, list):
            problems.append(f"{where}: 'sites' must be a list")
            continue
        seen_sites: set = set()
        for k, site in enumerate(sites):
            problems += _site_problems(f"{where}.sites[{k}]", site, graph, seen_sites)
    if problems:
        raise ResolutionError("invalid resolution file: " + "; ".join(problems))


# ---------------------------------------------------------------- building the contract


class _Queries:
    """Path queries cached per (source, target, graph)."""

    def __init__(self, runner):
        self._runner = runner
        self._cache: dict[tuple, PathResult] = {}

    def __call__(self, source: str, target: str, graph: Path) -> PathResult:
        key = (source, target, str(graph))
        if key not in self._cache:
            self._cache[key] = self._runner(source, target, graph)
        return self._cache[key]


def _location(graph: CodeGraph, node_id: str) -> str:
    node = graph.nodes[node_id]
    return f"{node.file}:{node.line}" if node.line is not None else node.file


def _journey_doc(entry: dict, graph: CodeGraph) -> dict:
    node = entry["node_id"]
    resolved = None
    if node is not None:
        resolved = {
            "id": node,
            "label": graph.nodes[node].label,
            "location": _location(graph, node),
            "resolved_by": entry["resolved_by"],
        }
    return {
        "id": entry["id"],
        "name": entry["name"],
        "business_criticality": entry["business_criticality"],
        "entry_point": entry["entry_point"],
        "resolved_node": resolved,
        "unresolved_reason": entry["reason"] if node is None else None,
    }


def _evidence(site: dict, outcome: str, path: dict | None = None, hint: str | None = None) -> dict:
    return {"site": site["site"], "node_id": site["node_id"], "outcome": outcome, "path": path, "structural_hint": hint}


def _link(journey: dict, dep: dict, graph: CodeGraph, calls_graph: Path, query: _Queries) -> dict:
    sites = dep["sites"]
    journey_node = journey["node_id"]
    has_site = any(s["node_id"] is not None for s in sites)
    base = {"journey_id": journey["id"], "dependency_id": dep["id"], "review": "none", "review_note": None}
    tail = {"covered_by": []}
    if journey_node is None or not has_site:
        if journey_node is None and not has_site:
            end, reason = "both", f"entry point: {journey['reason']}; dependency: no_code_site"
        elif journey_node is None:
            end, reason = "entry_point", journey["reason"]
        else:
            end, reason = "dependency", "no_code_site"
        evidence = [_evidence(s, "unresolved") for s in sites]
        return {
            **base,
            "status": "unresolved",
            "unresolved": {"end": end, "reason": reason},
            "evidence": evidence,
            **tail,
        }
    evidence = []
    for site in sites:
        node = site["node_id"]
        if node is None:
            evidence.append(_evidence(site, "unresolved"))
            continue
        found = query(journey_node, node, calls_graph)
        if found.outcome == "path":
            text = found.text if found.text else graph.nodes[node].label
            evidence.append(_evidence(site, "path", {"hops": found.hops, "text": text, "confidence": found.confidence}))
        elif found.outcome == "no_path":
            raw = query(journey_node, node, graph.path)
            hint = (raw.text or graph.nodes[node].label) if raw.outcome == "path" else None
            evidence.append(_evidence(site, "no_path", None, hint))
        else:
            evidence.append(_evidence(site, "unresolved"))
    outcomes = {e["outcome"] for e in evidence}
    if "path" in outcomes:
        status, unresolved = "reachable", None
    elif "no_path" in outcomes:
        status, unresolved = "not_reached", None
    else:
        status = "unresolved"
        unresolved = {"end": "dependency", "reason": "graph_lookup_failed"}
    return {**base, "status": status, "unresolved": unresolved, "evidence": evidence, **tail}


def _site_stats(dependencies: list[dict]) -> dict:
    counts = {"total": 0, "resolved": 0, "unresolved": 0, "skipped_non_code": 0}
    for dep in dependencies:
        for site in dep["sites"]:
            counts["total"] += 1
            if site["node_id"] is not None:
                counts["resolved"] += 1
            elif site["reason"] in SITE_SKIP_REASONS:
                counts["skipped_non_code"] += 1
            else:
                counts["unresolved"] += 1
    return counts


def _unchecked(evidence: dict) -> bool:
    """A site no query could settle: its node failed the path query, or it is a source file with no node.

    A site in a non-source file (a compose file, a manifest) is never graph-coverable, so it does not count.
    """
    if evidence["outcome"] != "unresolved":
        return False
    if evidence["node_id"] is not None:
        return True
    name = evidence["site"].rsplit(":", 1)[0].rsplit("/", 1)[-1]
    return name[name.rfind(".") :].lower() in SOURCE_LANGUAGES if "." in name else False


def _settled(link: dict) -> bool:
    """A corroborated review settles a not_reached link only when no source site was left unchecked."""
    return link["review"] == "corroborated" and not any(_unchecked(e) for e in link["evidence"])


def _assumptions(contract: dict) -> list[dict]:
    out = [
        {
            "claim": BOUNDARY_CLAIM,
            "why_unconfirmed": "The graph holds static call relations inside the scanned code only; "
            "calls that cross a process or network boundary are not edges in it.",
        }
    ]
    if contract["journey_source"] == "candidate":
        out.append(
            {
                "claim": "The journeys are unconfirmed candidates mined from code and documents, not a confirmed list.",
                "why_unconfirmed": "No confirmed journeys document was available; journeys may be missing or wrong.",
            }
        )
    names = {j["id"]: j["name"] for j in contract["journeys"]}
    for jid in sorted(names):
        deps = sorted(
            link["dependency_id"]
            for link in contract["links"]
            if link["journey_id"] == jid and link["status"] == "not_reached" and not _settled(link)
        )
        if deps:
            out.append(
                {
                    "claim": f"Journey {jid} ({names[jid]}) does not reach: {', '.join(deps)}.",
                    "why_unconfirmed": "No call path was found, which is not proof: the graph does not follow dynamic "
                    "dispatch, dependency injection, framework routing, or module-level clients, and no reviewer "
                    "has corroborated it by reading the code.",
                }
            )
    return out


def _statistics(contract: dict, site_counts: dict) -> dict:
    journeys = contract["journeys"]
    resolved = sum(1 for j in journeys if j["resolved_node"] is not None)
    links = contract["links"]
    return {
        "journeys": {"total": len(journeys), "resolved": resolved, "unresolved": len(journeys) - resolved},
        "sites": site_counts,
        "links": {
            "total": len(links),
            "reachable": sum(1 for x in links if x["status"] == "reachable"),
            "not_reached": sum(1 for x in links if x["status"] == "not_reached"),
            "unresolved": sum(1 for x in links if x["status"] == "unresolved"),
        },
    }


def build_contract(resolution: dict, graph: CodeGraph, runner) -> dict:
    """A document valid against exposure.schema.json with every review "none". PathQueryError propagates."""
    validate_resolution(resolution, graph)
    calls_graph = Path(resolution["calls_graph"])
    query = _Queries(runner)
    journeys = sorted(resolution["journeys"], key=lambda j: j["id"])
    dependencies = sorted(resolution["dependencies"], key=lambda d: d["id"])
    contract = {
        "contract_version": CONTRACT_VERSION,
        "target": resolution["target"],
        "ref": copy.deepcopy(resolution["ref"]),
        "journey_source": resolution["journey_source"],
        "engine": copy.deepcopy(resolution["engine"]),
        "journeys": [_journey_doc(j, graph) for j in journeys],
        "links": [_link(j, d, graph, calls_graph, query) for j in journeys for d in dependencies],
    }
    contract["statistics"] = _statistics(contract, _site_stats(dependencies))
    contract["assumptions"] = _assumptions(contract)
    problems = check_contract(contract)
    if problems:
        raise ContractError("internal error, the built contract is inconsistent: " + "; ".join(problems))
    return contract


# ---------------------------------------------------------------- consistency rules


def _schema() -> dict:
    if "schema" not in _SCHEMA_CACHE:
        import json

        _SCHEMA_CACHE["schema"] = json.loads((CONTRACTS / "exposure.schema.json").read_text(encoding="utf-8"))
    return _SCHEMA_CACHE["schema"]


def _link_problems(where: str, link: dict) -> list[str]:
    status, evidence = link["status"], link["evidence"]
    outcomes = [e["outcome"] for e in evidence]
    problems = []
    for e in evidence:
        if (e["outcome"] == "path") != (e["path"] is not None):
            problems.append(f"{where}: evidence {e['site']} has outcome {e['outcome']} but path {e['path']!r}")
        if e["structural_hint"] is not None and e["outcome"] != "no_path":
            problems.append(f"{where}: evidence {e['site']} has a structural_hint without a no_path outcome")
    if status == "reachable" and "path" not in outcomes:
        problems.append(f"{where}: reachable without path evidence")
    if status == "not_reached" and ("path" in outcomes or "no_path" not in outcomes):
        problems.append(f"{where}: not_reached needs a no_path evidence entry and no path entry")
    if status != "reachable" and "path" in outcomes:
        problems.append(f"{where}: {status} has path evidence")
    if (status == "unresolved") != (link["unresolved"] is not None):
        problems.append(f"{where}: 'unresolved' must be non-null exactly when status is unresolved")
    if (link["review"] == "none") != (link["review_note"] is None):
        problems.append(f"{where}: review_note must be null exactly when review is none")
    if link["review"] != "none" and status != "not_reached":
        problems.append(f"{where}: only a not_reached link may carry a review")
    if link["covered_by"]:
        problems.append(f"{where}: covered_by must be empty")
    return problems


def check_contract(contract) -> list[str]:
    """Schema violations first; when the shape is sound, the cross-field rules the schema cannot express."""
    try:
        errors = validate(contract, _schema(), base_dir=CONTRACTS)
    except (RecursionError, TypeError, KeyError, ValueError) as exc:
        return [f"schema check failed: {type(exc).__name__}: {str(exc)[:80]}"]
    if errors:
        return [str(e) for e in errors[:10]]
    problems = []
    ids = [j["id"] for j in contract["journeys"]]
    if len(set(ids)) != len(ids):
        problems.append("duplicate journey id")
    for j in contract["journeys"]:
        if (j["resolved_node"] is None) != (j["unresolved_reason"] is not None):
            problems.append(f"journey {j['id']}: unresolved_reason must be set exactly when resolved_node is null")
    seen = set()
    for link in contract["links"]:
        pair = (link["journey_id"], link["dependency_id"])
        where = f"link {pair[0]}/{pair[1]}"
        if pair in seen:
            problems.append(f"{where}: duplicate link")
        seen.add(pair)
        if pair[0] not in ids:
            problems.append(f"{where}: journey_id is not in journeys[]")
        problems += _link_problems(where, link)
    stats = contract["statistics"]
    expected = _statistics(contract, stats["sites"])
    for key in ("journeys", "links"):
        if stats[key] != expected[key]:
            problems.append(f"statistics.{key} {stats[key]} disagree with the arrays ({expected[key]})")
    sites = stats["sites"]
    if sites["total"] != sites["resolved"] + sites["unresolved"] + sites["skipped_non_code"]:
        problems.append("statistics.sites: total is not the sum of its parts")
    return problems


# ---------------------------------------------------------------- reviews


def _review_rows(review) -> list[dict]:
    if not isinstance(review, dict) or set(review) != {"reviews"} or not isinstance(review["reviews"], list):
        raise ReviewError('a review file must be {"reviews": [...]} and nothing else')
    problems = []
    for i, row in enumerate(review["reviews"]):
        if not isinstance(row, dict) or set(row) != {"journey_id", "dependency_id", "review", "note"}:
            problems.append(f"reviews[{i}]: must be an object with exactly journey_id, dependency_id, review, note")
            continue
        for key in ("journey_id", "dependency_id", "note"):
            if not _text(row[key]):
                problems.append(f"reviews[{i}]: '{key}' must be a non-empty string")
        if row["review"] not in REVIEW_VALUES:
            problems.append(f"reviews[{i}]: review {row['review']!r} is not one of {REVIEW_VALUES}")
    if problems:
        raise ReviewError("invalid review file: " + "; ".join(problems))
    return review["reviews"]


def apply_review(contract: dict, review: dict) -> dict:
    """A new document with the reviews applied. Statuses are unchanged; assumptions are rebuilt."""
    rows = _review_rows(review)
    problems = check_contract(contract)
    if problems:
        raise ContractError("the exposure contract is invalid: " + "; ".join(problems))
    out = copy.deepcopy(contract)
    links = {(x["journey_id"], x["dependency_id"]): x for x in out["links"]}
    seen: set = set()
    problems = []
    for row in rows:
        pair = (row["journey_id"], row["dependency_id"])
        label = f"{pair[0]}/{pair[1]}"
        if pair in seen:
            problems.append(f"{label}: reviewed more than once in this file")
        seen.add(pair)
        link = links.get(pair)
        if link is None:
            problems.append(f"{label}: not a link in the contract")
        elif link["status"] != "not_reached":
            problems.append(f"{label}: status is {link['status']}; only a not_reached link can be reviewed")
        else:
            link["review"], link["review_note"] = row["review"], row["note"]
    if problems:
        raise ReviewError("; ".join(problems))
    out["assumptions"] = _assumptions(out)
    return out
