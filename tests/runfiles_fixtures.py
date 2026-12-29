"""Builders for tests that need a run on disk (#156): open one, install sealed files, plant another run's file."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import runfiles


def new_run(target, *, skill="discover:synthesize", ref=None) -> runfiles.Run:
    return runfiles.open_run(target, skill=skill, ref=ref)


def install(run: runfiles.Run, key: str, source: dict | Path) -> Path:
    """Write ``source`` (a document or a file to copy) as the sealed ``key`` of ``run``, stamped with the run's id."""
    if isinstance(source, dict):
        return runfiles.write_json(run, key, source, force=True)
    source = Path(source)
    if key.endswith(".json"):
        return runfiles.write_json(run, key, json.loads(source.read_text(encoding="utf-8")), force=True)
    return runfiles.write_text(run, key, source.read_text(encoding="utf-8"), force=True)


def plant(run: runfiles.Run, key: str, text: str | bytes | None) -> None:
    """Replace the stored document ``key`` of ``run`` with ``text`` as given (bytes stay bytes), or delete it for None.

    A key the run does not hold is stored first, so the database and the copy exist as after a real store; deleting
    removes the copy too.
    """
    if key in runfiles.TABLE:
        copy = runfiles.sealed_path(run, key)
        if text is None:
            copy.unlink(missing_ok=True)
        elif not copy.exists():
            runfiles.write_json(run, key, {})
    db = sqlite3.connect(str(runfiles.database_path(run)))
    try:
        with db:
            if text is None:
                db.execute("DELETE FROM documents WHERE key = ?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO documents (key, body) VALUES (?, ?)", (key, text))
    finally:
        db.close()


def foreign(run: runfiles.Run, other: runfiles.Run, key: str) -> Path:
    """Copy ``other``'s sealed ``key`` into ``run`` under ``run``'s name, content untouched."""
    destination = runfiles.sealed_path(run, key)
    if runfiles.is_stored(runfiles.TABLE[key]):
        plant(run, key, runfiles.read_sealed_bytes(other, key).decode())
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runfiles.sealed_path(other, key), destination)
    return destination
