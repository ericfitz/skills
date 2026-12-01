"""CLI plumbing: JSON-only errors, hostile-input-safe JSON reads, exclusive atomic writes."""

import argparse
import json
import os
import secrets
import sys
from collections.abc import Callable
from pathlib import Path


class ChaosError(ValueError):
    """A failure the CLI reports as {"error": ...} with exit 2."""


class JsonErrorParser(argparse.ArgumentParser):
    """Usage errors become one {"error": "usage: ..."} JSON line on stderr, exit 2."""

    def error(self, message):
        _emit_error(f"usage: {message}")
        sys.exit(2)


def _emit_error(message: str) -> None:
    sys.stderr.write(json.dumps({"error": message}) + "\n")


def read_json_object(path: Path, label: str) -> dict:
    """Parse a JSON file whose top level must be an object; ChaosError otherwise."""
    prefix = f"{label}: {path}: "
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ChaosError(f"{prefix}cannot be read ({exc})") from exc
    except UnicodeDecodeError as exc:
        raise ChaosError(f"{prefix}not valid UTF-8 ({exc.reason})") from exc
    except json.JSONDecodeError as exc:
        raise ChaosError(f"{prefix}not valid JSON ({exc})") from exc
    except RecursionError as exc:
        raise ChaosError(f"{prefix}JSON nesting is too deep") from exc
    except ValueError as exc:  # integer too large to parse
        raise ChaosError(f"{prefix}JSON cannot be parsed ({str(exc)[:80]})") from exc
    if not isinstance(document, dict):
        raise ChaosError(f"{prefix}top level must be a JSON object, got {type(document).__name__}")
    return document


def destination(out: Path, *, suffixes: tuple[str, ...], target: str, inputs: list[Path]) -> Path:
    """Validate an output path and return it resolved."""
    out = Path(out)
    if out.suffix not in suffixes:
        raise ChaosError(f"{out}: output must end in {' or '.join(suffixes)}")
    resolved = out.resolve()
    if not resolved.parent.is_dir():
        raise ChaosError(f"{out}: parent directory does not exist")
    if resolved.is_dir():
        raise ChaosError(f"{out}: is a directory")
    for item in inputs:
        if Path(item).resolve() == resolved:
            raise ChaosError(f"{out}: output would overwrite input {item}")
    target_path = Path(target)
    if not target_path.is_absolute():
        raise ChaosError(f"target must be an absolute path, got {target!r}")
    if resolved.is_relative_to(target_path.resolve()):
        raise ChaosError(f"{out}: output is inside the target repository {target}; write it elsewhere")
    return resolved


def write_text_exclusive(path: Path, text: str, *, force: bool) -> None:
    """Write via a same-directory temp file; refuse to replace an existing file unless force."""
    path = Path(path)
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    try:
        with open(tmp, "x", encoding="utf-8") as handle:
            handle.write(text)
        if force:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
            except FileExistsError as exc:
                raise ChaosError(f"{path}: exists; pass --force to replace it") from exc
    finally:
        tmp.unlink(missing_ok=True)


def run_guarded(main: Callable[[list[str] | None], int], argv: list[str] | None = None) -> int:
    """Run main; every failure becomes one JSON error line and exit status 2."""
    try:
        return main(argv)
    except ChaosError as exc:
        _emit_error(str(exc))
    except Exception as exc:
        _emit_error(f"internal error: {type(exc).__name__}: {str(exc)[:200]}")
    return 2
