"""Failure-mode table: the one source of the resilience vocabulary."""

import json
from pathlib import Path

MODES_PATH = Path(__file__).resolve().parents[2] / "references" / "failure-modes.json"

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
SCAN_KINDS = {
    "resilience_calls": ("timeout", "deadline", "retry", "circuit-breaker"),
    "instrumentation_calls": ("metric", "log"),
    "fallback_calls": ("fallback",),
    "alarm_defs": ("alarm",),
    "health_checks": ("health_check",),
}
CONDITION_KINDS = ("presence", "bound", "upstream_health")
CATEGORIES = ("config", "network", "platform", "security", "service")
PLATFORM_KINDS = ("cpu", "memory", "disk", "gpu", "arch", "os", "runtime-version", "cloud-service")


def _check(mode, label, values, allowed):
    for v in values:
        if v not in allowed:
            raise ValueError(f"mode {mode!r}: unknown {label} {v!r}")


def _strings(mode, key, value):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"mode {mode!r}: {key!r} must be a list of strings")


def _check_row(m, index):
    if not isinstance(m, dict):
        raise ValueError(f"mode table: modes[{index}] is not an object")
    name = m.get("mode")
    if not isinstance(name, str) or not name:
        raise ValueError(f"mode table: modes[{index}] has no 'mode' name")
    for key in ("categories", "condition_kinds", "floor_kinds", "baseline", "observation"):
        if key not in m:
            raise ValueError(f"mode {name!r}: missing {key!r}")
    for key in ("categories", "condition_kinds", "floor_kinds"):
        _strings(name, key, m[key])
    for key in ("baseline", "observation"):
        if not isinstance(m[key], str) or not m[key]:
            raise ValueError(f"mode {name!r}: {key!r} must be a non-empty string")
    _check(name, "category", m["categories"], CATEGORIES)
    _check(name, "condition kind", m["condition_kinds"], CONDITION_KINDS)
    _check(name, "floor kind", m["floor_kinds"], {k for kinds in SCAN_KINDS.values() for k in kinds})
    if "details_kinds" in m:
        _strings(name, "details_kinds", m["details_kinds"])
        if not m["details_kinds"]:
            raise ValueError(f"mode {name!r}: 'details_kinds' must not be empty; omit the key instead")
        if "platform" not in m["categories"]:
            raise ValueError(f"mode {name!r}: details_kinds applies only to a platform mode")
        _check(name, "details kind", m["details_kinds"], PLATFORM_KINDS)
    return name


def load_modes(path: Path = MODES_PATH) -> list[dict]:
    """Load and validate the mode table; raise ValueError naming the bad mode."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("mode table: expected an object")
    if not isinstance(data.get("modes"), list):
        raise ValueError("mode table: 'modes' must be a list")
    seen = set()
    for index, m in enumerate(data["modes"]):
        name = _check_row(m, index)
        if name in seen:
            raise ValueError(f"mode {name!r}: duplicate mode")
        seen.add(name)
    return data["modes"]


def applicable_modes(modes: list[dict], category: str, details: dict) -> list[dict]:
    """Modes that apply to a dependency of this category, in table order."""
    if category == "package":
        return []
    if category not in CATEGORIES:
        raise ValueError(f"unknown category {category!r}")
    out = []
    for m in modes:
        if category not in m["categories"]:
            continue
        kinds = m.get("details_kinds")
        if kinds is not None and (details or {}).get("kind") not in kinds:
            continue
        out.append(m)
    return out
