"""Key-union merge of the six discovery envelopes.

Each discovery skill emits a full envelope with exactly one category
populated, so merging is a key union rather than a transform.

The merge also carries each category's scan confidence (the envelope's
scan.confidence) into a `provenance` map. When several envelopes populate one
category the least confident value wins, in the order low, partial, not stated
(None), high. This mirrors `failed` never being downgraded: a weaker finding
is never hidden by a stronger one.
"""

import json


class MixedProvenanceError(ValueError):
    """Envelopes were discovered from different repos or refs."""


class InvalidProvenanceError(ValueError):
    """An envelope's scan is present but is not a recognized scan provenance."""


# Weakest first; the weakest confidence stated for a category wins.
CONFIDENCE_ORDER = ("low", "partial", None, "high")


def _stated_confidence(envelope):
    """Return the envelope's scan confidence, or None when it states none."""
    scan = envelope.get("scan")
    if scan is None:
        return None
    if (
        not isinstance(scan, dict)
        or not isinstance(scan.get("scan_version"), str)
        or scan.get("confidence") not in ("high", "partial", "low")
    ):
        raise InvalidProvenanceError(
            f"envelope for categories {sorted(envelope.get('categories') or {})} has scan {scan!r}; "
            'expected {"scan_version": ..., "confidence": "high" | "partial" | "low"}'
        )
    return scan["confidence"]


def merge_envelopes(envelopes):
    """Return {"categories": {...}, "provenance": {...}} from discovery envelopes.

    status is never flattened: a failed scan and an empty result are different
    findings, and collapsing them would let a report state as fact that a
    system has no dependencies of a kind when the scan simply broke.
    """
    provenance = {(e.get("target"), json.dumps(e.get("ref"), sort_keys=True)) for e in envelopes}
    if len(provenance) > 1:
        raise MixedProvenanceError(f"envelopes disagree on target/ref: {sorted(provenance)}")
    categories = {}
    weakest = {}
    for envelope in envelopes:
        confidence = _stated_confidence(envelope)
        for name, block in (envelope.get("categories") or {}).items():
            target = categories.setdefault(
                name, {"status": block.get("status", "discovered"), "dependencies": [], "assumptions": []}
            )
            rank = CONFIDENCE_ORDER.index(confidence)
            weakest[name] = min(weakest.get(name, rank), rank)
            if block.get("status") == "failed":
                target["status"] = "failed"
            seen = {d["id"] for d in target["dependencies"] if "id" in d}
            for dep in block.get("dependencies") or []:
                if dep.get("id") not in seen:
                    target["dependencies"].append(dep)
                    seen.add(dep.get("id"))
            target["assumptions"].extend(block.get("assumptions") or [])
    for block in categories.values():
        block["dependencies"].sort(key=lambda d: d.get("id", ""))
    return {
        "categories": categories,
        "provenance": {name: {"confidence": CONFIDENCE_ORDER[weakest[name]]} for name in categories},
    }
