"""Shared assertion for CLIs that report failures as one JSON object on stderr."""

import json


def last_error(text, *, only=False):
    """The last non-empty stderr line must be a JSON object with an "error" key; return that object.

    only: stderr must hold nothing but that one line (no usage text, warning or traceback before it).
    """
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines, "stderr is empty"
    if only:
        assert len(lines) == 1, f"expected one stderr line, got {len(lines)}: {lines}"
    parsed = json.loads(lines[-1])
    assert isinstance(parsed, dict) and "error" in parsed, lines[-1]
    return parsed
