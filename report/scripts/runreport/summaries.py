"""Check model-written summaries against the report model; bad entries are dropped and listed, never fatal."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import runfiles

from .model import Model, resolve_cite
from .schema import validate

SECTION_KEYS = (
    "overview",
    "personas",
    "journeys",
    "gaps",
    "stack",
    "dependencies",
    "resilience",
    "plans",
    "arazzo",
    "not-covered",
)
SUMMARY_KEYS = SECTION_KEYS[1:]

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "references" / "contracts" / "summaries.schema.json"


@dataclass
class Accepted:
    text: str
    cites: list[tuple[str, str]]


@dataclass
class Prose:
    status: str
    note: str | None = None
    headline: str | None = None
    lede: str | None = None
    sections: dict[str, Accepted] = field(default_factory=dict)
    journeys: dict[str, Accepted] = field(default_factory=dict)
    personas: dict[str, Accepted] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)


def _read(path: Path | None, text: str | bytes | None = None) -> tuple[object | None, list[str]]:
    """Parse and schema-validate a summaries file (or ``text``, already read): (data, errors)."""
    if text is None:
        try:
            text = runfiles.read_regular_text(path)
        except (OSError, UnicodeDecodeError) as exc:
            return None, [f"$: cannot read summaries: {exc}"]
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        return None, [f"$: invalid JSON: {exc}"]
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, [f"$: cannot read the summaries schema: {exc}"]
    errors = validate(data, schema, "$", base_dir=SCHEMA_PATH.parent)
    return (None if errors else data), errors


def schema_errors(path: Path, text: str | None = None) -> list[str]:
    """Read (unless ``text`` is given), parse and schema-validate; [] when valid."""
    return _read(path, text)[1]


def _entries(data: dict) -> list[tuple[str, str, str, list[str]]]:
    """Every {text, cites} entry in document order: (label, reference, text, cites)."""
    out = []
    for key, entry in data["sections"].items():
        out.append((f"section {key}", key, entry["text"], entry["cites"]))
    for group in ("journeys", "personas"):
        for key, entry in (data.get(group) or {}).items():
            out.append((f"{group} {key}", key, entry["text"], entry["cites"]))
    for i, finding in enumerate(data.get("findings") or []):
        out.append((f"finding {i + 1} {finding['title']!r}", str(i), finding["body"], finding["cites"]))
    return out


def unresolved_cites(path: Path, model: Model, text: str | None = None) -> list[str]:
    """Cites that do not resolve, in document order, de-duplicated. [] when the file is not valid."""
    data, errors = _read(path, text)
    if errors or not isinstance(data, dict):
        return []
    seen: dict[str, None] = {}
    for _, _, _, cites in _entries(data):
        for cite in cites:
            if resolve_cite(model, cite) is None:
                seen.setdefault(cite)
    return list(seen)


def load_summaries(text: str | bytes | None, model: Model) -> Prose:
    """The summaries in ``text``, the run's stored document; None when the run has none."""
    if text is None:
        return Prose("absent")
    data, errors = _read(None, text)
    if errors or not isinstance(data, dict):
        return Prose("malformed", note=errors[0] if errors else "$: not an object")
    prose = Prose("used", headline=data["headline"], lede=data["lede"])

    def accept(label: str, entry: dict, text: str) -> Accepted | None:
        resolved, bad = [], []
        for cite in entry["cites"]:
            target = resolve_cite(model, cite)
            (bad if target is None else resolved).append(target or cite)
        if bad:
            prose.replaced.append(f"{label}: unresolved cite {', '.join(map(str, bad))}")
            return None
        return Accepted(text, resolved)  # type: ignore[arg-type]

    for key, entry in data["sections"].items():
        accepted = accept(f"section {key}", entry, entry["text"])
        if accepted is not None:
            prose.sections[key] = accepted
    for group, known, target in (
        ("journeys", "journey", prose.journeys),
        ("personas", "persona", prose.personas),
    ):
        for key, entry in (data.get(group) or {}).items():
            if not model.exists(known, key):
                prose.replaced.append(f"{group} {key}: unknown id {known}:{key}")
                continue
            if group == "journeys" and key in model.trimmed:
                prose.replaced.append(f"journeys {key}: journey is trimmed; summaries are shown for kept journeys only")
                continue
            accepted = accept(f"{group} {key}", entry, entry["text"])
            if accepted is not None:
                target[key] = accepted
    for i, finding in enumerate(data.get("findings") or []):
        accepted = accept(f"finding {i + 1} {finding['title']!r}", finding, finding["body"])
        if accepted is not None:
            prose.findings.append({**finding, "cites": accepted.cites})
    return prose
