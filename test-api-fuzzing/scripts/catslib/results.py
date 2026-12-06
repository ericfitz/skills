"""The results directory: name forms, run-argument vetting, companions and ``latest.db`` (#156).

A run's files carry the resolver's universal run id (``cats-results.<id>.db``). Databases written before that scheme
carry a timestamp-only id (``cats-results-<YYYYMMDDTHHMMSSZ>.db``) and stay readable, prunable and ``latest.db``
targets. The legacy pattern is declared here and nowhere else; the universal id is never declared in this plugin.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
from pathlib import Path

import runfiles

DB_KEY = "cats-results.db"
RAW_KEY = "cats-report.raw"  # a directory
REPORT_KEY = "cats-report.html"
LATEST = "latest.db"

_LEGACY_PATTERN = r"\d{8}T\d{6}Z"
_LEGACY_ID = re.compile(_LEGACY_PATTERN, re.ASCII)
_LEGACY_DB = re.compile(rf"cats-results-({_LEGACY_PATTERN})\.db", re.ASCII)


class ResultsError(Exception):
    """A results-directory failure; the message names the value and the remedy."""


def results_dir(repo_root: Path) -> Path:
    return runfiles.local_dir(repo_root, "cats/results")


def is_legacy_id(value: object) -> bool:
    return isinstance(value, str) and _LEGACY_ID.fullmatch(value) is not None


def check_run_arg(value: str | None) -> str:
    """``latest`` for None or ``latest``; else ``value`` if it is a run id of either form. Builds no path."""
    if value is None or value == "latest":
        return "latest"
    if runfiles.is_run_id(value) or is_legacy_id(value):
        return value
    raise ResultsError(
        f"--run {value!r} is not a run id like {runfiles.EXAMPLE_RUN_ID} (or an earlier 20260727T204514Z) or "
        "'latest'; nothing was read or written"
    )


def _checked(run_id: str) -> str:
    if check_run_arg(run_id) == "latest":
        raise ResultsError(f"{run_id!r} names no single run; give a run id")
    return run_id


def db_path(repo_root: Path, run_id: str) -> Path:
    _checked(run_id)
    if runfiles.is_run_id(run_id):
        return runfiles.project_path(repo_root, DB_KEY, run_id)
    return results_dir(repo_root) / f"cats-results-{run_id}.db"


def raw_dir(repo_root: Path, run_id: str) -> Path:
    _checked(run_id)
    if runfiles.is_run_id(run_id):
        return runfiles.project_path(repo_root, RAW_KEY, run_id)
    return results_dir(repo_root) / f"report-{run_id}"


def run_id_of(name: str) -> str | None:
    """The run id of a database file name in either form; None for every other name."""
    match = _LEGACY_DB.fullmatch(name)
    if match is not None:
        return match.group(1)
    key, run_id = runfiles.key_of(name)
    return run_id if key == DB_KEY else None


def companions(directory: Path, run_id: str) -> list[Path]:
    """The raw report and HTML report of one run, never a neighbor's (``report-<id>-annotated`` is nobody's)."""
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        if runfiles.is_run_id(run_id):
            key, entry_id = runfiles.key_of(entry.name)
            if entry_id == run_id and key in (RAW_KEY, REPORT_KEY):
                found.append(entry)
        elif entry.name == f"report-{run_id}" or (entry.name.startswith(f"report-{run_id}.") and entry.is_file()):
            found.append(entry)
    return sorted(found)


def point_latest(directory: Path, db: Path) -> None:
    """Atomically make ``latest.db`` a link whose text is ``db.name``, replacing a link, a dangling link or a file."""
    latest = directory / LATEST
    staged = directory / f".{LATEST}.{db.name}.{secrets.token_hex(4)}"
    os.symlink(db.name, staged)
    try:
        os.replace(staged, latest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staged)
        raise
