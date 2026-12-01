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


def _check(mode, label, values, allowed):
    for v in values:
        if v not in allowed:
            raise ValueError(f"mode {mode!r}: unknown {label} {v!r}")


def load_modes(path: Path = MODES_PATH) -> list[dict]:
    """Load and validate the mode table; raise ValueError naming the bad mode."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    floor_ok = {k for kinds in SCAN_KINDS.values() for k in kinds} | set(HANDLING_KINDS)
    seen = set()
    for m in data["modes"]:
        name = m.get("mode")
        if name in seen:
            raise ValueError(f"mode {name!r}: duplicate mode")
        seen.add(name)
        _check(name, "category", m["categories"], CATEGORIES)
        _check(name, "condition kind", m["condition_kinds"], CONDITION_KINDS)
        _check(name, "floor kind", m["floor_kinds"], floor_ok)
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
