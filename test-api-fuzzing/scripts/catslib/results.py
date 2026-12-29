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
import sqlite3
import stat
import subprocess
from collections.abc import Sequence
from pathlib import Path

import runfiles

DB_KEY = "cats-results.db"
RAW_KEY = "cats-report.raw"  # a directory
REPORT_KEY = "cats-report.html"
MARKER_KEY = "cats-results.running"  # an empty file `execute` holds from start to return (#159)
LATEST = "latest.db"
CLASSIFYING_SUFFIX = ".classifying"  # an empty file beside a database while a non-dry `fp` classify writes it (#190)
SIDECAR_SUFFIXES = ("-wal", "-shm", CLASSIFYING_SUFFIX)  # files that belong to a database and go with it

_LEGACY_PATTERN = r"\d{8}T\d{6}Z"
_LEGACY_ID = re.compile(_LEGACY_PATTERN, re.ASCII)
_LEGACY_DB = re.compile(rf"cats-results-({_LEGACY_PATTERN})\.db", re.ASCII)
_LEGACY_RAW = re.compile(rf"report-({_LEGACY_PATTERN})", re.ASCII)  # the legacy form of ``raw_dir``
_LEGACY_HTML = re.compile(rf"report-({_LEGACY_PATTERN})\.html", re.ASCII)  # the legacy HTML report name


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


def _sealed(key: str, run_id: str) -> str:
    stem, ext = key.rsplit(".", 1)
    return f"{stem}.{run_id}.{ext}"


def mark_running(directory: Path, run_id: str) -> Path:
    """Create (or touch) the in-progress marker of run *run_id* in *directory* and return its path (#159).

    ``execute`` holds it until it returns, so ``may_be_running`` can tell a stamped run that is still working from
    one that is done. The caller removes it. The name comes from ``_sealed``, as the database's does. Only a
    universal run id is accepted: ``execute`` never makes a legacy one, and a legacy marker would carry a name that
    ``may_be_running`` and ``companions`` do not look for.
    """
    if is_legacy_id(_checked(run_id)):
        raise ResultsError(f"{run_id!r} is a legacy run id; only a new run is marked")
    marker = directory / _sealed(MARKER_KEY, run_id)
    touch_marker(marker)
    return marker


def touch_marker(marker: Path) -> None:
    """Create the empty file *marker*, or update the time of the one there (a crashed run's); no link is followed."""
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666)
        try:
            os.utime(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise ResultsError(f"{marker} cannot be written as a marker ({exc}); remove what is there") from exc


def marker_name(run_id: str) -> str:
    """The file name of the in-progress marker of run *run_id*, in the run's own name form (#159)."""
    _checked(run_id)
    if runfiles.is_run_id(run_id):
        return _sealed(MARKER_KEY, run_id)
    return f"cats-results-{run_id}.running"


def classifying_marker(db: Path) -> Path:
    """The marker a non-dry classify holds beside *db* while it writes (#190)."""
    return db.with_name(db.name + CLASSIFYING_SUFFIX)


def finished(db: Path) -> bool:
    """True only when *db* opens read-only as SQLite and ``run_meta.finished_at`` is set; anything else is False.

    Opened ``immutable=1`` so that looking never touches the ``-wal``/``-shm`` files: a plain read-only open rewrites a
    stale ``-shm``, and on a cleanly closed WAL database it creates fresh ``-wal``/``-shm`` files, which would make the
    run look recent to the next ``may_be_running``. A row still only in the WAL is invisible, which reads as
    unfinished, the safe side.
    """
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except (sqlite3.Error, OSError):
        return False
    try:
        row = conn.execute("SELECT finished_at FROM run_meta").fetchone()
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return row is not None and row[0] is not None


def read_only_uri(db: Path) -> str:
    """The URI every read-only open of a results database uses (#181): ``?mode=ro``, plus ``&immutable=1`` for a run
    known to be finished.

    A plain read-only open of a cleanly closed WAL database creates ``-wal``/``-shm`` files. ``immutable=1`` avoids that
    but cannot see a row still only in the WAL, so it is used only when all hold for the resolved file: its name is a
    run database's, no in-progress marker of that run sits beside it, and no classify marker (``classifying_marker``)
    sits beside it; no non-empty ``-wal`` sits beside it; and
    ``finished`` is true. Anything else, a missing file included, gets the plain ``mode=ro`` and the caller's
    ``sqlite3.connect`` reports the problem.

    A narrower race remains and is accepted (#190): a reader that is already open with ``immutable=1`` when a non-dry
    ``fp`` classify starts writing the same run is not protected: it can miss the change, read torn data, or raise
    ``database disk image is malformed``, because it ignores the WAL and locks. A reader that starts during or after
    the write sees the classify marker and opens plain ``mode=ro``. A marker left by a crashed classify only costs
    readers the immutable open until the next classify of that run removes it.
    """
    resolved = db.resolve()
    uri = f"{resolved.as_uri()}?mode=ro"
    run_id = run_id_of(resolved.name)
    if run_id is None:
        return uri
    if os.path.lexists(resolved.with_name(marker_name(run_id))) or os.path.lexists(classifying_marker(resolved)):
        return uri
    try:
        if os.lstat(resolved.with_name(resolved.name + "-wal")).st_size > 0:
            return uri
    except OSError:
        pass
    return f"{uri}&immutable=1" if finished(resolved) else uri


def open_read_write(db: Path) -> sqlite3.Connection:
    """The one read-write open of a results database (#215): a ``.local/`` can come with a cloned repository.

    Only an existing regular file is opened, never a link, and not one whose journal would have SQLite delete a file.
    """
    try:
        regular = stat.S_ISREG(os.lstat(db).st_mode)
    except OSError as exc:
        raise ResultsError(f"{db} cannot be opened ({exc})") from exc
    if not regular:
        raise ResultsError(f"{db} is not a regular file; remove it")
    runfiles.check_journal(db, str(db))  # before SQLite reads the database, which plays a journal back
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA trusted_schema = OFF")
    return conn


def new_database(db: Path) -> sqlite3.Connection:
    """A connection to an empty database at *db*; the file there, its journal and its WAL files are removed first."""
    try:
        for suffix in ("", "-journal", "-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        db.touch(mode=0o644, exist_ok=False)
    except OSError as exc:
        raise ResultsError(f"{db} cannot be made ({exc}); remove what is there") from exc
    return open_read_write(db)


def may_be_running(directory: Path, run_id: str, *, now: float, also: Sequence[Path] = ()) -> bool:
    """Whether run *run_id* in *directory* may still be in progress (#159).

    A finished database with no in-progress marker means no. Otherwise the run may be running when the newest change
    time among its database, that database's ``-wal`` and ``-shm`` files, its raw report directory, its marker
    (``mark_running``) and the *also* paths is less than ``runfiles.KEEP_SECONDS`` before *now*; an older or absent set
    means it crashed, and so does a marker left by a killed run once it ages out. A missing path is skipped.
    """
    _checked(run_id)
    if runfiles.is_run_id(run_id):
        db = directory / _sealed(DB_KEY, run_id)
        raw = directory / _sealed(RAW_KEY, run_id)
    else:
        db = directory / f"cats-results-{run_id}.db"
        raw = directory / f"report-{run_id}"
    marker = directory / marker_name(run_id)
    if finished(db) and not os.path.lexists(marker):
        return False
    newest = None
    for path in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm"), raw, marker, *also):
        try:
            changed = os.lstat(path).st_mtime
        except OSError:
            continue
        newest = changed if newest is None else max(newest, changed)
    return newest is not None and now - newest < runfiles.KEEP_SECONDS


def run_id_of(name: str) -> str | None:
    """The run id of a database file name in either form; None for every other name."""
    match = _LEGACY_DB.fullmatch(name)
    if match is not None:
        return match.group(1)
    key, run_id = runfiles.key_of(name)
    return run_id if key == DB_KEY else None


def raw_run_id_of(name: str) -> str | None:
    """The run id of a raw report directory name in either form; None for every other name.

    ``cats-report.<id>.raw`` or, for a legacy id, ``report-<id>`` exactly: ``report-<id>-annotated`` and the HTML
    report are nobody's raw report.
    """
    match = _LEGACY_RAW.fullmatch(name)
    if match is not None:
        return match.group(1)
    key, run_id = runfiles.key_of(name)
    return run_id if key == RAW_KEY else None


def legacy_html_run_id_of(name: str) -> str | None:
    """The run id of a legacy HTML report file name (``report-<id>.html``); None for every other name."""
    match = _LEGACY_HTML.fullmatch(name)
    return match.group(1) if match is not None else None


def companions(directory: Path, run_id: str) -> list[Path]:
    """The raw report, HTML report and in-progress marker of one run, never a neighbor's.

    ``report-<id>-annotated`` is nobody's.
    """
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        if runfiles.is_run_id(run_id):
            key, entry_id = runfiles.key_of(entry.name)
            if entry_id == run_id and key in (RAW_KEY, REPORT_KEY, MARKER_KEY):
                found.append(entry)
        elif entry.name in (f"report-{run_id}", f"cats-results-{run_id}.running") or (
            entry.name.startswith(f"report-{run_id}.") and entry.is_file()
        ):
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


def _bad_latest(why: str) -> ResultsError:
    return ResultsError(
        f"{LATEST} {why}. Run `cats_tool.py run` to fuzz and produce a complete run, or pass --run <id> "
        "(the ids are in the file names under .local/cats/results/)."
    )


def _latest_target(directory: Path) -> Path:
    """The database ``latest.db`` names: a link whose text is a bare database file name of this directory."""
    latest = directory / LATEST
    try:
        text = os.readlink(latest)
    except FileNotFoundError:
        raise _bad_latest(f"is missing from {directory} (no run has completed here)") from None
    except OSError:
        raise _bad_latest(f"in {directory} is not a link to a run database") from None
    if "/" in text or "\\" in text or run_id_of(text) is None:
        raise _bad_latest(f"in {directory} points at {text!r}, not at a run database of this directory")
    target = directory / text
    if target.is_symlink() or not target.is_file():
        raise _bad_latest(f"in {directory} points at {text!r}, which does not exist (or is not a regular file)")
    return target


def _check_run_meta(path: Path, run_id: str) -> None:
    """Refuse a database whose ``run_meta.run_id`` is not the id in its name. An unreadable one is the caller's."""
    try:
        conn = sqlite3.connect(read_only_uri(path), uri=True)
    except sqlite3.Error:
        return
    try:
        row = conn.execute("SELECT run_id FROM run_meta").fetchone()
    except sqlite3.Error:
        return
    finally:
        conn.close()
    if row is not None and row[0] != run_id:
        raise ResultsError(
            f"{path.name} is named for run {run_id} but its run_meta carries run_id {row[0]!r}; "
            "it was copied or renamed; name the run that wrote it"
        )


def tracked_in(directory: Path) -> str | None:
    """A file git tracks in *directory*, or the tracked link that is *directory*; else None (#215).

    Outside a repository nothing is tracked. Inside one, git not answering is an error.
    """
    link = runfiles.tracked_file(directory)
    real = directory.resolve()
    if link is not None or not any(os.path.lexists(top / ".git") for top in (real, *real.parents)):
        return link
    # asked about a file inside it, so the directory's own repository gets tracked_file's checks before being listed
    holder = runfiles.tracked_file(real / LATEST)
    if holder is not None:
        return holder
    command = ["git", "-c", "safe.bareRepository=explicit", "-C", str(real), "ls-files", "-z"]
    try:
        done = subprocess.run(command, capture_output=True, check=False, timeout=runfiles.GIT_TIMEOUT)
        failure = None if done.returncode == 0 else os.fsdecode(done.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        failure = str(exc)
    if failure is not None:
        raise ResultsError(f"git cannot say whether {directory} is tracked ({failure}); fix that, then retry")
    return os.fsdecode(done.stdout.split(b"\0")[0]) or None


def resolve(repo_root: Path, value: str | None) -> tuple[str, Path]:
    """The (run id, database) a ``--run`` value names: ``latest``/None is ``latest.db``, else the id's own file.

    A database git tracks, itself or a file SQLite reads with it, is never taken (#215).
    """
    checked = check_run_arg(value)
    if checked == "latest":
        path = _latest_target(results_dir(repo_root))
        run_id = run_id_of(path.name)
        assert run_id is not None  # _latest_target vetted the name
    else:
        run_id = checked
        path = db_path(repo_root, run_id)
        if path.is_symlink() or not path.is_file():
            raise ResultsError(
                f"No database for run {run_id}: {path} does not exist (or is not a regular file). "
                "The ids are in the file names under .local/cats/results/."
            )
    tracked = runfiles.tracked_file(path)
    if tracked is not None:
        raise ResultsError(
            f"{path} is not from a run here: git tracks {tracked}, so it came with the repository. "
            "`--run <id>` takes a run of your own; if this one is yours, `git rm --cached` that file and ignore "
            "`.local/`."
        )
    _check_run_meta(path, run_id)
    return run_id, path


def write_report(repo_root: Path, run_id: str, html: str) -> Path:
    """Write the HTML report of ``run_id`` beside its database, replacing an earlier one."""
    _checked(run_id)
    if runfiles.is_run_id(run_id):
        return runfiles.write_project_text_for(repo_root, REPORT_KEY, run_id, html)
    directory = results_dir(repo_root)
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / f"report-{run_id}.html"
    staged = directory / f".report-{run_id}.{secrets.token_hex(4)}.tmp"
    try:
        staged.write_text(html, encoding="utf-8")
        os.replace(staged, out)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staged)
        raise
    return out
