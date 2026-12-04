"""Read the journey set: the confirmed docs/journeys.md block, else a discover:journeys contract."""

from __future__ import annotations

import json
import re
from pathlib import Path

import contractrefs

CRITICALITIES = ("critical", "high", "medium", "low")
CONFIRMED_DOC = "docs/journeys.md"
_FENCE = re.compile(r"^\s*```\s*([A-Za-z0-9_-]*)\s*$")


class JourneyInputError(ValueError):
    """The journey input is missing or malformed. Never recovered by falling back to another source."""


def _loads(text: str, label: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise JourneyInputError(f"{label}: not valid JSON ({exc})") from exc
    except (RecursionError, ValueError) as exc:
        raise JourneyInputError(f"{label}: JSON cannot be parsed ({type(exc).__name__}: {str(exc)[:80]})") from exc


def _last_json_block(text: str, label: str) -> object:
    """Parse the last fenced json block. An unterminated or empty last block is an error, never skipped."""
    blocks: list[tuple[list[str], bool]] = []  # (lines, closed) of each json block
    current: list[str] | None = None
    is_json = False
    for line in text.splitlines():
        m = _FENCE.match(line)
        if current is None:
            if m and m.group(1):
                current, is_json = [], m.group(1) == "json"
        elif m and not m.group(1):
            if is_json:
                blocks.append((current, True))
            current = None
        else:
            current.append(line)
    if current is not None and is_json:
        blocks.append((current, False))
    if not blocks:
        raise JourneyInputError(f"{label}: no fenced json block found; the confirmed journey set must end with one")
    lines, closed = blocks[-1]
    if not closed:
        raise JourneyInputError(
            f"{label}: the last json block is unterminated (no closing fence); file may be truncated"
        )
    body = "\n".join(lines)
    if not body.strip():
        raise JourneyInputError(f"{label}: the last json block is empty")
    return _loads(body, f"{label}: the last json block")


def _journeys(doc: object, label: str) -> list[dict]:
    if not isinstance(doc, dict) or not isinstance(doc.get("candidates"), list):
        raise JourneyInputError(f"{label}: expected an object with a 'candidates' list")
    out: list[dict] = []
    seen: set[str] = set()
    for i, entry in enumerate(doc["candidates"]):
        where = f"{label}: candidates[{i}]"
        if not isinstance(entry, dict):
            raise JourneyInputError(f"{where} is not an object")
        for key in ("id", "name", "entry_point"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise JourneyInputError(f"{where}: '{key}' must be a non-empty string")
        if entry.get("business_criticality") not in CRITICALITIES:
            raise JourneyInputError(
                f"{where}: business_criticality {entry.get('business_criticality')!r} "
                f"is not one of {list(CRITICALITIES)}"
            )
        evidence = entry.get("evidence", [])
        if not isinstance(evidence, list) or not all(isinstance(e, str) for e in evidence):
            raise JourneyInputError(f"{where}: 'evidence' must be a list of strings")
        if entry["id"] in seen:
            raise JourneyInputError(f"{label}: duplicate journey id {entry['id']!r}")
        seen.add(entry["id"])
        if contractrefs.is_trimmed(entry):
            continue
        out.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "business_criticality": entry["business_criticality"],
                "entry_point": entry["entry_point"],
                "evidence": list(evidence),
            }
        )
    errors = contractrefs.journey_errors(doc)
    if errors:
        more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
        raise JourneyInputError(f"{label}: {errors[0]}{more}")
    if doc["candidates"] and not out:
        raise JourneyInputError(f"{label}: every journey is trimmed; nothing is left to resolve exposure for")
    return sorted(out, key=lambda j: j["id"])


def load_journeys(root: Path, candidates_path: Path | None) -> tuple[str, list[dict]]:
    """Return ("confirmed" | "candidate", journeys ordered by id)."""
    confirmed = Path(root) / CONFIRMED_DOC
    if confirmed.exists():
        if not confirmed.is_file():
            raise JourneyInputError(f"{CONFIRMED_DOC}: exists but is not a regular file")
        try:
            text = confirmed.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise JourneyInputError(f"{CONFIRMED_DOC}: cannot be read ({exc})") from exc
        return "confirmed", _journeys(_last_json_block(text, CONFIRMED_DOC), CONFIRMED_DOC)
    if candidates_path is None:
        raise JourneyInputError(
            f"no {CONFIRMED_DOC} under {root} and no --journeys file given; "
            "run discover:journeys first or pass its output"
        )
    label = str(candidates_path)
    try:
        raw = Path(candidates_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise JourneyInputError(f"{label}: cannot be read ({exc})") from exc
    doc = _loads(raw, label)
    return "candidate", _journeys(doc, label)
