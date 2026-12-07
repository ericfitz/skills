"""Write a scratch file atomically: staged beside it, then renamed over the final name."""

from __future__ import annotations

import os
import uuid
from pathlib import Path


def write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so a reader sees the old file or the new one, never a partial one.

    The staged name is ``.<name>.<hex>``, which no scratch reader matches; it is removed when the write or the
    rename fails. A kill between the two leaves one inert staged file, which a rerun does not read.
    """
    staged = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    try:
        staged.write_text(text, encoding="utf-8")
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
