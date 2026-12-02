"""Destination rules and the atomic write shared by every HTML report CLI."""

import os
import tempfile
from pathlib import Path

from reportlib.inputs import ReportInputError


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
    """Atomically replace the requested report, preserving inputs and old output."""
    output = resolve_destination(output, input_paths)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, prefix=f".{output.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(html)
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
