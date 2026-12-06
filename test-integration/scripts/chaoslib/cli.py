"""CLI plumbing: JSON-only errors, hostile-input-safe JSON reads, exclusive atomic writes."""

import argparse
import errno
import hashlib
import json
import math
import os
import secrets
import stat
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


def _reject_constant(name: str) -> object:
    raise ValueError(f"non-finite number {name} is not allowed")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number {text} is not allowed")
    return value


def read_json_object(path: Path, label: str) -> dict:
    """Parse a JSON file whose top level must be an object; ChaosError otherwise."""
    return read_json_object_with_sha256(path, label)[0]


def read_json_object_with_sha256(path: Path, label: str) -> tuple[dict, str]:
    """read_json_object, plus the SHA-256 (lowercase hex) of the raw bytes that were parsed."""
    prefix = f"{label}: {path}: "
    try:
        regular = stat.S_ISREG(os.stat(path).st_mode)
    except (OSError, ValueError) as exc:
        raise ChaosError(f"{prefix}cannot be read ({exc})") from exc
    if not regular:  # a FIFO would block the open forever
        raise ChaosError(f"{prefix}not a regular file")
    try:
        raw = Path(path).read_bytes()
        document = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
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
    return document, hashlib.sha256(raw).hexdigest()


def destination(out: Path, *, suffixes: tuple[str, ...], target: str, inputs: list[Path]) -> Path:
    """Validate an output path and return it resolved."""
    out = Path(out)
    if out.suffix not in suffixes:
        raise ChaosError(f"{out}: output must end in {' or '.join(suffixes)}")
    target_path = Path(target)
    if not target_path.is_absolute():
        raise ChaosError(f"target must be an absolute path, got {target!r}")
    try:
        resolved = out.resolve()
        target_resolved = target_path.resolve()
        if resolved.suffix not in suffixes:
            raise ChaosError(f"{out}: resolves to {resolved}, which must end in {' or '.join(suffixes)}")
        if not resolved.parent.is_dir():
            raise ChaosError(f"{out}: parent directory does not exist")
        if resolved.is_dir():
            raise ChaosError(f"{out}: is a directory")
        for item in inputs:
            same = Path(item).resolve() == resolved
            if not same and resolved.exists() and Path(item).exists():
                same = os.path.samefile(item, resolved)  # case-insensitive filesystems and hard links
            if same:
                raise ChaosError(f"{out}: output would overwrite input {item}")
        inside = resolved.is_relative_to(target_resolved)
        if not inside and target_resolved.exists():
            # A case-insensitive or normalizing filesystem defeats the string test: ask the filesystem.
            for ancestor in (resolved, *resolved.parents):
                if ancestor.exists() and os.path.samefile(ancestor, target_resolved):
                    inside = True
                    break
    except ChaosError:
        raise
    except ValueError as exc:
        raise ChaosError(f"{out}: path contains an invalid character such as NUL ({exc})") from exc
    if inside:
        raise ChaosError(f"{out}: output is inside the target repository {target}; write it elsewhere")
    return resolved


_NO_HARD_LINKS = (errno.EPERM, errno.ENOTSUP, errno.EXDEV)


def _exists_error(path: Path) -> ChaosError:
    return ChaosError(f"{path}: exists; pass --force to replace it")


def _create_exclusive(path: Path, text: str) -> None:
    """O_CREAT|O_EXCL fallback for filesystems without hard links; removes its own partial file."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError as exc:
        raise _exists_error(path) from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def write_text_exclusive(path: Path, text: str, *, force: bool) -> None:
    """Write via a same-directory temp file; refuse to replace an existing file unless force."""
    path = Path(path)
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    try:
        with open(tmp, "x", encoding="utf-8", newline="") as handle:
            handle.write(text)
        if force:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
            except FileExistsError as exc:
                raise _exists_error(path) from exc
            except OSError as exc:
                if exc.errno not in _NO_HARD_LINKS:
                    raise
                _create_exclusive(path, text)
    except UnicodeEncodeError as exc:
        raise ChaosError(f"{path}: the text holds a character that cannot be written as UTF-8 ({exc.reason})") from exc
    except OSError as exc:
        raise ChaosError(f"{path}: cannot write ({exc.strerror or exc})") from exc
    finally:
        tmp.unlink(missing_ok=True)


def run_guarded(main: Callable[[list[str] | None], int], argv: list[str] | None = None) -> int:
    """Run main; every failure becomes one JSON error line and exit status 2."""
    try:
        return main(argv)
    except ChaosError as exc:
        _emit_error(str(exc))
    except UnicodeEncodeError as exc:  # a lone surrogate in a plan string, met outside the guarded file write
        _emit_error(f"a value holds a character that cannot be encoded as UTF-8 ({exc.reason})")
    except Exception as exc:
        _emit_error(f"internal error: {type(exc).__name__}: {str(exc)[:200]}")
    return 2
