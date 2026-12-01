"""Read the journey set: the confirmed docs/journeys.md block, else a discover:journeys contract."""

from __future__ import annotations

import json
import re
from pathlib import Path

CRITICALITIES = ("critical", "high", "medium", "low")
CONFIRMED_DOC = "docs/journeys.md"
_BLOCK = re.compile(r"```json[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.DOTALL)


class JourneyInputError(ValueError):
    """The journey input is missing or malformed. Never recovered by falling back to another source."""


def _last_json_block(text: str, label: str) -> object:
    blocks = _BLOCK.findall(text)
    if not blocks:
        raise JourneyInputError(f"{label}: no fenced json block found; the confirmed journey set must end with one")
    try:
        return json.loads(blocks[-1])
    except json.JSONDecodeError as exc:
        raise JourneyInputError(f"{label}: the last json block is not valid JSON ({exc})") from exc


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
        out.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "business_criticality": entry["business_criticality"],
                "entry_point": entry["entry_point"],
                "evidence": list(evidence),
            }
        )
    return sorted(out, key=lambda j: j["id"])


def load_journeys(root: Path, candidates_path: Path | None) -> tuple[str, list[dict]]:
    """Return ("confirmed" | "candidate", journeys ordered by id)."""
    confirmed = Path(root) / CONFIRMED_DOC
    if confirmed.is_file():
        try:
            text = confirmed.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise JourneyInputError(f"{CONFIRMED_DOC}: cannot be read ({exc})") from exc
        return "confirmed", _journeys(_last_json_block(text, CONFIRMED_DOC), CONFIRMED_DOC)
    if candidates_path is None:
        raise JourneyInputError(
            f"no {CONFIRMED_DOC} under {root} and no --candidates file given; "
            "run discover:journeys first or pass its output"
        )
    label = str(candidates_path)
    try:
        doc = json.loads(Path(candidates_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise JourneyInputError(f"{label}: cannot be read ({exc})") from exc
    except json.JSONDecodeError as exc:
        raise JourneyInputError(f"{label}: not valid JSON ({exc})") from exc
    return "candidate", _journeys(doc, label)
