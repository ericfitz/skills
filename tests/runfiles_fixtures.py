"""Builders for tests that need a run on disk (#156): open one, install sealed files, plant another run's file."""

from __future__ import annotations

import json
import shutil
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


def foreign(run: runfiles.Run, other: runfiles.Run, key: str) -> Path:
    """Copy ``other``'s sealed ``key`` into ``run`` under ``run``'s name, content untouched."""
    destination = runfiles.sealed_path(run, key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runfiles.sealed_path(other, key), destination)
    return destination
