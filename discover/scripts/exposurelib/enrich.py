"""Write journey ids into the required_for[] of a copy of a synthesis document (Design Change 4)."""

from __future__ import annotations

import copy

from exposurelib.contract import check_contract


class EnrichError(ValueError):
    """The exposure and synthesis documents do not go together, or one is malformed.

    `source` is "exposure" or "synthesis" when one document is at fault, None when the pair is.
    """

    def __init__(self, message: str, source: str | None = None):
        super().__init__(message)
        self.source = source


def _ref_commit(doc: dict) -> str | None:
    ref = doc.get("ref")
    return ref.get("commit") if isinstance(ref, dict) else None


def _reachable(exposure) -> dict[str, set[str]]:
    """dependency id -> ids of the journeys with a reachable link to it. Unknown statuses are rejected."""
    problems = check_contract(exposure)
    if problems:
        raise EnrichError("not a valid exposure contract: " + "; ".join(problems[:3]), "exposure")
    out: dict[str, set[str]] = {}
    for link in exposure["links"]:
        if link["status"] == "reachable":
            out.setdefault(link["dependency_id"], set()).add(link["journey_id"])
        elif link["status"] not in ("not_reached", "unresolved"):
            raise EnrichError(
                f"link {link['journey_id']}/{link['dependency_id']}: unknown status {link['status']!r}", "exposure"
            )
    return out


def _node_ids(synthesis: dict) -> set[str]:
    graph = synthesis.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        raise EnrichError("no graph.nodes[] list", "synthesis")
    return {n["id"] for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}


def _conditions(synthesis: dict) -> list[tuple[str, dict]]:
    health = synthesis.get("health")
    if not isinstance(health, list):
        raise EnrichError("no health[] list", "synthesis")
    out = []
    for i, entry in enumerate(health):
        conditions = entry.get("conditions") if isinstance(entry, dict) else None
        if not isinstance(conditions, list):
            raise EnrichError(f"health[{i}] is not an object with a conditions[] list", "synthesis")
        for j, cond in enumerate(conditions):
            if not isinstance(cond, dict):
                raise EnrichError(f"health[{i}].conditions[{j}] is not an object", "synthesis")
            existing = cond.get("required_for")
            if not isinstance(existing, list) or not all(isinstance(x, str) for x in existing):
                raise EnrichError(f"health[{i}].conditions[{j}].required_for is not a list of strings", "synthesis")
            out.append((entry.get("service_id"), cond))
    return out


def enrich(synthesis: dict, exposure: dict) -> dict:
    """A deep copy of synthesis with journey:<id> added to required_for[]; both inputs are left untouched."""
    if not isinstance(synthesis, dict):
        raise EnrichError(f"expected a synthesis object, got {type(synthesis).__name__}", "synthesis")
    if not isinstance(exposure, dict):
        raise EnrichError(f"expected an exposure object, got {type(exposure).__name__}", "exposure")
    reachable = _reachable(exposure)
    if exposure["target"] != synthesis.get("target"):
        raise EnrichError(f"exposure is for target {exposure['target']!r}, not {synthesis.get('target')!r}")
    ref = synthesis.get("ref")
    if ref is not None and not isinstance(ref, dict):
        raise EnrichError("'ref' must be null or an object", "synthesis")
    if _ref_commit(exposure) != _ref_commit(synthesis):
        raise EnrichError(
            f"exposure ref {_ref_commit(exposure)!r} differs from synthesis ref {_ref_commit(synthesis)!r}"
        )
    known = _node_ids(synthesis)
    unknown = sorted(d for d in reachable if d not in known)
    if unknown:
        raise EnrichError(
            "reachable links name dependency ids that are not synthesis graph.nodes[] ids: " + ", ".join(unknown)
        )

    out = copy.deepcopy(synthesis)
    for anchor, cond in _conditions(out):
        wanted = {j for dep, journeys in reachable.items() if dep in (anchor, cond.get("subject_id")) for j in journeys}
        have = set(cond["required_for"])
        cond["required_for"] += sorted(f"journey:{j}" for j in wanted if f"journey:{j}" not in have)
    return out


def delivered(enriched: dict, exposure: dict) -> bool:
    """True when some condition carries a journey:<id> for a reachable link to its dependency (new or already there)."""
    reachable = _reachable(exposure)
    for anchor, cond in _conditions(enriched):
        for dep, journeys in reachable.items():
            if dep in (anchor, cond.get("subject_id")) and any(
                f"journey:{j}" in cond["required_for"] for j in journeys
            ):
                return True
    return False
