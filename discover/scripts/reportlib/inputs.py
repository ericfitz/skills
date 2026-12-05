"""Read approved saved artifacts without following their source references."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


class ReportInputError(ValueError):
    """An explicitly supplied artifact is unavailable or invalid."""


@dataclass
class Artifact:
    name: str
    path: Path
    sha256: str
    media_type: str
    text: str
    data: object | None


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"nonstandard numeric constant {value!r}")


def read_artifact(path: Path, media_type: str) -> Artifact:
    try:
        resolved = path.resolve()
        raw = resolved.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise ReportInputError(f"{path}: cannot read input: {exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ReportInputError(f"{path}: invalid UTF-8: {exc}") from exc
    data = None
    if media_type == "application/json":
        try:
            data = json.loads(text, parse_constant=_reject_json_constant)
        except (ValueError, RecursionError) as exc:
            raise ReportInputError(f"{path}: invalid JSON: {exc}") from exc
    return Artifact(path.name, resolved, hashlib.sha256(raw).hexdigest(), media_type, text, data)
