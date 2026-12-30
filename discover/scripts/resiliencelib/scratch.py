"""The one way a resilience script writes a file into the run's scratch directory."""

import json
import os
from collections.abc import Callable
from pathlib import Path

import runfiles


def write_scratch(run, name: str, build: Callable[[], object], indent: int | None = 2) -> Path:
    """Write what ``build`` returns as ``name``, replacing an earlier one; return its path.

    The earlier file is removed before ``build`` runs, so a failure leaves none to be mistaken for this one.
    """
    path = runfiles.scratch(run, "resilience") / name
    path.unlink(missing_ok=True)
    text = json.dumps(build(), indent=indent, sort_keys=True) + "\n"
    temporary = path.with_name(f".{name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
