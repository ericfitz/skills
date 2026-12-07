"""CLI plumbing: JSON-only errors and hostile-input-safe JSON reads."""

import argparse
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path

import runfiles


class ChaosError(ValueError):
    """A failure the CLI reports as {"error": ...} with exit 2."""


class JsonErrorParser(argparse.ArgumentParser):
    """Usage errors become one {"error": "usage: ..."} JSON line on stderr, exit 2."""

    def error(self, message):
        _emit_error(f"usage: {message}")
        sys.exit(2)


def _emit_error(message: str) -> None:
    sys.stderr.write(json.dumps({"error": message}) + "\n")


def _reject_constant(name: str) -> object:
    raise ValueError(f"non-finite number {name} is not allowed")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number {text} is not allowed")
    return value


def read_json_object(path: Path, label: str) -> dict:
    """Parse a JSON file whose top level must be an object; ChaosError otherwise."""
    prefix = f"{label}: {path}: "
    try:
        raw = runfiles.read_regular_text(path)  # one descriptor: checked as a regular file, then read
        document = json.loads(
            raw,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except runfiles.NotRegularFile as exc:
        if path.is_symlink():
            raise ChaosError(
                f"{label}: {path} is a symbolic link; the run reads only regular files: point it at the file itself"
            ) from exc
        raise ChaosError(f"{prefix}not a regular file") from exc
    except OSError as exc:
        raise ChaosError(f"{prefix}cannot be read ({exc})") from exc
    except UnicodeDecodeError as exc:
        raise ChaosError(f"{prefix}not valid UTF-8 ({exc.reason})") from exc
    except json.JSONDecodeError as exc:
        raise ChaosError(f"{prefix}not valid JSON ({exc})") from exc
    except RecursionError as exc:
        raise ChaosError(f"{prefix}JSON nesting is too deep") from exc
    except ValueError as exc:  # integer too large to parse, or a non-finite number
        raise ChaosError(f"{prefix}JSON cannot be parsed ({str(exc)[:80]})") from exc
    if not isinstance(document, dict):
        raise ChaosError(f"{prefix}top level must be a JSON object, got {type(document).__name__}")
    return document


def run_guarded(main: Callable[[list[str] | None], int], argv: list[str] | None = None) -> int:
    """Run main; every failure becomes one JSON error line and exit status 2."""
    try:
        return main(argv)
    except (ChaosError, runfiles.RunFilesError) as exc:
        _emit_error(str(exc))
    except UnicodeEncodeError as exc:  # a lone surrogate in a plan string, met outside the guarded file write
        _emit_error(f"a value holds a character that cannot be encoded as UTF-8 ({exc.reason})")
    except Exception as exc:
        _emit_error(f"internal error: {type(exc).__name__}: {str(exc)[:200]}")
    return 2
