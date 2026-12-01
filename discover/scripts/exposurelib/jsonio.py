"""JSON files read and written by the exposure stages."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def read_json(path: Path) -> object:
    """Parse a JSON file. ValueError naming the path when it cannot be read or parsed."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: cannot be read ({exc})") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    except (RecursionError, ValueError) as exc:
        raise ValueError(f"{path}: JSON cannot be parsed ({type(exc).__name__}: {str(exc)[:80]})") from exc


def write_json_atomic(path: Path, document: object) -> None:
    """Write indent 2, sorted keys, trailing newline, via a temp file in the same directory and os.replace."""
    path = Path(path)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"  # serialize first: a failure leaves nothing behind
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
