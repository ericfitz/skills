"""Builders for tests that need a run on disk (#156): open one, install sealed files, plant another run's file."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import runfiles
import runtables


def new_run(target, *, skill="discover:synthesize", ref=None) -> runfiles.Run:
    return runfiles.open_run(target, skill=skill, ref=ref)


def complete(key: str, partial: dict | None = None) -> dict:
    """``partial`` with the fields ``key``'s shape requires, blank. No list item and no id is made up."""
    return _complete(runtables.SHAPES[key], partial or {})


def _complete(shape: dict, value):
    if "properties" in shape and isinstance(value, dict):
        fields = shape["properties"]
        out = {name: _complete(fields[name], item) if name in fields else item for name, item in value.items()}
        for name in shape["required"]:
            if name not in out and name != "id" and not name.endswith("_id"):
                out[name] = _blank(fields[name])
        return out
    if "items" in shape and isinstance(value, list):
        return [_complete(shape["items"], item) for item in value]
    if "values" in shape and isinstance(value, dict):
        return {name: _complete(shape["values"], item) for name, item in value.items()}
    return value


def _blank(shape: dict):
    if shape.get("null"):
        return None
    if "enum" in shape:
        return shape["enum"][0]
    if "properties" in shape:
        return _complete(shape, {})
    return {"string": "", "integer": 0, "number": 0, "boolean": False, "array": [], "object": {}}[shape["type"]]


def without_nulls(value):
    """``value`` without its null fields: a stored document gives a nullable field it was not given as null."""
    if isinstance(value, dict):
        return {name: without_nulls(item) for name, item in value.items() if item is not None}
    return [without_nulls(item) for item in value] if isinstance(value, list) else value


def install(run: runfiles.Run, key: str, source: dict | Path) -> Path:
    """Write ``source`` (a document or a file to copy) as the sealed ``key`` of ``run``, stamped with the run's id.

    A stored document is completed with ``complete``.
    """
    if not isinstance(source, dict):
        text = Path(source).read_text(encoding="utf-8")
        if not key.endswith(".json"):
            return runfiles.write_text(run, key, text, force=True)
        source = json.loads(text)
    if key in runtables.SHAPES:
        source = complete(key, source)
    return runfiles.write_json(run, key, source, force=True)


def plant(run: runfiles.Run, key: str, document: dict | None) -> None:
    """Replace the stored document ``key`` of ``run`` with ``document`` as given, or delete it for None.

    No check of the resolver's runs. A key the run does not hold is stored first, so the database and the copy exist as
    after a real store; deleting removes the copy too, and only the root row, so nothing may write afterwards.
    """
    if key in runfiles.TABLE:
        copy = runfiles.sealed_path(run, key)
        if document is None:
            copy.unlink(missing_ok=True)
        elif not copy.exists():
            install(run, key, {})
    db = sqlite3.connect(str(runfiles.database_path(run)), isolation_level=None)
    try:
        if document is None:  # foreign keys are off in a connection that does not turn them on
            db.execute(f'DELETE FROM "{runtables._stem(key)}"')
        else:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN")
            runtables.load(db, key, document)
            db.execute("COMMIT")
    finally:
        db.close()


def foreign(run: runfiles.Run, other: runfiles.Run, key: str) -> Path:
    """Copy ``other``'s sealed ``key`` into ``run`` under ``run``'s name, content untouched."""
    destination = runfiles.sealed_path(run, key)
    if runfiles.is_stored(runfiles.TABLE[key]):
        plant(run, key, runfiles.read_json(other, key))
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runfiles.sealed_path(other, key), destination)
    return destination
