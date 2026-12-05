"""Destination rules and the atomic write for the report CLI."""

import os
import secrets
from pathlib import Path

from .inputs import ReportInputError


def resolve_destination(output: Path, input_paths: list[Path]) -> Path:
    """Resolve caller paths and reject unsafe destinations without changing files."""
    output = output.expanduser()
    if output.suffix.lower() not in {".html", ".htm"}:
        raise ReportInputError(f"{output}: output must have an .html or .htm suffix")
    resolved = output.resolve()
    if not resolved.parent.is_dir():
        raise ReportInputError(f"{output}: output parent directory must already exist")
    if resolved.exists() and not resolved.is_file():
        raise ReportInputError(f"{output}: output must be a regular file")
    for path in input_paths:
        source = path.expanduser().resolve()
        if resolved == source or (resolved.exists() and source.exists() and resolved.samefile(source)):
            raise ReportInputError(f"{output}: output collides with input {path}")
    return resolved


def write_report(output: Path, html: str, input_paths: list[Path]) -> None:
    """Atomically replace the requested report, preserving inputs and the old output. Mode follows the umask."""
    output = resolve_destination(output, input_paths)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    created = False
    try:
        # os.open applies the process umask to 0o666; tempfile would force 0o600.
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        created = True
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(html)
        os.replace(temporary, output)
    finally:
        if created:
            temporary.unlink(missing_ok=True)
