"""Read the journey set: the person-confirmed docs/journeys.md block when it exists, else the run's journeys.json."""

from __future__ import annotations

import json
import re

import contractrefs
import runfiles

CRITICALITIES = ("critical", "high", "medium", "low")
CONFIRMED_DOC = "docs/journeys.md"
SEALED_KEY = "journeys.json"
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


def load_journeys(run: runfiles.Run) -> tuple[str, list[dict]]:
    """Return ("confirmed" | "candidate", journeys by id).

    A person-confirmed ``docs/journeys.md`` under the scan root wins over the run's sealed ``journeys.json``: it holds
    the user's trims and edits. Otherwise the run's sealed candidates are read; with neither, the caller is told to
    run discover:journeys in this run.
    """
    confirmed = run.scan_root / CONFIRMED_DOC
    try:
        text = runfiles.read_regular_text(confirmed)  # one descriptor: checked as a regular file, then read
    except (FileNotFoundError, NotADirectoryError):
        text = None
    except runfiles.NotRegularFile as exc:
        if confirmed.is_symlink():
            raise JourneyInputError(
                f"{CONFIRMED_DOC} is a symbolic link; the run reads only regular files: point it at the file itself"
            ) from exc
        raise JourneyInputError(f"{CONFIRMED_DOC}: exists but is not a regular file") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise JourneyInputError(f"{CONFIRMED_DOC}: cannot be read ({exc})") from exc
    if text is not None:
        return "confirmed", _journeys(_last_json_block(text, CONFIRMED_DOC), CONFIRMED_DOC)
    if not runfiles.sealed_path(run, SEALED_KEY).exists():
        raise JourneyInputError(
            f"run {run.run_id} has no sealed {SEALED_KEY} and there is no {CONFIRMED_DOC} under {run.scan_root}; "
            "run discover:journeys in this run first"
        )
    try:
        doc = runfiles.read_json(run, SEALED_KEY)
    except runfiles.RunFilesError as exc:
        raise JourneyInputError(str(exc)) from exc
    return "candidate", _journeys(doc, SEALED_KEY)
