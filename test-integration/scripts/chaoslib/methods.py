"""Load and query the failure-injection method table (references/injection-methods.json)."""

import json
from pathlib import Path

TABLE_PATH = Path(__file__).resolve().parents[2] / "references" / "injection-methods.json"

_TOP_KEYS = {"classes", "modes"}
_CLASS_FIELDS = {"description": str, "reversible": bool, "restore": str}


def _fail(path: Path, message: str) -> ValueError:
    return ValueError(f"{path}: {message}")


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def load_methods(path: Path = TABLE_PATH) -> dict:
    """Return the validated table; raise ValueError naming the offender otherwise."""
    try:
        path = Path(path)
        table = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    except (OSError, ValueError, RecursionError, TypeError) as exc:
        raise _fail(path, f"cannot read injection-method table: {exc}") from exc
    if not isinstance(table, dict):
        raise _fail(path, "top level must be an object")
    unknown = sorted(set(table) - _TOP_KEYS)
    if unknown:
        raise _fail(path, f"unknown top-level key {unknown[0]!r}")
    for key in sorted(_TOP_KEYS):
        if not isinstance(table.get(key), dict) or not table[key]:
            raise _fail(path, f"{key!r} must be a non-empty object")
    classes, modes = table["classes"], table["modes"]
    for name, entry in classes.items():
        if not name.strip():
            raise _fail(path, "a class id is empty")
        if not isinstance(entry, dict):
            raise _fail(path, f"class {name!r} must be an object")
        for field, kind in _CLASS_FIELDS.items():
            if field not in entry:
                raise _fail(path, f"class {name!r} is missing {field!r}")
            if not isinstance(entry[field], kind):
                raise _fail(path, f"class {name!r} field {field!r} must be {kind.__name__}")
            if kind is str and not entry[field].strip():
                raise _fail(path, f"class {name!r} field {field!r} is empty")
        extra = sorted(set(entry) - set(_CLASS_FIELDS))
        if extra:
            raise _fail(path, f"class {name!r} has unknown field {extra[0]!r}")
    used: set[str] = set()
    for mode, names in modes.items():
        if not mode.strip():
            raise _fail(path, "a mode id is empty")
        if not isinstance(names, list) or not names:
            raise _fail(path, f"mode {mode!r} must be a non-empty list of class ids")
        seen: set[str] = set()
        for name in names:
            if not isinstance(name, str) or name not in classes:
                raise _fail(path, f"mode {mode!r} names unknown class {name!r}")
            if name in seen:
                raise _fail(path, f"mode {mode!r} lists class {name!r} twice")
            seen.add(name)
        used |= seen
    unused = sorted(set(classes) - used)
    if unused:
        raise _fail(path, f"class {unused[0]!r} is not used by any mode")
    return {"classes": classes, "modes": modes}


def methods_for(table: dict, mode: str) -> list[dict] | None:
    """Methods for a mode, reversible first, table order otherwise; None when absent."""
    if not isinstance(mode, str):
        raise ValueError(f"mode must be a string, got {type(mode).__name__}")
    names = table["modes"].get(mode)
    if names is None:
        return None
    rows = [{"class": name, **table["classes"][name]} for name in names]
    return sorted(rows, key=lambda row: not row["reversible"])
