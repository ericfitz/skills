"""Readers for the saved contract files chaos-plan consumes.

Each reader walks only the fields it returns, checks the type of every value before
using it, and raises ChaosError("<label>: <json path>: <problem>") for anything
malformed. No reader writes, and none echoes a value it did not first reduce to a
short string, so a hostile document cannot blow up an error message.
"""

import os
import re
from collections.abc import Callable
from pathlib import Path

from chaoslib.cli import ChaosError

STATUSES = ("gap", "partial", "not_assessable", "covered")  # worst first
CATEGORIES = ("config", "network", "platform", "security", "service")
SIGNAL_KINDS = ("metric", "alarm", "log", "behavior")
CRITICALITIES = ("critical", "high", "medium", "low")  # highest first
LINK_STATUSES = ("reachable", "not_reached", "unresolved")
CATEGORY_STATES = ("discovered", "not-applicable", "failed", "not-run")
HANDLING_KINDS = (
    "timeout",
    "deadline",
    "retry",
    "circuit-breaker",
    "fallback",
    "metric",
    "log",
    "alarm",
    "health_check",
    "validation",
    "other",
)
CONFIDENCES = ("high", "low")
JOURNEY_SOURCES = ("confirmed", "candidate")

# Details fields copied into a synthesis descriptor, per category. Nothing else leaves the reader.
_DESCRIPTOR_FIELDS = {
    "service": ("kind", "protocol", "managed_by", "config_keys"),
    "network": ("kind", "value", "direction", "protocol"),
    "security": ("kind", "provider", "scope"),
    "config": ("mechanism", "key"),
    "platform": ("kind", "declared_value", "source", "component"),
}
_PROFILE_KEYS = ("name", "cloud", "addressing", "do_not_touch")


def has_dot_segments(path: str) -> bool:
    """True when an absolute path contains a '.' or '..' segment (it is not normalized)."""
    return any(part in (".", "..") for part in path.split("/"))


def is_file_line(value: object) -> bool:
    """True for 'path:line' with a non-empty path and a positive integer line."""
    if not isinstance(value, str):
        return False
    path, sep, line = value.rpartition(":")
    return bool(sep and path and line.isascii() and line.isdigit() and int(line) > 0)


def _show(value: object, limit: int = 40) -> str:
    """A short, safe rendering of a value for an error message; never repr a container."""
    if isinstance(value, str):
        text = value if len(value) <= limit else value[: limit - 3] + "..."
        return repr(text)
    return type(value).__name__


def _ident(value: object) -> str:
    """Render an id, path, key or commit that a reader must be able to name in full."""
    return _show(value, 300)


class _Reader:
    def __init__(self, label: str):
        self.label = label

    def fail(self, path: str, problem: str) -> ChaosError:
        return ChaosError(f"{self.label}: {path}: {problem}")

    def obj(self, value: object, path: str) -> dict:
        if not isinstance(value, dict):
            raise self.fail(path, f"expected an object, got {_show(value)}")
        return value

    def arr(self, value: object, path: str) -> list:
        if not isinstance(value, list):
            raise self.fail(path, f"expected an array, got {_show(value)}")
        return value

    def string(self, value: object, path: str, *, nonempty: bool = False) -> str:
        if not isinstance(value, str):
            raise self.fail(path, f"expected a string, got {_show(value)}")
        if nonempty and not value:
            raise self.fail(path, "must not be empty")
        return value

    def boolean(self, value: object, path: str) -> bool:
        if not isinstance(value, bool):
            raise self.fail(path, f"expected a boolean, got {_show(value)}")
        return value

    def enum(self, value: object, allowed: tuple, path: str) -> str:
        if not isinstance(value, str) or value not in allowed:
            raise self.fail(path, f"{_show(value)} is not one of {', '.join(allowed)}")
        return value

    def required(self, parent: dict, key: str, path: str) -> object:
        if key not in parent:
            raise self.fail(path, f"missing required key {key!r}")
        return parent[key]

    def str_list(self, value: object, path: str) -> list[str]:
        items = self.arr(value, path)
        return [self.string(item, f"{path}[{i}]") for i, item in enumerate(items)]

    def header(self, doc: dict) -> dict:
        """contract_version, target, ref: the three fields every analysis document carries."""
        self.obj(doc, "$")
        version = self.string(self.required(doc, "contract_version", "$"), "$.contract_version")
        target = self.string(self.required(doc, "target", "$"), "$.target", nonempty=True)
        if not os.path.isabs(target):
            raise self.fail("$.target", f"must be an absolute path, got {_ident(target)}")
        if has_dot_segments(target):
            raise self.fail("$.target", f"must be a normalized path without '.' or '..' segments, got {_ident(target)}")
        return {"contract_version": version, "target": target, "ref": self.ref(doc.get("ref"))}

    def ref(self, value: object) -> dict | None:
        if value is None:
            return None
        ref = self.obj(value, "$.ref")
        return {
            "name": self.string(self.required(ref, "name", "$.ref"), "$.ref.name"),
            "commit": self.string(self.required(ref, "commit", "$.ref"), "$.ref.commit"),
        }


def _guarded(label: str):
    """A reader raises ChaosError only: anything unexpected is converted, never leaked."""

    def decorate(func: Callable[[dict], dict]) -> Callable[[dict], dict]:
        def wrapper(doc: dict) -> dict:
            try:
                return func(doc)
            except ChaosError:
                raise
            except Exception as exc:
                raise ChaosError(f"{label}: $: unreadable document ({type(exc).__name__})") from exc

        wrapper.__name__ = func.__name__
        wrapper.__doc__ = func.__doc__
        return wrapper

    return decorate


def _evidence(r: _Reader, value: object, path: str, owner: str) -> str:
    text = r.string(value, path)
    if not is_file_line(text):
        raise r.fail(path, f"finding {owner}: evidence {_ident(text)} is not file:line")
    return text


def _read_signal(r: _Reader, item: object, path: str, owner: str) -> dict:
    remediation = r.obj(item, path)
    signal = r.obj(r.required(remediation, "expected_signal", path), f"{path}.expected_signal")
    spath = f"{path}.expected_signal"
    conventions = []
    for k, conv in enumerate(r.arr(signal.get("conventions", []), f"{spath}.conventions")):
        cpath = f"{spath}.conventions[{k}]"
        conv = r.obj(conv, cpath)
        conventions.append(
            {
                "description": r.string(r.required(conv, "description", cpath), f"{cpath}.description"),
                "evidence": _evidence(r, r.required(conv, "evidence", cpath), f"{cpath}.evidence", owner),
            }
        )
    return {
        "kind": r.enum(r.required(signal, "kind", spath), SIGNAL_KINDS, f"{spath}.kind"),
        "description": r.string(r.required(signal, "description", spath), f"{spath}.description"),
        "conventions": conventions,
    }


def _read_finding(r: _Reader, raw: object, path: str) -> dict:
    item = r.obj(raw, path)
    finding_id = r.string(r.required(item, "id", path), f"{path}.id", nonempty=True)
    dependency_id = r.string(r.required(item, "dependency_id", path), f"{path}.dependency_id", nonempty=True)
    mode = r.string(r.required(item, "failure_mode", path), f"{path}.failure_mode")
    owner = _ident(finding_id)
    if not mode or "/" in mode:
        raise r.fail(f"{path}.failure_mode", f"finding {owner}: must be non-empty and contain no '/'")
    if finding_id != f"{dependency_id}/{mode}":
        raise r.fail(f"{path}.id", f"finding {owner}: must be '<dependency_id>/<failure_mode>'")
    status = r.enum(r.required(item, "status", path), STATUSES, f"{path}.status")
    handling = []
    for j, h in enumerate(r.arr(r.required(item, "handling", path), f"{path}.handling")):
        hpath = f"{path}.handling[{j}]"
        h = r.obj(h, hpath)
        description = h.get("description")
        if description is not None:
            description = r.string(description, f"{hpath}.description")
        handling.append(
            {
                "kind": r.enum(r.required(h, "kind", hpath), HANDLING_KINDS, f"{hpath}.kind"),
                "evidence": _evidence(r, r.required(h, "evidence", hpath), f"{hpath}.evidence", owner),
                "description": description,
            }
        )
    if status == "covered" and not handling:
        raise r.fail(f"{path}.handling", f"finding {owner}: a covered finding must cite handling")
    proposed = r.boolean(r.required(item, "proposed", path), f"{path}.proposed")
    reason = item.get("proposed_reason")
    if reason is not None:
        reason = r.string(reason, f"{path}.proposed_reason")
    if proposed and not (reason and reason.strip()):
        raise r.fail(f"{path}.proposed_reason", f"finding {owner}: a proposed finding needs proposed_reason")
    signals = [
        _read_signal(r, rem, f"{path}.remediation[{k}]", owner)
        for k, rem in enumerate(r.arr(r.required(item, "remediation", path), f"{path}.remediation"))
    ]
    return {
        "id": finding_id,
        "dependency_id": dependency_id,
        "dependency_name": _dependency_name(r, r.required(item, "dependency_name", path), f"{path}.dependency_name"),
        "category": r.enum(r.required(item, "category", path), CATEGORIES, f"{path}.category"),
        "failure_mode": mode,
        "proposed": proposed,
        "proposed_reason": reason,
        "status": status,
        "confidence": r.enum(r.required(item, "confidence", path), CONFIDENCES, f"{path}.confidence"),
        "handling": handling,
        "signals": signals,
    }


def _dependency_name(r: _Reader, value: object, path: str) -> str:
    name = r.string(value, path, nonempty=True)
    if not name.strip():
        raise r.fail(path, "must not be blank")
    return name


_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def _synthesis_digest(r: _Reader, doc: dict) -> str:
    recorded = doc.get("inputs")
    path = "$.inputs.synthesis_sha256"
    if recorded is None:
        raise r.fail(
            "$.inputs",
            "missing: this file does not record which synthesis file it analyzed; re-run discover:resilience",
        )
    recorded = r.obj(recorded, "$.inputs")
    value = recorded.get("synthesis_sha256")
    if value is None:
        raise r.fail(
            path, "missing: this file does not record which synthesis file it analyzed; re-run discover:resilience"
        )
    if not isinstance(value, str) or not _SHA256_HEX.fullmatch(value):
        raise r.fail(path, f"expected 64 lowercase hex characters, got {_show(value)}")
    return value


@_guarded("resilience")
def read_resilience(doc: dict) -> dict:
    """Read a resilience contract file; an absent category is recorded 'not-run', never skipped."""
    r = _Reader("resilience")
    result = r.header(doc)
    coverage = r.obj(r.required(doc, "coverage", "$"), "$.coverage")
    states = r.obj(r.required(coverage, "categories", "$.coverage"), "$.coverage.categories")
    categories = {}
    for category in CATEGORIES:
        if category not in states:
            categories[category] = "not-run"
            continue
        path = f"$.coverage.categories.{category}"
        entry = r.obj(states[category], path)
        categories[category] = r.enum(r.required(entry, "status", path), CATEGORY_STATES, f"{path}.status")
    findings, seen = [], set()
    for i, raw in enumerate(r.arr(r.required(doc, "findings", "$"), "$.findings")):
        found = _read_finding(r, raw, f"$.findings[{i}]")
        if found["id"] in seen:
            raise r.fail(f"$.findings[{i}].id", f"duplicate finding id {_ident(found['id'])}")
        seen.add(found["id"])
        findings.append(found)
    assumptions = []
    for i, raw in enumerate(r.arr(r.required(doc, "assumptions", "$"), "$.assumptions")):
        path = f"$.assumptions[{i}]"
        raw = r.obj(raw, path)
        assumptions.append(
            {
                "claim": r.string(r.required(raw, "claim", path), f"{path}.claim"),
                "why_unconfirmed": r.string(r.required(raw, "why_unconfirmed", path), f"{path}.why_unconfirmed"),
                "finding_ids": r.str_list(raw.get("finding_ids", []), f"{path}.finding_ids"),
            }
        )
    digest = _synthesis_digest(r, doc)
    return {
        **result,
        "categories": categories,
        "findings": findings,
        "assumptions": assumptions,
        "synthesis_sha256": digest,
    }


def _descriptor(r: _Reader, category: str, details: dict, path: str) -> list[dict]:
    pairs = []
    for field in _DESCRIPTOR_FIELDS[category]:
        value = details.get(field)
        if value is None:
            continue
        fpath = f"{path}.{field}"
        if field == "config_keys":
            pairs.extend({"name": "config_key", "value": v} for v in r.str_list(value, fpath))
        else:
            pairs.append({"name": field, "value": r.string(value, fpath)})
    return pairs


@_guarded("synthesis")
def read_synthesis(doc: dict) -> dict:
    """Read a synthesis contract file into its non-package dependencies with a whitelisted descriptor."""
    r = _Reader("synthesis")
    result = r.header(doc)
    inventory = r.obj(r.required(doc, "inventory", "$"), "$.inventory")
    categories = r.obj(r.required(inventory, "categories", "$.inventory"), "$.inventory.categories")
    dependencies: dict[str, dict] = {}
    for category, bucket in categories.items():
        path = f"$.inventory.categories.{category}"
        if category != "package" and category not in CATEGORIES:
            raise r.fail(path, f"unknown category {_ident(category)}")
        bucket = r.obj(bucket, path)
        if category == "package":
            continue
        for i, raw in enumerate(r.arr(bucket.get("dependencies", []), f"{path}.dependencies")):
            dpath = f"{path}.dependencies[{i}]"
            dep = r.obj(raw, dpath)
            dep_id = r.string(r.required(dep, "id", dpath), f"{dpath}.id", nonempty=True)
            if dep_id in dependencies:
                raise r.fail(f"{dpath}.id", f"duplicate dependency id {_ident(dep_id)}")
            details = dep.get("details")
            details = {} if details is None else r.obj(details, f"{dpath}.details")
            dependencies[dep_id] = {
                "id": dep_id,
                "name": r.string(r.required(dep, "name", dpath), f"{dpath}.name"),
                "category": category,
                "evidence": r.str_list(dep.get("evidence", []), f"{dpath}.evidence"),
                "related_ids": r.str_list(dep.get("related_ids", []), f"{dpath}.related_ids"),
                "descriptor": _descriptor(r, category, details, f"{dpath}.details"),
            }
    return {**result, "dependencies": dependencies}


@_guarded("exposure")
def read_exposure(doc: dict) -> dict:
    """Read an exposure contract file: journeys with criticality, and journey-to-dependency links."""
    r = _Reader("exposure")
    r.obj(doc, "$")
    if "inventory" in doc and "links" not in doc:
        raise ChaosError(
            "exposure: this is a synthesis document; pass the exposure contract exposure.json, "
            "not synthesis.exposure.json"
        )
    result = r.header(doc)
    source = r.enum(r.required(doc, "journey_source", "$"), JOURNEY_SOURCES, "$.journey_source")
    journeys, ids = [], set()
    for i, raw in enumerate(r.arr(r.required(doc, "journeys", "$"), "$.journeys")):
        path = f"$.journeys[{i}]"
        raw = r.obj(raw, path)
        journey_id = r.string(r.required(raw, "id", path), f"{path}.id", nonempty=True)
        if journey_id in ids:
            raise r.fail(f"{path}.id", f"duplicate journey id {_ident(journey_id)}")
        ids.add(journey_id)
        journeys.append(
            {
                "id": journey_id,
                "name": r.string(r.required(raw, "name", path), f"{path}.name"),
                "business_criticality": r.enum(
                    r.required(raw, "business_criticality", path), CRITICALITIES, f"{path}.business_criticality"
                ),
            }
        )
    links, pairs = [], set()
    for i, raw in enumerate(r.arr(r.required(doc, "links", "$"), "$.links")):
        path = f"$.links[{i}]"
        raw = r.obj(raw, path)
        journey_id = r.string(r.required(raw, "journey_id", path), f"{path}.journey_id", nonempty=True)
        dep_id = r.string(r.required(raw, "dependency_id", path), f"{path}.dependency_id", nonempty=True)
        status = r.enum(r.required(raw, "status", path), LINK_STATUSES, f"{path}.status")
        if journey_id not in ids:
            raise r.fail(f"{path}.journey_id", f"link names unknown journey {_ident(journey_id)}")
        if (journey_id, dep_id) in pairs:
            raise r.fail(path, f"duplicate link for journey {_ident(journey_id)} and dependency {_ident(dep_id)}")
        pairs.add((journey_id, dep_id))
        links.append({"journey_id": journey_id, "dependency_id": dep_id, "status": status})
    return {**result, "journey_source": source, "journeys": journeys, "links": links}


@_guarded("profile")
def read_profile(doc: dict) -> dict:
    """Read an environment profile file into the contract's environment_profile object."""
    r = _Reader("profile")
    r.obj(doc, "$")
    for key in doc:
        if key not in _PROFILE_KEYS:
            raise r.fail("$", f"unknown key {_ident(key)}")
    scalars = {}
    for key in ("name", "cloud"):
        value = doc.get(key)
        scalars[key] = None if value is None else r.string(value, f"$.{key}")
    addressing = []
    for i, raw in enumerate(r.arr(doc.get("addressing", []), "$.addressing")):
        path = f"$.addressing[{i}]"
        raw = r.obj(raw, path)
        for key in raw:
            if key not in ("name", "value"):
                raise r.fail(path, f"unknown key {_ident(key)}")
        addressing.append(
            {
                "name": r.string(r.required(raw, "name", path), f"{path}.name"),
                "value": r.string(r.required(raw, "value", path), f"{path}.value"),
            }
        )
    do_not_touch = []
    for i, raw in enumerate(r.arr(doc.get("do_not_touch", []), "$.do_not_touch")):
        path = f"$.do_not_touch[{i}]"
        raw = r.obj(raw, path)
        for key in raw:
            if key not in ("resource", "reason"):
                raise r.fail(path, f"unknown key {_ident(key)}")
        reason = raw.get("reason")
        do_not_touch.append(
            {
                "resource": r.string(r.required(raw, "resource", path), f"{path}.resource"),
                "reason": None if reason is None else r.string(reason, f"{path}.reason"),
            }
        )
    return {"supplied": True, **scalars, "addressing": addressing, "do_not_touch": do_not_touch}


def _same_ref(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return a["commit"] == b["commit"]


def require_same_analysis(
    resilience: dict,
    synthesis: dict,
    exposure: dict | None,
    *,
    synthesis_sha256: str,
    resilience_file: Path,
    synthesis_file: Path,
) -> None:
    """The inputs must describe one analysis: same target and ref (or both the working tree), and the synthesis
    file whose bytes resilience recorded."""
    others = [("synthesis", synthesis)]
    if exposure is not None:
        others.append(("exposure", exposure))
    for name, other in others:
        if resilience["target"] != other["target"]:
            raise ChaosError(
                f"inputs: target differs: resilience {_ident(resilience['target'])} vs {name} {_ident(other['target'])}"
            )
        if not _same_ref(resilience["ref"], other["ref"]):
            raise ChaosError(
                f"inputs: ref differs: resilience {_ref_text(resilience['ref'])} vs {name} {_ref_text(other['ref'])}"
            )
    if resilience["synthesis_sha256"] != synthesis_sha256:
        raise ChaosError(
            f"inputs: synthesis differs: {resilience_file} was built from a synthesis file whose SHA-256 is "
            f"{resilience['synthesis_sha256']}, but {synthesis_file} has {synthesis_sha256}; pass the synthesis.json "
            "that discover:resilience analyzed, or re-run discover:resilience on this one"
        )


def _ref_text(ref: dict | None) -> str:
    return "the working tree" if ref is None else f"commit {_ident(ref['commit'])}"
