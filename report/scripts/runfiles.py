#!/usr/bin/env python3
"""One resolver for every file a skill writes or hands on (#156): root, run id, file table, paired read, atomic write.

Standard library only: skills document a ``python3`` fallback. The canonical copy is ``scripts/runfiles.py`` at the
repo root; plugins carry byte-identical copies, so nothing here derives a plugin from this module's own location. A
plugin script passes ``script=__file__``; only ``main()`` (the module run as a script) uses its own ``__file__``.

A run lives in ``<tempfile.gettempdir()>/estack-<uid>/runs/<run_id>/``. A path can be obtained only for a row of
``TABLE``. A file under its final name is complete; the draft name marks a producer still writing it. A consumer in
run R reads input X only from the path derived for (R, X) and rejects it unless the content's ``run_id`` is R.

A run's JSON contracts and indexes (``is_stored``) are documents in one SQLite file in the target's ``.local/runs/``,
the only source of them; the run directory holds a read-only copy of each, which no script reads back.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

LAYOUT = 2
EXAMPLE_RUN_ID = "20261206T141503Z-3fa9c1"

RUN_ID_PATTERN = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}"
SKILL_PATTERN = r"[a-z0-9][a-z0-9-]*:[a-z0-9][a-z0-9-]*"
PLUGIN_PATTERN = r"[a-z0-9][a-z0-9-]*"
REF_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._/@~^-]*"
_NAMED_FILE = re.compile(rf"(?P<stem>.+)\.(?P<run_id>{RUN_ID_PATTERN})\.(?P<ext>[^.]+)")
_ID_ATTEMPTS = 32
_MAX_ID_CANDIDATES = 64  # distinct run ids ``publish`` tries as the one that is the run's own
_RECORD_WAITS = 5  # pauses for a plugin record another session is writing
_RECORD_PAUSE = 0.02
_REMOVE_ATTEMPTS = 5  # walks of a tree another prune keeps deleting under
_LOCK_WAIT = 10  # seconds a writer waits for another's transaction on a run's database
_MANIFEST_KEY = "run.json"  # the run's manifest, as a document of its database
_MAX_DATABASE_BYTES = 512 * 1024 * 1024  # far above any run's documents; a larger database is refused
_JOURNAL_MAGIC = bytes.fromhex("d9d505f920a163d7")  # how a SQLite rollback journal's records start and end
KEEP_RUNS = 5  # runs of one target that retention keeps, newest first
KEEP_SECONDS = 24 * 60 * 60  # nothing modified within this long is deleted
GIT_TIMEOUT = 10  # seconds per git call, the bound ``env_check.py`` uses
PROFILE_PATTERN = r"[a-z0-9][a-z0-9-]*"
_COMMIT_PATTERN = r"[0-9a-f]{7,64}"


class RunFilesError(Exception):
    """A resolver failure; the message names the run, the file and the remedy."""


class _Locked(RunFilesError):
    """A database another process held too long; ``join latest`` must not pass over it to an older run."""


class _Elsewhere(RunFilesError):
    """A database made for another checkout: ``join latest`` does not report it."""


class Row(NamedTuple):
    key: str  # "<stem>.<ext>", the name without the run id
    home: str  # "run", "project:<area>" or "published:<relative path>"; "run,published:<path>" has both
    kind: str  # "contract", "index", "rendering" or "tool"
    pairing: str  # "run" or "provenance"
    owner: str  # "plugin:skill", or "plugin" for a file any of its skills may write
    schema: str | None  # schema name in the owner plugin's contracts directory
    derived_from: tuple[str, ...]
    sealed_by: str  # "cli" (runfiles.py seal), "script" (its script writes it; never sealed) or a validator file


class Run(NamedTuple):
    run_id: str
    directory: Path
    target: Path
    ref: dict | None
    scan_root: Path
    root: Path
    unpruned: tuple[str, ...] = ()  # what the retention pass at open could not delete


_ENVELOPES = ("service", "package", "config", "security", "platform", "network")
_ENVELOPE_FILES = tuple(f"{stem}.json" for stem in _ENVELOPES)


def _row(key, home, kind, owner, *, schema=None, derived=(), sealed="script", pairing="run") -> Row:
    return Row(key, home, kind, pairing, owner, schema, tuple(derived), sealed)


def _build_table() -> dict[str, Row]:
    rows = [
        _row("depscan.json", "run", "index", "discover"),
        _row("syft.json", "run", "tool", "discover:package", sealed="cli"),
        _row("syft-image.json", "run", "index", "discover:package"),
        _row("stack.json", "run", "contract", "discover:stack", schema="stack", sealed="validate.py"),
        _row("topology.json", "run", "contract", "discover:topology", schema="topology", sealed="validate.py"),
        _row("ids.json", "run", "index", "discover", derived=["topology.json"]),
    ]
    for stem in _ENVELOPES:
        rows.append(
            _row(
                f"{stem}.json",
                "run",
                "contract",
                f"discover:{stem}",
                schema="discovery",
                derived=["depscan.json", "ids.json"],
                sealed="validate.py",
            )
        )
    rows += [
        _row(
            "synthesis.json",
            "run",
            "contract",
            "discover:synthesize",
            schema="synthesis",
            derived=[*_ENVELOPE_FILES, "topology.json", "ids.json", "depscan.json"],
            sealed="validate.py",
        ),
        _row("docs.json", "run", "contract", "discover:docs", schema="docs", sealed="validate.py"),
        _row("call-graph.json", "run", "index", "discover:call-graph", schema="call-graph"),
    ]
    for stem in ("personas", "journeys", "access-matrix"):
        rows.append(_row(f"{stem}.json", "run", "contract", f"discover:{stem}", schema=stem, sealed="validate.py"))
    rows += [
        _row(
            "resilience.json",
            "run",
            "contract",
            "discover:resilience",
            schema="resilience",
            derived=["synthesis.json", "depscan.json"],
            sealed="resilience_check.py",
        ),
    ]
    for stem in ("conventions", "critique", "state"):
        rows.append(
            _row(
                f"{stem}.json",
                "run",
                "contract",
                f"test-integration:{stem}",
                schema=stem,
                sealed="validate_contract.py",
            )
        )
    rows += [
        _row(
            "scenarios.json",
            "run",
            "contract",
            "test-integration:integration-test-plan",
            schema="scenario",
            sealed="validate_contract.py",
        ),
        _row("profile.json", "run", "index", "test-integration:chaos-plan", sealed="cli"),
        _row(
            "summaries.json",
            "run",
            "rendering",
            "report:project",
            schema="summaries",
            sealed="project_report.py",
        ),
        _row("arazzo.vacuum.json", "run", "tool", "test-api-workflows:arazzo", sealed="cli"),
        _row("arazzo.lint.json", "run", "index", "test-api-workflows:arazzo"),
        _row("resilience.html", "run", "rendering", "discover:resilience"),
        _row("run-report.html", "run", "rendering", "report:project"),
        _row(
            "dependencies.md",
            "run,published:docs/dependencies.md",
            "rendering",
            "discover:dependency-report",
            sealed="cli",
        ),
        _row("dependencies.html", "run", "rendering", "discover:dependency-report"),
        _row(
            "journeys.md",
            "run,published:docs/journeys.md",
            "rendering",
            "test-integration:integration-test-plan",
            sealed="cli",
        ),
        _row("dedupe-plan.txt", "run", "index", "localization:backfill"),
        _row("dedupe-plan.yaml", "run", "index", "localization:backfill"),
        _row(
            "chaos-plan.json",
            "project:chaos",
            "contract",
            "test-integration:chaos-plan",
            schema="chaos-plan",
            derived=["resilience.json", "synthesis.json", "profile.json"],
            pairing="provenance",
        ),
        _row("chaos-plan.html", "project:chaos", "rendering", "test-integration:chaos-plan", pairing="provenance"),
        _row(
            "cats-results.db",
            "project:cats/results",
            "tool",
            "test-api-fuzzing:run",
            pairing="provenance",
        ),
        _row("cats-report.raw", "project:cats/results", "tool", "test-api-fuzzing:run", pairing="provenance"),
        _row("cats-report.html", "project:cats/results", "rendering", "test-api-fuzzing:report", pairing="provenance"),
    ]
    return {row.key: row for row in rows}


TABLE: dict[str, Row] = _build_table()
_KINDS = frozenset({"contract", "index", "rendering", "tool"})


# ---------- pure helpers ----------


def _now() -> datetime:
    return datetime.now(timezone.utc)  # noqa: UP017 - datetime.UTC is 3.11+


def default_root() -> Path:
    """The resolver's root under the platform temp dir; read on every call, cached nowhere."""
    return Path(tempfile.gettempdir()) / f"estack-{os.getuid()}"


def is_run_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(RUN_ID_PATTERN, value) is not None


def key_of(file_name: str) -> tuple[str, str | None]:
    """``synthesis.<id>.json`` is ``("synthesis.json", "<id>")``; a name without an id is its own key.

    A draft name (``<stem>.<id>.draft.<ext>``) is not a sealed name and is returned unchanged with no id.
    """
    match = _NAMED_FILE.fullmatch(file_name)
    if match is None:
        return file_name, None
    return f"{match['stem']}.{match['ext']}", match["run_id"]


def _lookup(key: object) -> Row:
    row = TABLE.get(key) if isinstance(key, str) else None
    if row is None:
        raise RunFilesError(f"{key!r} is not a permitted file; permitted keys: {', '.join(sorted(TABLE))}")
    return row


def _split(key: str) -> tuple[str, str]:
    stem, ext = key.rsplit(".", 1)
    return stem, ext


def _sealed_name(key: str, run_id: str) -> str:
    stem, ext = _split(key)
    return f"{stem}.{run_id}.{ext}"


def _draft_name(key: str, run_id: str) -> str:
    stem, ext = _split(key)
    return f"{stem}.{run_id}.draft.{ext}"


def _homes(row: Row) -> list[str]:
    return row.home.split(",")


def published_path(row: Row) -> str | None:
    """The target-relative path of a row's published copy, or None."""
    for home in _homes(row):
        if home.startswith("published:"):
            return home.removeprefix("published:")
    return None


def _check_skill(skill: object) -> str:
    if not isinstance(skill, str) or re.fullmatch(SKILL_PATTERN, skill) is None:
        raise RunFilesError(f"skill {skill!r} must look like <plugin>:<skill> (lower case letters, digits, hyphens)")
    return skill


def _check_run_id(run_id: object) -> str:
    if not is_run_id(run_id):
        raise RunFilesError(f"run id {run_id!r} is not a run id like {EXAMPLE_RUN_ID}; nothing was read or written")
    return str(run_id)


def _git(cwd: Path, *args: str) -> str | None:
    command = ["git", "-C", str(cwd), *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RunFilesError(
            f"`git {' '.join(args)}` in {cwd} did not finish within {GIT_TIMEOUT}s; check the repository, then retry"
        ) from None
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def resolve_target(path: str | None, cwd: Path) -> Path:
    """The path given, resolved; with none, the git top level containing ``cwd``, else ``cwd`` itself."""
    if path is None:
        top = _git(cwd, "rev-parse", "--show-toplevel")
        return Path(top).resolve() if top else Path(cwd).resolve()
    resolved = (Path(cwd) / Path(path).expanduser()).resolve()
    if not resolved.is_dir():
        raise RunFilesError(f"target {path!r} is not a directory (resolved to {resolved})")
    return resolved


def cli_target(path: str | None) -> Path:
    """``resolve_target`` for a command line: a relative ``path``, or none, comes from the working directory."""
    return resolve_target(path, Path.cwd())


def enter_project(cwd: str | None, script: str | os.PathLike) -> None:
    """Go to ``cwd``, the ``--cwd`` of a script that uv started in the script's own directory.

    uv would take its interpreter and package index from the project's directory, so the skills start such a script
    with ``--directory`` and pass the project's directory here; every relative path then means what it meant there.
    """
    if cwd is not None:
        if not os.path.isabs(cwd):
            raise RunFilesError(f"--cwd {cwd!r} is not an absolute path")
        try:
            os.chdir(cwd)
        except OSError as exc:
            raise RunFilesError(f"--cwd {cwd!r} cannot be entered: {exc.strerror}") from exc
    elif Path.cwd() in (Path(script).resolve().parent, Path("/")):
        raise RunFilesError('uv started this script outside the project; pass --cwd "$PWD"')


def plugin_of(script: str | os.PathLike | None) -> str | None:
    """The plugin owning ``script``: ``<script's directory>/../.claude-plugin/plugin.json`` names it; else None."""
    if script is None:
        return None
    manifest = Path(script).resolve().parent.parent / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        return None
    try:
        name = parse_json(manifest.read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise RunFilesError(f"{manifest} is not a readable plugin manifest with a name: {exc}") from exc
    if not isinstance(name, str) or re.fullmatch(PLUGIN_PATTERN, name) is None:
        raise RunFilesError(f"{manifest} names the plugin {name!r}, which is not a valid plugin name")
    return name


# ---------- root and run directories ----------


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _refuse_root_inside(root: Path, target: Path) -> None:
    """Refuse a runs root that lies inside ``target``, by its real location or its spelled one."""
    if _inside(Path(os.path.realpath(root)), target) or _inside(Path(root).absolute(), target):
        raise RunFilesError(f"root {root} lies inside the target {target}; set TMPDIR outside the target")


def _vet_root(root: Path, target: Path | None, *, create: bool) -> Path:
    """Refuse a root that is a symlink, not a directory, another user's, or inside the target."""
    root = Path(root)
    if target is not None:
        _refuse_root_inside(root, target)
    try:
        os.lstat(root)
    except FileNotFoundError:
        if not create:
            raise RunFilesError(f"root {root} does not exist, so no run is there; start a new run") from None
        try:
            os.mkdir(root, 0o700)
            os.chmod(root, 0o700)
        except FileExistsError:
            pass
    if stat.S_ISLNK(os.lstat(root).st_mode):
        raise RunFilesError(f"root {root} is a symlink; remove it so the resolver can create its own directory")
    info = os.stat(root)
    if not stat.S_ISDIR(info.st_mode):
        raise RunFilesError(f"root {root} is not a directory; remove it so the resolver can create its own")
    if info.st_uid != os.getuid():
        raise RunFilesError(f"root {root} is owned by uid {info.st_uid}, not {os.getuid()}; it is not this user's")
    _vet_private(root, info)
    return root


def _vet_private(path: Path, info=None) -> None:
    """Refuse a directory that group or other can reach: the resolver's directories are mode 0700."""
    info = os.stat(path) if info is None else info
    if stat.S_IMODE(info.st_mode) & 0o077:
        mode = oct(stat.S_IMODE(info.st_mode))
        raise RunFilesError(f"{path} has mode {mode}, so other users can reach it; run: chmod 700 {path}")


def _mkdirs(path: Path) -> None:
    """Create ``path`` and any missing parents, each with mode 0700 (``mkdir(parents=True)`` ignores mode)."""
    missing = []
    current = Path(path)
    while not current.exists() and current != current.parent:
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        if os.path.islink(directory):  # a dangling link: ``exists`` is False, and ``mkdir`` would fail on it
            raise RunFilesError(f"{directory} is a dangling symlink; remove it")
        with contextlib.suppress(FileExistsError):
            os.mkdir(directory, 0o700)


def _snapshot_path(root: Path, commit: str) -> Path:
    return Path(root) / "snapshots" / commit


def snapshot_dir(run: Run) -> Path:
    """The directory holding the checkout of a ``--ref`` run's commit, shared by every run of that commit.

    The resolver only names it; ``depscan`` extracts into it. A run without a ref has none.
    """
    if run.ref is None:
        raise RunFilesError(f"run {run.run_id} has no ref, so it has no snapshot; open a run with --ref")
    return _snapshot_path(run.root, run.ref["commit"])


def _vet_runs(base: Path, *, create: bool) -> Path | None:
    """``<root>/runs``: refused when it is a symlink, not a directory, or reachable by others."""
    runs = base / "runs"
    if create:
        with contextlib.suppress(FileExistsError):
            os.mkdir(runs, 0o700)
    try:
        info = os.lstat(runs)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise RunFilesError(f"{runs} is a symlink; remove it so the resolver can create its own directory")
    if not stat.S_ISDIR(info.st_mode):
        raise RunFilesError(f"{runs} is not a directory; remove it so the resolver can create its own")
    _vet_private(runs, info)
    return runs


def _resolve_ref(target: Path, ref: str | None, root: Path) -> tuple[dict | None, Path]:
    if ref is None:
        return None, target
    if re.fullmatch(REF_PATTERN, ref) is None:
        raise RunFilesError(f"ref {ref!r} is not a plain git ref name")
    commit = _git(target, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if commit is None:
        raise RunFilesError(f"ref {ref!r} does not name a commit in {target}")
    return {"name": ref, "commit": commit}, _snapshot_path(root, commit)


_NO_HARD_LINKS = tuple(
    {errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.ENOSYS, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}
)  # what a file system without hard links answers os.link with


class _ClaimHeld(FileExistsError):
    """The ``.claim-<name>`` file of a write is held (by a concurrent writer) or was left by one that was killed.

    ``filename`` is the claim's path. It is a ``FileExistsError`` so a caller that does not care still refuses.
    """


def _claim_text(exc: FileExistsError, final: Path) -> str | None:
    """The reason to give when ``exc`` is a held claim and no file stands at ``final``, else None (it exists)."""
    if isinstance(exc, _ClaimHeld) and not os.path.lexists(final):
        return (
            f"{final.name} is not written: it is claimed by another writer or left by a killed one: {exc.filename}; "
            "if no other writer is running, delete that file"
        )
    return None


def _link_exclusive(source: Path, destination: Path) -> None:
    """Make ``destination`` a second name of ``source``, refusing (FileExistsError) when it exists.

    On a file system without hard links the exclusivity comes from an O_EXCL claim file (``.claim-<name>``) and the
    atomicity from a copy to a ``.tmp-`` name that is fsynced and renamed onto ``destination``, so the final name
    never holds a partial file. The claim is removed when the writer finishes or fails; a crash can leave a claim and
    a temporary file, and a leftover claim refuses later writes of that name with ``_ClaimHeld``. The exclusivity
    holds only among writers that take this fallback: another writer's ``os.replace`` or ``force`` write onto the final
    name does not consult the claim. In a run directory a new run starts clean; in a project home (``.local/...``)
    nothing clears the claim but deleting it.
    """
    try:
        os.link(source, destination)
        return
    except OSError as exc:
        if isinstance(exc, FileExistsError) or exc.errno not in _NO_HARD_LINKS:
            raise
    destination = Path(destination)
    claim = destination.parent / f".claim-{destination.name}"
    try:
        os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:  # another writer holds the claim, or a crash left it
        raise _ClaimHeld(errno.EEXIST, os.strerror(errno.EEXIST), str(claim)) from None
    tmp_name = None
    try:
        if os.path.lexists(destination):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
        with os.fdopen(_open_regular(Path(source)), "rb") as handle:  # the same descriptor proves it regular
            data = handle.read()
            source_mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
        fd, tmp_name = tempfile.mkstemp(dir=destination.parent, prefix=".tmp-", suffix=".part")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, source_mode)
        os.replace(tmp_name, destination)
        tmp_name = None
    finally:
        if tmp_name is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(claim)


def _write_atomic(path: Path, data: bytes, *, mode: int = 0o600, replace: bool = True) -> None:
    """Write ``data`` to a temporary name beside ``path`` and rename; without ``replace`` an existing file refuses."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, mode)
        if replace:
            os.replace(tmp_name, path)
        else:
            _link_exclusive(Path(tmp_name), path)
            os.unlink(tmp_name)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp_name)
        raise


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not a JSON number")


def parse_json(text: str | bytes):
    """``json.loads`` that refuses NaN, Infinity and -Infinity; the one parse behind every resolver read."""
    return json.loads(text, parse_constant=_refuse_constant)


def _dumps(document: dict, what: str) -> bytes:
    try:
        return (json.dumps(document, indent=2, allow_nan=False) + "\n").encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise RunFilesError(
            f"{what} cannot be written as JSON ({exc}); NaN, Infinity and non-JSON values are refused"
        ) from exc


def _is_layout(value: object) -> bool:
    """True for this layout's number only: a float equal to it (``2.0``) is not a layout number."""
    return type(value) is int and value == LAYOUT


def _manifest_name(run_id: str) -> str:
    return f"run.{run_id}.json"


def _record_plugin(run: Run, script: str | os.PathLike | None) -> None:
    plugin = plugin_of(script)
    if plugin is None or script is None:
        return
    record = run.directory / f"plugin.{plugin}.{run.run_id}.json"
    if record.exists():
        return
    contracts = Path(script).resolve().parent.parent / "references" / "contracts"
    body = {"layout": LAYOUT, "run_id": run.run_id, "plugin": plugin, "contracts_dir": str(contracts)}
    data = _dumps(body, record.name)
    waits = 0
    while True:
        try:
            _write_atomic(record, data, replace=False)
            return
        except FileExistsError as exc:  # another session of the same plugin recorded it first, unless it was a claim
            if _claim_text(exc, record) is None:
                return
            if waits == _RECORD_WAITS:
                raise RunFilesError(
                    f"run {run.run_id}: {record.name} was still claimed after {_RECORD_WAITS} waits "
                    f"({_RECORD_WAITS * _RECORD_PAUSE:.2g} s): {exc.filename}; "
                    "if no other writer is running, delete that file"
                ) from None
            waits += 1
            time.sleep(_RECORD_PAUSE)  # a concurrent session of the same plugin is writing the record: let it finish
            if record.exists():
                return


def open_run(target, *, skill: str, ref: str | None = None, script=None, root: Path | None = None) -> Run:
    """Create a run for ``target`` (default: the git top level of the cwd) and write its manifest."""
    _check_skill(skill)
    resolved = resolve_target(None if target is None else os.fspath(target), Path.cwd())
    base = _vet_root(root if root is not None else default_root(), resolved, create=True)
    ref_record, scan_root = _resolve_ref(resolved, ref, base)
    runs = _vet_runs(base, create=True)
    if runs is None:
        raise RunFilesError(f"{base / 'runs'} disappeared while the run was being opened; start a new run")
    for _ in range(_ID_ATTEMPTS):
        started = _now()
        run_id = f"{started.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
        directory = runs / run_id
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            continue
        break
    else:
        raise RunFilesError(f"could not find an unused run id in {runs} after {_ID_ATTEMPTS} draws; start a new run")
    manifest = {
        "layout": LAYOUT,
        "run_id": run_id,
        "target": str(resolved),
        "ref": ref_record,
        "started_at": started.isoformat(),
        "opened_by": skill,
    }
    _write_atomic(directory / _manifest_name(run_id), _dumps(manifest, "the manifest"))
    run = Run(run_id, directory, resolved, ref_record, scan_root, base)
    _record_plugin(run, script)
    try:
        unpruned = tuple(prune(base, resolved))
    except Exception as exc:  # retention is best effort and never fails an open
        unpruned = (f"prune failed: {exc}",)
    return run._replace(unpruned=unpruned)


def load_run(run_id: str, *, script=None, root: Path | None = None) -> Run:
    """The existing run ``run_id``; its manifest must be this resolver's layout and agree with its directory."""
    _check_run_id(run_id)
    base = Path(root if root is not None else default_root())
    if os.path.lexists(base):
        _vet_runs(_vet_root(base, None, create=False), create=False)
    manifest = base / "runs" / run_id / _manifest_name(run_id)
    if not os.path.lexists(manifest):
        remedy = f"`runfiles.py join <target> --run {run_id}` restores a removed run; else start a new run"
        raise RunFilesError(f"run {run_id} has no manifest at {manifest}; {remedy}")
    run = _read_run(run_id, base)
    _drop_stale_markers(run)
    _record_plugin(run, script)
    return run


def _drop_stale_markers(run: Run) -> None:
    """Remove each revision marker whose draft is gone (deleted to drop the change)."""
    # shortcut: a draft deleted and rewritten by hand with no resolver command in between still counts as the
    # revision; bind the marker to the draft if a skill ever does that
    for row in TABLE.values():
        if is_stored(row):
            marker = _marker_path(run, row.key)
            if marker.exists() and not draft_path(run, row.key).exists():
                marker.unlink(missing_ok=True)


class NotRegularFile(OSError):
    """A path that is a FIFO, device, directory or link where a regular file was expected."""


def _open_regular(path: Path) -> int:
    """A read-only descriptor for ``path``, which is checked as a regular file on that same descriptor.

    ``O_NOFOLLOW`` refuses a link, ``O_NONBLOCK`` keeps a FIFO from blocking the open and ``O_NOCTTY`` keeps a terminal
    device from becoming the process's controlling terminal, so the file checked is the file read and no swap between
    a check and an open is possible. A non-regular file raises ``NotRegularFile``, including a socket, whose open
    fails with ``ENXIO`` or ``EOPNOTSUPP`` (a platform's choice).
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP):
            raise NotRegularFile(f"{path} is not a regular file") from None
        raise
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise NotRegularFile(f"{path} is not a regular file")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _read_regular(path: Path, *, binary: bool = False):
    """The contents of ``path``, read from the descriptor that proved it a regular file (see ``_open_regular``)."""
    descriptor = _open_regular(path)
    with os.fdopen(descriptor, "rb") if binary else os.fdopen(descriptor, "r", encoding="utf-8") as handle:
        return handle.read()


def read_regular_text(path: str | os.PathLike) -> str:
    """The UTF-8 text of ``path``, refusing a FIFO, device, directory or link (``NotRegularFile``, an ``OSError``)."""
    return _read_regular(Path(path))


def _read_run(run_id: str, base: Path) -> Run:
    """The run's manifest checked and turned into a ``Run``; nothing is written."""
    directory = base / "runs" / run_id
    manifest_path = directory / _manifest_name(run_id)
    remedy = "update the plugin or start a new run"
    try:
        text = _read_regular(manifest_path)
    except FileNotFoundError:
        raise RunFilesError(f"run {run_id} has no manifest at {manifest_path}; {remedy}") from None
    except (OSError, ValueError) as exc:
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} is unreadable ({exc}); {remedy}") from exc
    return _run_of(run_id, base, text, manifest_path)


def _run_of(run_id: str, base: Path, text: str, manifest_path: Path) -> Run:
    """The ``Run`` that the manifest ``text`` describes; ``manifest_path`` (its file or database) is for errors."""
    directory = base / "runs" / run_id
    remedy = "update the plugin or start a new run"
    try:
        manifest = parse_json(text)
    except (ValueError, RecursionError) as exc:
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} is unreadable ({exc}); {remedy}") from exc
    if not isinstance(manifest, dict) or not _is_layout(manifest.get("layout")) or manifest.get("run_id") != run_id:
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} is another layout or names another run; {remedy}")
    target_value, ref_record = manifest.get("target"), manifest.get("ref")
    if not isinstance(target_value, str) or not (ref_record is None or isinstance(ref_record, dict)):
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} has a malformed target or ref; {remedy}")
    target = Path(target_value)
    _refuse_root_inside(base, target)
    scan_root = target
    if ref_record is not None:
        commit = ref_record.get("commit")
        if not isinstance(commit, str) or re.fullmatch(_COMMIT_PATTERN, commit) is None:
            raise RunFilesError(f"run {run_id}: manifest {manifest_path} has a malformed ref commit; {remedy}")
        scan_root = _snapshot_path(base, commit)
    return Run(run_id, directory, target, ref_record, scan_root, base)


# ---------- paths ----------


def _local_dirs(target: Path) -> list[Path]:
    """The ``.local`` directories ``local_dir``'s rule can give ``target``, the one in use first."""
    if _git(target, "rev-parse", "--is-inside-work-tree") != "true":
        if _git(target, "rev-parse", "--git-dir") is not None:
            raise RunFilesError(
                f"no work tree here ({Path(target)} is inside .git/ or a bare repository); run from a checkout"
            )
        return [Path(target) / ".local"]
    top = _git(target, "rev-parse", "--show-toplevel")
    project = Path(top) if top else Path(target)
    found = [project / ".local"]
    gitdir = _git(project, "rev-parse", "--path-format=absolute", "--git-dir")
    common = _git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if gitdir and common and gitdir != common:
        main_local = Path(common).parent / ".local"
        bare = _git(project, "--git-dir", common, "rev-parse", "--is-bare-repository") == "true"
        if main_local.is_dir() and (Path(common).name == ".git" or bare):
            found.insert(1 if found[0].is_dir() else 0, main_local)
    return found


def local_dir(target: Path, area: str) -> Path:
    """``.local/<area>`` at the target's git top level, else in the main checkout of a real linked worktree.

    The fallback applies only to a linked worktree (the git dir differs from the common dir) of a normal checkout
    (the common dir is named ``.git``) or of a bare repository; a submodule and a ``--separate-git-dir`` checkout use
    their own top level. With no work tree here (inside ``.git/`` or a bare repository) this refuses. With
    ``.local/`` in neither place, the top level's is named; nothing is created here.
    """
    return _local_dirs(target)[0] / area


def project_file(target: Path, value: str, *, label: str) -> Path:
    """``value`` (a path a config names) joined to the git top level containing ``target``, and kept inside it.

    An absolute path, ``~``, or a path whose real location (symlinks followed) is outside the top level is refused with
    a RunFilesError naming ``label``, as is the top level itself, spelled ``.`` or reached through a symlink.
    The file need not exist.
    """
    top = resolve_target(None, Path(target))
    real_top = Path(os.path.realpath(top))
    escape = f"{label} is {value!r}, which is outside the repository; give a path relative to its top level"
    top_level = f"{label} is {value!r}, the repository's top level; name a file or directory inside it"
    if os.path.normpath(value) == ".":
        raise RunFilesError(top_level)
    if os.path.isabs(value) or value.startswith("~"):
        raise RunFilesError(escape)
    joined = top / os.path.normpath(value)
    real = Path(os.path.realpath(joined))
    if real == real_top:  # a symlink inside the repository that leads back to its top level
        raise RunFilesError(top_level)
    if not _inside(real, real_top) or not _inside(joined, top):
        raise RunFilesError(escape)
    return joined


def _directory_for(run: Run, row: Row) -> Path:
    home = _homes(row)[0]
    if home == "run":
        return run.directory
    if home.startswith("project:"):
        return local_dir(run.target, home.removeprefix("project:"))
    raise RunFilesError(f"{row.key}: home {home!r} has no directory of its own")


def _mode_for(row: Row) -> int:
    return 0o600 if _homes(row)[0] == "run" else 0o644


def sealed_path(run: Run, key: str) -> Path:
    """The final path of ``key`` in ``run`` (for a stored key, of its copy); nothing is checked or created."""
    row = _lookup(key)
    return _directory_for(run, row) / _sealed_name(key, run.run_id)


def draft_path(run: Run, key: str) -> Path:
    row = _lookup(key)
    return _directory_for(run, row) / _draft_name(key, run.run_id)


def _marker_path(run: Run, key: str) -> Path:
    """The file beside a draft that says ``revise`` made it, so sealing it may replace the stored document."""
    stem, ext = _split(key)
    return draft_path(run, key).with_name(f"{stem}.{run.run_id}.revision.{ext}")


def _is_json(row: Row) -> bool:
    return row.key.endswith(".json")


def is_stored(row: Row) -> bool:
    """True when ``row`` is kept in the run's database: a JSON file of the run that is not a tool's output."""
    return _is_json(row) and _homes(row)[0] == "run" and row.kind != "tool"


def _work_tree(directory: Path) -> Path | None:
    """The nearest directory at or above the real location of ``directory`` that has a ``.git`` entry, else None.

    Found without asking git: what is under ``.local/`` can come with a clone, and git takes settings from the
    repository it finds from where it is asked. A clone cannot carry a ``.git``.
    """
    real = Path(os.path.realpath(directory))
    return next((top for top in (real, *real.parents) if os.path.lexists(top / ".git")), None)


def _git_at(top: Path, *args: str) -> list[str]:
    """The git command for a question about files under ``.local/``, asked from ``top``."""
    return ["git", "-c", "safe.bareRepository=explicit", "-C", str(top), *args]


def _not_the_top(top: Path) -> str | None:
    """Why git cannot answer for the files under ``top``, or None when it says ``top`` is the top of its work tree.

    A ``.git`` file can name a repository whose work tree is now elsewhere (a submodule that moved), and whose index
    then says nothing about the files under ``top``. A bare repository (``top/.git`` may be one) has no work tree and
    passes.
    """
    command = _git_at(top, "rev-parse", "--is-bare-repository", "--show-toplevel")
    done = subprocess.run(command, capture_output=True, check=False, timeout=GIT_TIMEOUT)
    if done.stdout.startswith(b"true\n"):  # then --show-toplevel fails
        return None
    if done.returncode != 0:
        return os.fsdecode(done.stderr).strip()
    own = os.fsdecode(done.stdout.removeprefix(b"false\n").removesuffix(b"\n"))
    return None if os.path.samefile(own, top) else f"git puts its work tree at {own!r}"


def _git_file_under_local(top: Path, path: Path) -> bool:
    """True when ``top`` is the last ``.local`` in the real location of ``path``, or below it, and has a ``.git`` file.

    What a removed submodule leaves there can still name a repository that calls ``top`` its own work tree.
    """
    parts = Path(os.path.realpath(path.parent), path.name).parts
    if ".local" not in parts:
        return False
    local = len(parts) - 1 - parts[::-1].index(".local")
    return len(top.parts) > local and not os.path.isdir(top / ".git")


def not_ignored(path: Path) -> bool:
    """True when git says ``path`` is in a repository and not ignored; false when it is ignored or git cannot say."""
    top = _work_tree(path.parent)
    if top is None:
        return False
    real = os.path.join(os.path.realpath(path.parent), path.name)
    env = {name: value for name, value in os.environ.items() if name != "GIT_LITERAL_PATHSPECS"}
    try:
        if _not_the_top(top) is not None:
            return False
        done = subprocess.run(_git_at(top, "check-ignore", "-q", real), capture_output=True, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 1


# ---------- the run database ----------

# The contract of these views is discover/references/contracts/run-database.md. Changing or removing one changes LAYOUT:
# a database whose view of one of these names differs is refused.
_DOCUMENTS = "CREATE TABLE documents (key TEXT PRIMARY KEY, body TEXT NOT NULL)"
# Stored databases are compared with this text byte for byte, so any edit, even spacing, needs a LAYOUT change.
_VIEWS = {
    "components": (
        "CREATE VIEW components AS SELECT json_extract(item.value, '$.id') AS id, "
        "json_extract(item.value, '$.name') AS name, json_extract(item.value, '$.role') AS role "
        "FROM documents AS doc, json_each(doc.body, '$.components') AS item WHERE doc.key = 'synthesis.json'"
    ),
    "dependencies": (
        "CREATE VIEW dependencies AS SELECT json_extract(item.value, '$.id') AS id, category.key AS category, "
        "json_extract(item.value, '$.name') AS name, json_extract(item.value, '$.lifecycle') AS lifecycle, "
        "json_extract(item.value, '$.details') AS details "
        "FROM documents AS doc, json_each(doc.body, '$.inventory.categories') AS category, "
        "json_each(category.value, '$.dependencies') AS item WHERE doc.key = 'synthesis.json'"
    ),
    "evidence": (
        "CREATE VIEW evidence AS SELECT json_extract(item.value, '$.id') AS subject_id, cite.value AS cite "
        "FROM documents AS doc, json_each(doc.body, '$.components') AS item, "
        "json_each(item.value, '$.evidence') AS cite WHERE doc.key = 'synthesis.json' "
        "UNION ALL SELECT json_extract(item.value, '$.id') AS subject_id, cite.value AS cite "
        "FROM documents AS doc, json_each(doc.body, '$.inventory.categories') AS category, "
        "json_each(category.value, '$.dependencies') AS item, "
        "json_each(item.value, '$.evidence') AS cite WHERE doc.key = 'synthesis.json'"
    ),
    "edges": (
        "CREATE VIEW edges AS SELECT json_extract(item.value, '$.from') AS from_id, "
        "json_extract(item.value, '$.to') AS to_id, json_extract(item.value, '$.kind') AS kind, "
        "json_extract(item.value, '$.lifecycle') AS lifecycle "
        "FROM documents AS doc, json_each(doc.body, '$.graph.edges') AS item WHERE doc.key = 'synthesis.json'"
    ),
    "health_conditions": (
        "CREATE VIEW health_conditions AS SELECT json_extract(anchor.value, '$.service_id') AS service_id, "
        "json_extract(item.value, '$.kind') AS kind, json_extract(item.value, '$.subject_id') AS subject_id, "
        "json_extract(item.value, '$.expectation.value') AS expected_value "
        "FROM documents AS doc, json_each(doc.body, '$.health') AS anchor, "
        "json_each(anchor.value, '$.conditions') AS item WHERE doc.key = 'synthesis.json'"
    ),
    "findings": (
        "CREATE VIEW findings AS SELECT json_extract(item.value, '$.id') AS id, "
        "json_extract(item.value, '$.dependency_id') AS dependency_id, "
        "json_extract(item.value, '$.failure_mode') AS failure_mode, "
        "json_extract(item.value, '$.status') AS status, json_extract(item.value, '$.confidence') AS confidence, "
        "json_extract(item.value, '$.proposed') AS proposed "
        "FROM documents AS doc, json_each(doc.body, '$.findings') AS item WHERE doc.key = 'resilience.json'"
    ),
    "handling": (
        "CREATE VIEW handling AS SELECT json_extract(item.value, '$.id') AS finding_id, "
        "json_extract(record.value, '$.kind') AS kind, json_extract(record.value, '$.evidence') AS cite, "
        "json_extract(record.value, '$.source') AS source, "
        "json_extract(record.value, '$.description') AS description "
        "FROM documents AS doc, json_each(doc.body, '$.findings') AS item, "
        "json_each(item.value, '$.handling') AS record WHERE doc.key = 'resilience.json'"
    ),
}

# The call graph's tables, made only with its document; the contract and the rules for changing them are the views'.
_TABLES = {
    "definitions": (
        "CREATE TABLE definitions(id INTEGER PRIMARY KEY, language TEXT NOT NULL, kind TEXT NOT NULL, "
        "name TEXT NOT NULL, file TEXT NOT NULL, line INTEGER NOT NULL, end_line INTEGER NOT NULL)"
    ),
    "calls": (
        "CREATE TABLE calls(id INTEGER PRIMARY KEY, caller_id INTEGER NOT NULL, file TEXT NOT NULL, "
        'line INTEGER NOT NULL, "column" INTEGER NOT NULL, callee TEXT, outcome TEXT NOT NULL, reason TEXT)'
    ),
    "call_targets": (
        "CREATE TABLE call_targets(call_id INTEGER NOT NULL, target_id INTEGER NOT NULL, "
        "PRIMARY KEY (call_id, target_id)) WITHOUT ROWID"
    ),
    "call_facts": "CREATE TABLE call_facts(call_id INTEGER PRIMARY KEY, package TEXT, fate TEXT, line INTEGER)",
    "callbacks": (
        "CREATE TABLE callbacks(definition_id INTEGER NOT NULL, call_id INTEGER NOT NULL, "
        "PRIMARY KEY (definition_id, call_id)) WITHOUT ROWID"
    ),
}
_TABLE_INDEXES = (
    "CREATE INDEX calls_caller ON calls(caller_id)",
    "CREATE INDEX call_targets_target ON call_targets(target_id)",
)
# name -> what the schema must hold under that name
_DOCUMENTED = {
    **{name: ("view", sql) for name, sql in _VIEWS.items()},
    **{name: ("table", sql) for name, sql in _TABLES.items()},
}


def _database_in(places: list[Path], run_id: str) -> Path:
    """``run_id``'s database in ``places``, an empty one last; else where it goes. Two non-empty ones are refused."""
    paths = [place / "runs" / _database_name(run_id) for place in places]
    there = [path for path in paths if os.path.lexists(path)]
    full = [path for path in there if os.lstat(path).st_size]
    if len(full) > 1:
        raise RunFilesError(f"run {run_id} has two databases, {full[0]} and {full[1]}; move one of them aside")
    return (full or there or paths)[0]


def database_path(run: Run) -> Path:
    """``<target's .local/runs>/run.<run_id>.db``, or the one the run already has; nothing is checked or created."""
    return _database_in(_local_dirs(run.target), run.run_id)


def _database_name(run_id: str) -> str:
    return f"run.{run_id}.db"


def check_journal(database: Path, where: str) -> None:
    """Refuse a ``-journal`` beside ``database`` that would have SQLite delete a file.

    A journal that ends with the magic names a "super-journal", a path SQLite deletes after playing the journal back,
    whatever file it is. No second database is ever attached here, so SQLite writes no such journal for this resolver.
    Any other journal is left to SQLite, which rolls back a crashed writer's.
    """
    journal = database.with_name(f"{database.name}-journal")
    try:
        with os.fdopen(_open_regular(journal), "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - len(_JOURNAL_MAGIC)))
            tail = handle.read(len(_JOURNAL_MAGIC))
    except FileNotFoundError:
        return
    except OSError as exc:
        raise RunFilesError(f"{where}: its journal {journal} cannot be checked ({exc}); remove it") from exc
    if tail == _JOURNAL_MAGIC:
        raise RunFilesError(
            f"{where}: its journal {journal} names a file for SQLite to delete, which no run here writes; "
            "remove the database and the journal, and do not trust the checkout they came with"
        )


@contextlib.contextmanager
def _database(run: Run, *, create: bool = False, path: Path | None = None):
    """A connection to the run's database, closed on exit; None without ``create`` when the file is missing or empty.

    Only a regular file of at most ``_MAX_DATABASE_BYTES`` is opened, never a symlink. With ``create`` (to write) its
    mode is set to 0600. No ``sqlite3.Error`` leaves this function. ``path`` defaults to ``database_path(run)``.
    """
    path = database_path(run) if path is None else path
    where = f"run {run.run_id}: database {path}"
    try:
        if create:
            _mkdirs(path.parent)
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                if stat.S_ISREG(os.fstat(descriptor).st_mode):
                    os.fchmod(descriptor, 0o600)  # one made by other means keeps its own mode until here
            finally:
                os.close(descriptor)
        info = os.lstat(path)
    except OSError as exc:
        if create or not isinstance(exc, FileNotFoundError):
            raise RunFilesError(f"{where} cannot be opened ({exc}); move it aside or start a new run") from exc
        info = None
    if info is not None and not stat.S_ISREG(info.st_mode):
        raise RunFilesError(f"{where} is not a regular file; remove it or start a new run")
    if info is None or (not create and info.st_size == 0):
        yield None
        return
    if info.st_size > _MAX_DATABASE_BYTES:
        raise RunFilesError(
            f"{where} is {info.st_size} bytes, over the limit of {_MAX_DATABASE_BYTES}; "
            "move it aside or start a new run"
        )
    check_journal(path, where)  # before SQLite reads the database, which plays a journal back
    try:
        # never read-only: a read-only connection cannot roll back a crashed writer's journal
        db = sqlite3.connect(str(path), timeout=_LOCK_WAIT, isolation_level=None)
        try:
            db.execute("PRAGMA trusted_schema = OFF")
            yield db
        finally:
            db.close()  # ``with db`` would not; closing rolls back what was not committed
    except sqlite3.Error as exc:
        if str(exc) == "database is locked":  # SQLite's whole message: others quote names
            remedy = f"another process held it for over {_LOCK_WAIT} seconds; retry when it is done"
            raise _Locked(f"{where} cannot be used ({exc}); {remedy}") from exc
        raise RunFilesError(f"{where} cannot be used ({exc}); move it aside or start a new run") from exc


def _has_tables(db: sqlite3.Connection) -> bool:
    """False for a database nothing was stored in yet, such as the empty file a crash leaves."""
    return db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0


def _body(run: Run, db: sqlite3.Connection, key: str) -> str | None:
    found = db.execute("SELECT body FROM documents WHERE key = ?", (key,)).fetchone()
    if found is None:
        return None
    if not isinstance(found[0], str):
        raise RunFilesError(
            f"run {run.run_id}: {key} in {database_path(run)} is unreadable (not text); start a new run"
        )
    return found[0]


def _check_database(run: Run, db: sqlite3.Connection) -> None:
    """Refuse a database of another layout, whose ``documents`` table is not ``_DOCUMENTS``, with a schema entry other
    than a table, index or view (a trigger), with one of ``_DOCUMENTED``'s names on anything but that view or table,
    or of another run or target. A database without the views or tables is accepted."""
    remedy = "update the plugin or start a new run"

    def refuse(reason: str) -> RunFilesError:  # the path is asked of git only when something is wrong
        return RunFilesError(f"run {run.run_id}: database {database_path(run)} {reason}; {remedy}")

    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != LAYOUT:
        raise refuse(f"is layout {version}, not {LAYOUT}")
    # a planted view, virtual table or keyless table of that name must not be queried or written
    if db.execute("SELECT type, sql FROM sqlite_master WHERE name = 'documents'").fetchone() != ("table", _DOCUMENTS):
        raise refuse("has no documents table as this plugin makes it")
    # SQLite names ignore case; someone querying the file must not get a planted object under a documented name
    # SQLite builds an object from ``sql`` and matches ``type`` and ``name`` to it ignoring case and only up to a NUL,
    # so both are taken only as written here. A trigger, which could rewrite a document as it is stored, is refused.
    for name, kind, sql in db.execute("SELECT name, type, sql FROM sqlite_master"):
        if kind not in ("table", "index", "view") or not isinstance(name, str) or "\0" in name:
            raise refuse(f"holds a schema entry this plugin never makes ({kind!r} {name!r})")
        made = _DOCUMENTED.get(name.lower())
        if made is not None and (kind, sql) != made:
            raise refuse(f"has a {kind} named {name} that is not the {made[0]} this plugin makes")
    try:
        manifest = parse_json(_body(run, db, _MANIFEST_KEY) or "null")
    except (ValueError, RecursionError):
        manifest = None
    expected = (LAYOUT, run.run_id, str(run.target))
    found = tuple(map(manifest.get, ("layout", "run_id", "target"))) if isinstance(manifest, dict) else None
    if found == expected:
        return
    reason = "has a manifest that is unreadable or names another run or target"
    if found is not None and found[:2] == expected[:2]:
        remedy = f"join it from the checkout that made it, {found[2]!r}"
        raise _Elsewhere(str(refuse(reason)))
    raise refuse(reason)


def _create_tables(run: Run, db: sqlite3.Connection) -> None:
    """The table, the views and the run's manifest, inside the open transaction of the first document."""
    # shortcut: databases are never deleted; add retention when .local/runs grows too large
    manifest = run.directory / _manifest_name(run.run_id)
    try:
        text = _read_regular(manifest)
    except (OSError, UnicodeDecodeError) as exc:
        raise RunFilesError(f"run {run.run_id}: manifest {manifest} is unreadable ({exc}); start a new run") from exc
    db.execute(_DOCUMENTS)
    for view in _VIEWS.values():
        db.execute(view)
    db.execute("INSERT INTO documents (key, body) VALUES (?, ?)", (_MANIFEST_KEY, text))
    db.execute(f"PRAGMA user_version = {LAYOUT}")


@contextlib.contextmanager
def _checked(run: Run, *, path: Path | None = None, lock: bool = False):
    """The checked connection to the run's database, None while it holds nothing; ``lock`` keeps writers out."""
    path = database_path(run) if path is None else path
    with _database(run, path=path, create=lock and os.path.lexists(path)) as db:
        if db is not None and lock:
            db.execute("BEGIN IMMEDIATE")
        if db is None or not _has_tables(db):
            yield None
            return
        _check_database(run, db)
        yield db


def _stored_body(run: Run, key: str) -> str | None:
    """The stored document ``key`` of ``run``, or None when the run does not hold it."""
    with _checked(run) as db:
        return None if db is None else _body(run, db, key)


def read_tables(run: Run) -> dict[str, list[tuple]] | None:
    """The rows of every call graph table of ``run`` by name, or None when the run lacks one of them."""
    with _checked(run) as db:
        if db is None:
            return None
        there = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not _TABLES.keys() <= there:
            return None
        return {name: db.execute(f"SELECT * FROM {name}").fetchall() for name in _TABLES}


def _store(
    run: Run, row: Row, data: bytes, *, strict: bool, taken: str | None = None, tables: dict | None = None
) -> Path:
    """Store ``data`` as ``row``'s document and write its copy, both or neither; return the copy's path.

    The copy is written under the write lock, so overlapping stores leave the copy of the document that stays. A stored
    key is replaced, or refused with ``taken`` when that is given. A document another was derived from is not changed.
    ``strict`` (a script's write) makes both refusals even when nothing would change. ``tables`` (the rows of each of
    ``_TABLES``) are created and filled in the same transaction, so a database that has them refuses a second set.
    """
    final = sealed_path(run, row.key)
    with _database(run, create=True) as db:
        db.execute("BEGIN IMMEDIATE")
        if not _has_tables(db):
            _create_tables(run, db)
        _check_database(run, db)
        old = _body(run, db, row.key)
        changes = old not in (None, data.decode())
        if strict or changes:
            _check_unfrozen(run, row, db)
        if taken is not None and (changes or (strict and old is not None)):
            raise RunFilesError(taken)
        db.execute("INSERT OR REPLACE INTO documents (key, body) VALUES (?, ?)", (row.key, data.decode()))
        if tables is not None:
            for name, create in _TABLES.items():
                db.execute(create)
                if rows := tables[name]:
                    db.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(rows[0]))})", rows)
            for create in _TABLE_INDEXES:
                db.execute(create)
        # one over the limit would be refused by every later use, so it is rolled back and the old contents stay
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        if size > _MAX_DATABASE_BYTES:
            raise RunFilesError(
                f"run {run.run_id}: {row.key} is not stored: the database would be {size} bytes, over the limit of "
                f"{_MAX_DATABASE_BYTES}; retrying does not help, and neither does --ref. For a call graph, open a run "
                "on a subdirectory of the repository"
            )
        try:
            _write_atomic(final, data, mode=0o400)
            db.execute("COMMIT")
        except BaseException as exc:
            with contextlib.suppress(OSError):
                final.unlink(missing_ok=True)
            if not isinstance(exc, OSError):
                raise
            raise RunFilesError(
                f"run {run.run_id}: {row.key} is not stored: its copy {final} could not be written ({exc}); "
                "fix that directory, then retry"
            ) from exc
    return final


def is_sealed(run: Run, key: str) -> bool:
    """True when ``run`` holds ``key``: in its database for a stored key, else as a file under the final name."""
    if is_stored(_lookup(key)):
        return _stored_body(run, key) is not None
    return sealed_path(run, key).exists()


def revise(run: Run, key: str) -> Path:
    """Write the stored document ``key`` to its draft and return the draft's path; sealing it replaces the document.

    Refused for a key the run does not store, one a script writes (nothing would seal the draft), one something was
    derived from, and one that has a draft already.
    """
    row = _lookup(key)
    if row.sealed_by == "script":
        raise RunFilesError(f"{key} is written by a script of {row.owner}; it cannot be revised")
    absent = f"run {run.run_id}: {key} is not stored in this run, so there is nothing to revise"
    if not is_stored(row):
        raise RunFilesError(absent)
    draft = draft_path(run, key)
    _mkdirs(draft.parent)
    try:  # the draft first: while it exists no other revision can be sealed, so what is read next stays current
        fd = os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, _mode_for(row))
    except FileExistsError:
        raise RunFilesError(
            f"run {run.run_id}: {draft.name} already exists (a revision not sealed yet); "
            "seal it, or delete it to drop the change"
        ) from None
    try:
        with os.fdopen(fd, "wb") as handle:
            body = None
            with _checked(run) as db:
                if db is not None:
                    body = _body(run, db, key)
                    if body is not None:
                        _check_unfrozen(run, row, db)
            if body is None:
                raise RunFilesError(absent)
            handle.write(body.encode())
        _write_atomic(_marker_path(run, key), b"")
    except BaseException:
        draft.unlink(missing_ok=True)
        raise
    return draft


def claim_draft(run: Run, key: str) -> Path:
    """Create the draft of ``key`` exclusively and return its path; a second claim in this run is refused.

    A rendering whose final file exists may be drafted again: sealing replaces it in place (spec section 3).
    """
    row = _lookup(key)
    final = sealed_path(run, key)
    draft = draft_path(run, key)
    if row.kind != "rendering" and is_sealed(run, key):
        raise RunFilesError(f"run {run.run_id}: {final.name} is already sealed; start a new run")
    _mkdirs(draft.parent)
    try:
        fd = os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, _mode_for(row))
    except FileExistsError:
        raise RunFilesError(
            f"run {run.run_id}: {draft.name} is already claimed (another producer, or one that died); start a new run"
        ) from None
    os.close(fd)
    return draft


def check_document(run: Run, row: Row, path: Path, text: str) -> None:
    try:
        document = parse_json(text)
    except (ValueError, RecursionError) as exc:  # RecursionError: nesting past the parser's limit
        raise RunFilesError(
            f"run {run.run_id}: {path.name} is not valid JSON ({type(exc).__name__}: {str(exc)[:80]}); "
            "fix it or start a new run"
        ) from exc
    if row.kind == "tool":
        # a tool's own format has no run_id of ours: an object or an array (a vacuum report), never a scalar
        if not isinstance(document, (dict, list)):
            raise RunFilesError(
                f"run {run.run_id}: {path.name} is not a JSON object or array; fix it or start a new run"
            )
        return
    if not isinstance(document, dict):
        raise RunFilesError(f"run {run.run_id}: {path.name} is not a JSON object; fix it or start a new run")
    found = document.get("run_id")
    if found is None:
        raise RunFilesError(f'run {run.run_id}: {path.name} has no run_id; add "run_id": "{run.run_id}"')
    if found != run.run_id:
        raise RunFilesError(
            f"run {run.run_id}: {path.name} carries run_id {found!r}, which belongs to another run; "
            f"it was copied from run {found}"
        )


def is_unchanged(run: Run, key: str, text: str) -> bool:
    """True when ``text`` is exactly the stored document ``key``, as a draft a crash left behind is."""
    return _stored_body(run, key) == text


def read_draft(run: Run, key: str) -> str:
    """The text of the draft of ``key``; a missing, non-regular or undecodable draft is one RunFilesError."""
    draft = draft_path(run, key)
    try:
        return _read_regular(draft)
    except FileNotFoundError:
        raise RunFilesError(
            f"run {run.run_id}: there is no draft {draft.name} to read; claim it first with draft"
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise RunFilesError(
            f"run {run.run_id}: draft {draft.name} is unreadable ({exc}); fix it or start a new run"
        ) from exc


def seal(run: Run, key: str, *, validated_by: str | None = None, text: str | None = None) -> Path:
    """Rename the draft of ``key`` to its final name once it parses and carries this run's id.

    A JSON file is sealed from text: ``text`` when given (what a validator read and checked), else the draft read once
    here and checked, so the final file holds exactly the text that was checked, whatever the draft has become since,
    and the draft is removed. That text is what a UTF-8 read with universal newlines returns, so a CRLF draft is sealed
    with LF. A draft that is a symlink or not a regular file is refused. ``text`` for a row that is not JSON is refused.
    A stored key (``is_stored``) is sealed into the run's database, and the path returned is its copy's. A stored
    document is changed only by a draft ``revise`` made, and not once something was derived from it; a rendering is
    replaced by any draft.
    """
    row = _lookup(key)
    if row.sealed_by == "script":
        raise RunFilesError(
            f"{key} is written by a script of {row.owner}, not sealed by seal; run that skill with --run {run.run_id}"
        )
    if row.sealed_by != "cli" and validated_by != row.sealed_by:
        args = {
            "validate.py": f"{row.schema} --run {run.run_id} {key}",
            "validate_contract.py": f"--run {run.run_id} {key}",
        }.get(row.sealed_by, f"--run {run.run_id}")
        raise RunFilesError(f"{key} is sealed by {row.sealed_by}, not by seal; run `{row.sealed_by} {args}`")
    draft, final = draft_path(run, key), sealed_path(run, key)
    try:
        draft_mode = os.lstat(draft).st_mode
    except FileNotFoundError:
        raise RunFilesError(
            f"run {run.run_id}: there is no draft {draft.name} to seal; claim it first with draft"
        ) from None
    if not stat.S_ISREG(draft_mode):
        raise RunFilesError(f"run {run.run_id}: draft {draft.name} is not a regular file; remove it or start a new run")
    if text is not None and not _is_json(row):
        raise RunFilesError(f"{key} is not a JSON file; seal it without text")
    if _is_json(row):
        if text is None:
            text = read_draft(run, key)
        check_document(run, row, draft, text)
        if is_stored(row):
            marker = _marker_path(run, key)
            revision = row.kind == "rendering" or marker.exists()
            refused = (
                f"run {run.run_id}: {final.name} is already sealed and revise did not make {draft.name}; "
                f"delete that draft, then use `runfiles.py revise` to change the document"
            )
            _store(run, row, text.encode(), strict=False, taken=None if revision else refused)
            marker.unlink(missing_ok=True)  # before the draft: a marker never outlives it
        else:
            taken = f"{final.name} is already sealed; start a new run"
            try:
                _write_atomic(final, text.encode(), mode=_mode_for(row), replace=False)
            except FileExistsError as exc:
                raise RunFilesError(f"run {run.run_id}: {_claim_text(exc, final) or taken}") from None
        with contextlib.suppress(FileNotFoundError):
            os.unlink(draft)
        return final
    if row.kind == "rendering":
        os.replace(draft, final)
        return final
    try:
        _link_exclusive(draft, final)
    except FileExistsError as exc:
        raise RunFilesError(
            f"run {run.run_id}: " + (_claim_text(exc, final) or f"{final.name} is already sealed; start a new run")
        ) from None
    os.unlink(draft)
    return final


# ---------- read and write ----------


def _read_sealed(run: Run, key: str, *, binary: bool = False) -> tuple[Row, Path, str | bytes]:
    row = _lookup(key)
    path = sealed_path(run, key)
    try:
        if not is_stored(row):
            return row, path, _read_regular(path, binary=binary)
        body = _stored_body(run, key)
        if body is None:
            raise FileNotFoundError(key)
        return row, path, body.encode() if binary else body
    except FileNotFoundError:
        raise RunFilesError(
            f"run {run.run_id}: {path.name} is not sealed in this run; produce it or start a new run"
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise RunFilesError(f"run {run.run_id}: {path.name} is unreadable ({exc}); start a new run") from exc


def read_json(run: Run, key: str) -> dict:
    """The sealed JSON file ``key`` of ``run``; refused unless its content ``run_id`` is the run's."""
    row, path, text = _read_sealed(run, key)
    if not _is_json(row):
        raise RunFilesError(f"{key} is not a JSON file; use read_text")
    check_document(run, row, path, text)
    return parse_json(text)


def read_sealed_bytes(run: Run, key: str) -> bytes:
    """The raw bytes of the sealed ``key`` (for a digest); the same refusals as ``read_json`` except the run id."""
    return _read_sealed(run, key, binary=True)[2]  # type: ignore[return-value]


def read_text(run: Run, key: str) -> str:
    row = _lookup(key)
    if _is_json(row) and row.kind != "tool":
        raise RunFilesError(f"{key} is a JSON contract; use read_json so its run_id is checked")
    return _read_sealed(run, key)[2]


def _check_unfrozen(run: Run, row: Row, db: sqlite3.Connection) -> None:
    """Refuse a script write to a file a sealed contract of this run was derived from; renderings freeze nothing.

    ``db`` is the writer's open transaction, asked about stored keys; the file system is asked about the others.
    """
    if row.kind == "rendering":
        return
    frozen = sorted(
        other.key
        for other in TABLE.values()
        if row.key in other.derived_from
        and other.kind != "rendering"
        and (_body(run, db, other.key) is not None if is_stored(other) else sealed_path(run, other.key).exists())
    )
    if frozen:
        raise RunFilesError(
            f"run {run.run_id}: {row.key} is frozen because {', '.join(frozen)} was derived from it; "
            "start a new run to change it"
        )


def _write(run: Run, row: Row, data: bytes, force: bool, tables: dict | None = None) -> Path:
    final = sealed_path(run, row.key)
    replace = force or row.kind == "rendering"
    hint = "" if tables is not None else " (force replaces it in a fix loop)"  # no script replaces a graph
    exists = f"{final.name} already exists; start a new run{hint}"
    if is_stored(row):  # only stored keys have anything derived from them
        taken = None if replace else f"run {run.run_id}: {exists}"
        return _store(run, row, data, strict=True, taken=taken, tables=tables)
    _mkdirs(final.parent)
    try:
        _write_atomic(final, data, mode=_mode_for(row), replace=replace)
    except FileExistsError as exc:
        raise RunFilesError(f"run {run.run_id}: {_claim_text(exc, final) or exists}") from None
    return final


def write_json(run: Run, key: str, document: dict, *, force: bool = False, tables: dict | None = None) -> Path:
    """Write ``document`` as ``key`` atomically, stamping ``run_id`` (tool formats keep their own content).

    ``tables`` goes with ``call-graph.json``: the rows of each call graph table, stored with it or not at all.
    """
    row = _lookup(key)
    if not _is_json(row):
        raise RunFilesError(f"{key} is not a JSON file; use write_text")
    if not isinstance(document, dict):
        raise RunFilesError(f"{key}: the document must be a JSON object")
    body = dict(document)
    if row.kind != "tool":
        body["run_id"] = run.run_id
    return _write(run, row, _dumps(body, key), force, tables)


def write_text(run: Run, key: str, text: str, *, force: bool = False) -> Path:
    row = _lookup(key)
    if _is_json(row) and row.kind != "tool":
        raise RunFilesError(f"{key} is a JSON contract; use write_json so its run_id is stamped")
    return _write(run, row, text.encode(), force)


def scratch(run: Run, skill: str) -> Path:
    """``work/<skill>`` in the run, one skill's private scratch, created on first use; ``skill`` is a bare name."""
    if not isinstance(skill, str) or re.fullmatch(r"[a-z0-9-]+", skill) is None:
        raise RunFilesError(f"scratch skill {skill!r} must be a bare skill name (lower case letters, digits, hyphens)")
    path = run.directory / "work" / skill
    _mkdirs(path)
    return path


def sibling_scratch(run: Run, skill: str) -> list[tuple[str, Path]]:
    """``(run id, <run>/work/<skill>)`` of every other run of this target that has that directory, newest first.

    Creates nothing. A name that is not a run id, a symlink, a run ``_read_run`` refuses, a run of another target and a
    run without the directory as a real directory are all left out. Runs of the target with any ``--ref`` are listed.

    The checks are advisory, made at listing time. A caller that deletes must match file names itself, never recurse
    and never follow links.
    """
    if not isinstance(skill, str) or re.fullmatch(r"[a-z0-9-]+", skill) is None:
        raise RunFilesError(f"scratch skill {skill!r} must be a bare skill name (lower case letters, digits, hyphens)")
    runs = _runs_dir(run.root)
    found: list[tuple[str, Path]] = []
    try:
        names = sorted(os.listdir(runs) if runs is not None else (), reverse=True)
    except OSError:
        return []  # the runs directory went away (a concurrent prune): nothing to list
    for name in names:
        if name == run.run_id or not is_run_id(name):
            continue
        directory = runs / name
        if directory.is_symlink() or not directory.is_dir():
            continue
        try:
            other = _read_run(name, run.root)
        except RunFilesError:
            continue
        if other.target != run.target:
            continue
        path = directory / "work" / skill
        if (directory / "work").is_symlink() or path.is_symlink() or not path.is_dir():
            continue
        found.append((name, path))
    return found


def schema_path(run: Run, key: str) -> Path | None:
    """The schema file for ``key`` in its owner plugin's recorded contracts directory, or None."""
    row = _lookup(key)
    if row.schema is None:
        return None
    plugin = row.owner.split(":")[0]
    record = run.directory / f"plugin.{plugin}.{run.run_id}.json"
    try:
        contracts = Path(parse_json(_read_regular(record))["contracts_dir"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    path = contracts / f"{row.schema}.schema.json"
    return path if path.is_file() else None


# ---------- joining a run ----------


def _runs_dir(base: Path) -> Path | None:
    if not os.path.lexists(base):
        return None
    base = _vet_root(base, None, create=False)
    return _vet_runs(base, create=False)


def _same_ref(run: Run, wanted: dict | None) -> bool:
    mine = None if run.ref is None else run.ref.get("commit")
    return mine == (None if wanted is None else wanted["commit"])


def _describe(target: Path, ref: dict | None) -> str:
    return f"target {target}" + ("" if ref is None else f" at ref {ref.get('name')} ({ref.get('commit')})")


def _database_ids(databases: Path) -> set[str]:
    """The run ids that have a database in ``databases``."""
    try:
        names = os.listdir(databases)
    except FileNotFoundError:
        return set()
    except OSError as exc:
        raise RunFilesError(f"run databases in {databases} cannot be listed ({exc}); fix that directory") from exc
    return {run_id for stem, run_id in map(key_of, names) if stem == "run.db" and run_id is not None}


def tracked_file(database: Path, listings: dict | None = None) -> str | None:
    """The tracked path that is ``database`` or its ``-journal``, ``-wal`` or ``-shm``, else None.

    Files are compared by device and inode, not by name: a file system can take differently written names for one
    file. Outside a repository nothing is tracked. Inside one, git not answering is an error. A caller that asks about
    several databases passes one ``listings`` dict, so each repository's index is listed once.
    """
    top = _work_tree(database.parent)
    if top is None:
        return None
    wanted = set()
    for suffix in ("", "-journal", "-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            info = os.lstat(database.with_name(database.name + suffix))
            wanted.add((info.st_dev, info.st_ino))
    listings = {} if listings is None else listings
    if top not in listings:
        tracked: dict = {}
        try:
            failure = _not_the_top(top)
            if failure is None:
                command = _git_at(top, "ls-files", "-z")
                done = subprocess.run(command, capture_output=True, check=False, timeout=GIT_TIMEOUT)
                failure = None if done.returncode == 0 else os.fsdecode(done.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            failure = str(exc)
        for name in done.stdout.split(b"\0") if failure is None else ():
            if not name:
                continue
            entry = os.fsdecode(name)
            try:
                info = os.lstat(os.path.join(top, entry))
            except OSError:  # not there, or not reachable that way; the database itself was
                continue
            tracked.setdefault((info.st_dev, info.st_ino), entry)
        listings[top] = (tracked, failure)
    tracked, failure = listings[top]
    if failure is None and _git_file_under_local(top, database):
        # a live submodule: the repository that holds it tracks it, which says more than "git cannot say"
        holder = tracked_file(Path(os.path.realpath(top)), listings)
        if holder is not None:
            return holder
        failure = "`.git` there is a file, as a submodule leaves one"
    if failure is not None:
        raise RunFilesError(f"git cannot say whether {database} is tracked in {top} ({failure}); fix that, then retry")
    return next((tracked[identity] for identity in wanted if identity in tracked), None)


def _refuse_tracked(run_id: str, base: Path, path: Path, listings: dict | None = None) -> None:
    """Refuse to take run ``run_id`` from the database at ``path`` when git tracks it or a file SQLite reads with it.

    A tracked file came with the repository, not from a run here. A run whose directory holds its manifest is already
    running with its database and is not asked about.
    """
    if not os.path.lexists(path) or os.path.lexists(base / "runs" / run_id / _manifest_name(run_id)):
        return
    tracked = tracked_file(path, listings)
    if tracked is not None:
        raise RunFilesError(
            f"run {run_id}: database {path} is not from a run here: git tracks {tracked}, "
            "so it came with the repository; for a run of your own, `git rm --cached` that file and ignore `.local/`, "
            "else start a new run"
        )


def _find_run(run_id: str, base: Path, target: Path, path: Path) -> Run | None:
    """The run ``run_id`` from the manifest in its directory, else from its database at ``path``; None for neither.

    A database is used only when its manifest names ``run_id`` and ``target``.
    """
    directory = base / "runs" / run_id
    if os.path.lexists(directory / _manifest_name(run_id)):
        return _read_run(run_id, base)
    run = Run(run_id, directory, target, None, target, base)
    with _checked(run, path=path) as db:
        if db is None:
            return None
        manifest = _body(run, db, _MANIFEST_KEY)
    return _run_of(run_id, base, manifest, path)


def _restore(run: Run, path: Path) -> None:
    """Make ``run``'s copies agree with its database at ``path``, writers locked out; write a missing manifest.

    Only keys of ``TABLE`` are read: a key is never taken from the file to name a copy.
    """
    if not os.path.lexists(path):
        return
    stored = [row.key for row in TABLE.values() if is_stored(row)]
    with _checked(run, path=path, lock=True) as db:
        keys = () if db is None else (_MANIFEST_KEY, *stored)  # the manifest first
        documents = {key: body for key in keys if (body := _body(run, db, key)) is not None}
        try:
            if documents:
                _vet_root(run.root, run.target, create=True)
                _vet_runs(run.root, create=True)
                _mkdirs(run.directory)
            for key in stored:
                if key not in documents:
                    (run.directory / _sealed_name(key, run.run_id)).unlink(missing_ok=True)
            for key, body in documents.items():
                copy, data = run.directory / _sealed_name(key, run.run_id), body.encode()
                try:  # a manifest that is there stays: it is what the run was opened with
                    kept = copy.is_file() if key == _MANIFEST_KEY else _read_regular(copy, binary=True) == data
                except OSError:
                    kept = False
                if not kept:
                    _write_atomic(copy, data, mode=0o600 if key == _MANIFEST_KEY else 0o400)
        except OSError as exc:
            raise RunFilesError(
                f"run {run.run_id}: {run.directory} could not be restored from {path} ({exc}); fix that directory"
            ) from exc


def join_run(
    target, run: str, *, ref=None, need=(), lacks: str | None = None, kinds=(), script=None, root: Path | None = None
) -> Run:
    """The run ``run`` (an id, or ``latest``) for ``target``; ``latest`` is the newest run that qualifies.

    A run qualifies when it is this resolver's, is for this target and ref (a commit), holds a sealed file for every
    ``need``, holds neither a sealed file nor a draft of ``lacks`` (a rendering is exempt: it is rewritten in place)
    and, when ``kinds`` is not empty, holds a sealed file of one of those kinds. An explicit id ignores ``kinds`` as it
    ignores ``need``.

    A run is in the temp directory, in the target's ``.local/runs/``, or both. Joining makes again whatever its
    directory lacks of the manifest and the copies, from the database. A run whose directory has no manifest is not
    taken from a database git tracks (``_refuse_tracked``).

    ``latest`` names on stderr newer databases it could not use. With ``lacks`` (not a rendering) it considers only the
    ``KEEP_RUNS`` newest runs of the target.
    """
    need = tuple(need)
    for key in need:
        _lookup(key)
    if isinstance(kinds, (str, bytes)):  # iterated, a string is its letters
        raise TypeError(f"kinds must be a sequence of kind names, not the string {kinds!r}")
    kinds = tuple(kinds)
    unknown = sorted({kind for kind in kinds if kind not in _KINDS}, key=str)
    if unknown:
        raise RunFilesError(
            f"unknown kind {', '.join(map(repr, unknown))}; permitted kinds: {', '.join(sorted(_KINDS))}"
        )
    kind_rows = [row for row in TABLE.values() if row.kind in kinds]
    own = _lookup(lacks) if lacks is not None else None
    if run != "latest":
        _check_run_id(run)
    resolved = resolve_target(None if target is None else os.fspath(target), Path.cwd())
    base_path = Path(root if root is not None else default_root())
    ref_record = None
    if ref is not None:
        ref_record, _ = _resolve_ref(resolved, ref, base_path)
    _refuse_root_inside(base_path, resolved)
    runs = _runs_dir(base_path)
    places = _local_dirs(resolved)
    if run != "latest":
        path = _database_in(places, run)
        _refuse_tracked(run, base_path, path)
        found = _find_run(run, base_path, resolved, path)
        if found is None and os.path.lexists(path):
            raise RunFilesError(f"run {run}: database {path} holds nothing; start a new run")
        found = found or _read_run(run, base_path)  # in neither place: this says why
        if found.target != resolved or (ref is not None and not _same_ref(found, ref_record)):
            raise RunFilesError(
                f"run {found.run_id} belongs to {_describe(found.target, found.ref)}, "
                f"not {_describe(resolved, ref_record)}; start a new run for it"
            )
        _restore(found, path)
        _record_plugin(found, script)
        return found
    names = {
        name
        for name in (os.listdir(runs) if runs is not None else ())
        if is_run_id(name) and (runs / name).is_dir() and not (runs / name).is_symlink()
    }
    for place in places:
        names |= _database_ids(place / "runs")
    bounded = own is not None and own.kind != "rendering"
    listings: dict = {}
    considered, passed, chosen = 0, [], None
    for name in sorted(names, reverse=True):
        path = None
        try:
            path = _database_in(places, name)
            _refuse_tracked(name, base_path, path, listings)
            candidate = _find_run(name, base_path, resolved, path)
            if candidate is None or candidate.target != resolved:
                continue
            considered += 1
            if bounded and considered > KEEP_RUNS:
                break
            if not _same_ref(candidate, ref_record):
                continue
            with _checked(candidate, path=path) as db:  # keys only: no document is read to qualify a run
                stored = set() if db is None else {key for (key,) in db.execute("SELECT key FROM documents")}
        except _Locked:
            raise
        except RunFilesError as exc:  # not this resolver's run, or a database that cannot be used: skipped
            if path is None or (not isinstance(exc, _Elsewhere) and os.path.lexists(path)):
                passed.append(f"latest passed over a run: {exc}")
            continue

        def holds(key: str, run: Run = candidate, stored: set = stored) -> bool:
            return key in stored if is_stored(TABLE[key]) else sealed_path(run, key).exists()

        if not all(map(holds, need)):
            continue
        if kind_rows and not any(holds(row.key) for row in kind_rows):
            continue
        if bounded and (holds(own.key) or draft_path(candidate, own.key).exists()):
            continue
        chosen = candidate
        break
    if len(passed) > 3:
        passed[3:] = [f"latest passed over {len(passed) - 3} more"]
    for note in passed:
        _emit({"note": note}, sys.stderr)
    if chosen is not None:
        _restore(chosen, path)
        _record_plugin(chosen, script)
        return chosen
    clauses = [f"holds {', '.join(need)}"] if need else []
    if kinds:
        clauses.append(f"holds a sealed file of kind {' or '.join(kinds)}")
    if bounded:
        clauses.append(f"has no {own.key}")
    wants = " and ".join(clauses) if clauses else "exists"
    among = f" among the newest {KEEP_RUNS}" if bounded else ""
    raise RunFilesError(f"no run for {_describe(resolved, ref_record)}{among} {wants}; start a new run")


# ---------- retention ----------


def _manifest_of(directory: Path) -> tuple[str, dict | None]:
    """``("missing", None)``, ``("ours", manifest)``, ``("foreign", manifest)``, ``("mismatched", manifest)`` or
    ``("unparseable", None)``; "mismatched" is this layout's manifest that names another run than its directory.

    A manifest whose ``layout`` is ``true`` or ``2.0`` is another layout: it is never reclaimed, by design (#184).
    """
    path = directory / _manifest_name(directory.name)
    try:
        manifest = parse_json(_read_regular(path))
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError, RecursionError):
        return "unparseable", None
    if not isinstance(manifest, dict):
        return "unparseable", None
    if not _is_layout(manifest.get("layout")):
        return "foreign", manifest
    return ("ours" if manifest.get("run_id") == directory.name else "mismatched"), manifest


def _newest_change(directory: Path) -> float:
    newest = os.lstat(directory).st_mtime
    for entry in os.scandir(directory):
        with contextlib.suppress(OSError):
            newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
    return newest


def _make_writable(path: Path) -> None:
    for here, names, _files in os.walk(path):
        os.chmod(here, 0o700)
        for name in names:
            if not os.path.islink(os.path.join(here, name)):
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(here, name), 0o700)


def _remove(path: Path, failed: list[str]) -> bool:
    """Delete ``path`` (a tree); a failure that leaves it in place is appended to ``failed`` and returns False.

    Python before 3.13 raises ``FileNotFoundError`` from ``shutil.rmtree`` when another prune deletes an entry under it
    mid-walk, while the directory still exists. That is not a failure: the walk is repeated (at most
    ``_REMOVE_ATTEMPTS`` times, with a short pause) until the tree is gone. ``onerror`` is deprecated since 3.12 and
    ``onexc`` is 3.12+, so neither is used.
    """
    lost = None
    for attempt in range(_REMOVE_ATTEMPTS):
        try:
            _make_writable(path)
            shutil.rmtree(path)
            return True
        except FileNotFoundError as exc:
            if not os.path.lexists(path):
                return True  # another prune finished the job
            lost = exc
            time.sleep(0.01 * (attempt + 1))
        except Exception as exc:  # anything else that leaves the path in place is reported
            if os.path.lexists(path):
                failed.append(f"{path}: {exc}")
                return False
            return True
    failed.append(f"{path}: {lost}")
    return False


def prune(root: Path, target: Path, *, now: float | None = None) -> list[str]:
    """Retention: the paths (with reasons) that could not be deleted; it never raises for a failed delete.

    Runs of ``target`` beyond the five newest go, as does a run directory without a parseable manifest or whose manifest
    names another run; a manifest of another layout is never touched, and nothing changed within 24 hours is deleted.
    A manifest whose ``layout`` is ``true`` or ``2.0`` is another layout: it is never reclaimed, by design (#184).
    A snapshot goes when no remaining run's manifest names its commit and nothing in it changed within 24 hours.
    """
    now = datetime.now(timezone.utc).timestamp() if now is None else now  # noqa: UP017 - datetime.UTC is 3.11+
    runs = Path(root) / "runs"
    failed: list[str] = []
    if not runs.is_dir() or runs.is_symlink():
        return failed
    ours: list[Path] = []
    junk: list[Path] = []
    for entry in sorted(runs.iterdir()):
        if entry.is_symlink() or not entry.is_dir() or not is_run_id(entry.name):
            continue
        status, manifest = _manifest_of(entry)
        if status in ("missing", "unparseable", "mismatched"):
            junk.append(entry)
        elif status == "ours" and manifest is not None and manifest.get("target") == str(target):
            ours.append(entry)
    doomed = [*junk, *sorted(ours, reverse=True)[KEEP_RUNS:]]
    for entry in doomed:
        try:
            old = now - _newest_change(entry) >= KEEP_SECONDS
        except OSError:
            continue  # gone already
        if old:
            _remove(entry, failed)
    named: set[str] = set()
    for entry in runs.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        _status, manifest = _manifest_of(entry)
        ref = manifest.get("ref") if manifest else None
        if isinstance(ref, dict) and isinstance(ref.get("commit"), str):
            named.add(ref["commit"])
    snapshots = Path(root) / "snapshots"
    if snapshots.is_dir() and not snapshots.is_symlink():
        for entry in sorted(snapshots.iterdir()):
            if not re.fullmatch(_COMMIT_PATTERN, entry.name) or entry.is_symlink() or entry.name in named:
                continue
            try:
                old = now - _newest_change(entry) >= KEEP_SECONDS
            except OSError:
                continue  # gone already
            if old:  # a ref run opened since the manifest scan may be about to name it
                _remove(entry, failed)
    return failed


# ---------- project data ----------


def _project_row(key: str) -> tuple[Row, str]:
    row = _lookup(key)
    home = _homes(row)[0]
    if not home.startswith("project:"):
        raise RunFilesError(f"{key} is a run file, not project data; use the run's own functions")
    return row, home.removeprefix("project:")


def project_path(target: Path, key: str, run_id: str) -> Path:
    """``<project>/.local/<area>/<stem>.<run_id>.<ext>``; nothing is checked or created."""
    area = _project_row(key)[1]
    return local_dir(Path(target), area) / _sealed_name(key, _check_run_id(run_id))


def project_latest(target: Path, key: str) -> str:
    """The newest run id among the ``key`` files of the target's project data directory."""
    area = _project_row(key)[1]
    directory = local_dir(Path(target), area)
    try:
        names = os.listdir(directory)
    except FileNotFoundError:
        names = []
    ids = [found for name in names for found_key, found in [key_of(name)] if found_key == key and found is not None]
    if not ids:
        raise RunFilesError(f"no {key} file in {directory}; name a run id or produce one first")
    return max(ids)


def read_project_json(target: Path, key: str, run: str) -> dict:
    """A project-data JSON file by run id (or ``latest``); its name and its content must name the same run."""
    row = _project_row(key)[0]
    if not _is_json(row):
        raise RunFilesError(f"{key} is not a JSON file")
    if row.pairing != "provenance":
        raise RunFilesError(f"{key} is paired by run, not by provenance; read it with read_json in its run")
    run_id = project_latest(target, key) if run == "latest" else _check_run_id(run)
    path = project_path(target, key, run_id)
    try:
        text = _read_regular(path)
    except FileNotFoundError:
        raise RunFilesError(f"{path.name} does not exist in {path.parent}; name another run id") from None
    except NotRegularFile:  # a FIFO or device would block the read; a symlink is not ours
        raise RunFilesError(f"{path} is not a regular file; remove it or name another run id") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise RunFilesError(f"{path} is unreadable ({exc})") from exc
    try:
        document = parse_json(text)
    except (ValueError, RecursionError) as exc:
        raise RunFilesError(f"{path} is not valid JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc
    found = document.get("run_id") if isinstance(document, dict) else None
    if not isinstance(document, dict) or (row.kind != "tool" and found != run_id):
        raise RunFilesError(
            f"{path.name} is named for run {run_id} but its content carries run_id {found!r}; "
            "it was copied or renamed; use the plan its own run wrote"
        )
    return document


def write_project_json(run: Run, key: str, document: dict, *, force: bool = False) -> Path:
    _project_row(key)
    return write_json(run, key, document, force=force)


def write_project_text_for(target: Path, key: str, run_id: str, text: str, *, force: bool = False) -> Path:
    """Write the project-data text file ``key`` that run ``run_id`` produced, for a run that may no longer exist.

    The executor of a chaos plan refreshes its report long after the temporary run was pruned, so the path comes
    from the target and the id alone. A rendering is replaced in place; any other row refuses an existing file
    unless ``force``.
    """
    row, _ = _project_row(key)
    if _is_json(row) and row.kind != "tool":
        raise RunFilesError(f"{key} is a JSON contract; it is written through its run so its run_id is stamped")
    path = project_path(target, key, run_id)
    _mkdirs(path.parent)
    try:
        _write_atomic(path, text.encode(), mode=0o644, replace=force or row.kind == "rendering")
    except FileExistsError as exc:
        raise RunFilesError(_claim_text(exc, path) or f"{path} already exists; pass force to replace it") from None
    return path


def profile_path(target: Path, name: str) -> Path:
    """``.local/chaos/profiles/<name>.json``; the name is checked before any path is built."""
    if not isinstance(name, str) or re.fullmatch(PROFILE_PATTERN, name) is None:
        raise RunFilesError(f"profile name {name!r} must be lower case letters, digits and hyphens, never a path")
    return local_dir(Path(target), "chaos") / "profiles" / f"{name}.json"


# ---------- publishing ----------


def _differs_only_in_own_id(existing: bytes, data: bytes, run_id: str) -> bool:
    """True when ``existing`` equals ``data`` with some one run id (the existing document's own) in its place.

    ``data``'s own ``run_id`` is masked with a sentinel found in neither text (never the literal ``<run_id>``, which
    a document may hold). The existing document's run ids are tried one at a time, the first ``_MAX_ID_CANDIDATES``
    distinct ones only; a difference in any other run id, or an own id past that bound, counts as a real change.
    """
    if existing == data:  # the new document names no run id (or the existing one is byte-identical)
        return True
    sentinel, number = b"<run_id>", 0
    while sentinel in existing or sentinel in data:
        sentinel, number = b"<run_id-%d>" % number, number + 1
    masked_new = data.replace(run_id.encode(), sentinel)
    found = list(dict.fromkeys(re.findall(RUN_ID_PATTERN.encode(), existing)))[:_MAX_ID_CANDIDATES]
    return any(existing.replace(candidate, sentinel) == masked_new for candidate in found)


def publish(run: Run, key: str) -> Path | None:
    """Copy the run's sealed ``key`` to its fixed path in the target; ``None`` when nothing was written.

    Nothing is written for a ``--ref`` run (the checked-out tree is not the one described), nor when the existing
    document differs from the new one only in the run's own id.
    """
    row = _lookup(key)
    relative = published_path(row)
    if relative is None:
        raise RunFilesError(
            f"{key} has no published path; only {', '.join(k for k, r in TABLE.items() if published_path(r))}"
        )
    source = sealed_path(run, key)
    try:
        data = _read_regular(source, binary=True)
    except FileNotFoundError:
        raise RunFilesError(
            f"run {run.run_id}: {source.name} is not sealed in this run; produce it before publishing"
        ) from None
    except NotRegularFile:  # a FIFO would block the read; a link or device is not a sealed file
        raise RunFilesError(f"run {run.run_id}: {source.name} is not a regular file; start a new run") from None
    except OSError as exc:
        raise RunFilesError(f"run {run.run_id}: {source.name} is unreadable ({exc}); start a new run") from exc
    if run.ref is not None:
        return None
    destination = run.target / relative
    if not _inside(Path(os.path.realpath(destination.parent)), Path(os.path.realpath(run.target))):
        raise RunFilesError(f"{destination.parent} leads outside the target {run.target}; refusing to publish there")
    try:
        existing = _read_regular(destination, binary=True)
    except FileNotFoundError:
        existing = None
    except NotRegularFile:
        raise RunFilesError(f"{destination} is not a regular file; refusing to publish over it") from None
    except OSError:
        existing = None
    if existing is not None and _differs_only_in_own_id(existing, data, run.run_id):
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(destination, data, mode=0o644)
    return destination


# ---------- command line ----------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        raise RunFilesError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="runfiles.py", description=__doc__.splitlines()[0], allow_abbrev=False)
    verbs = parser.add_subparsers(dest="verb", required=True, parser_class=_Parser)
    opener = verbs.add_parser("open", help="create a run and print it", allow_abbrev=False)
    opener.add_argument("target", nargs="?", default=None)
    opener.add_argument("--ref", default=None)
    opener.add_argument("--skill", required=True)
    joiner = verbs.add_parser("join", help="find a run for a target and print it", allow_abbrev=False)
    joiner.add_argument("target", nargs="?", default=None)
    joiner.add_argument("--run", required=True)
    joiner.add_argument("--ref", default=None)
    joiner.add_argument("--need", action="append", default=[])
    joiner.add_argument("--lacks", default=None)
    joiner.add_argument("--kind", action="append", default=[])
    for verb, helptext in (
        ("path", "print the path of a sealed file"),
        ("publish", "copy a sealed file to its fixed path in the target"),
        ("draft", "claim a draft and print its path"),
        ("revise", "write a stored document to a draft and print its path"),
        ("seal", "check a draft and rename it to its final name"),
    ):
        sub = verbs.add_parser(verb, help=helptext, allow_abbrev=False)
        sub.add_argument("--run", required=True)
        sub.add_argument("args", nargs="*", metavar="[target] key")
    sub = verbs.add_parser("scratch", help="print one skill's scratch directory", allow_abbrev=False)
    sub.add_argument("target", nargs="?", default=None)
    sub.add_argument("--run", required=True)
    sub.add_argument("--skill", required=True)
    return parser


def _emit(document: dict, stream) -> None:
    stream.write(json.dumps(document) + "\n")


def _emit_run(run: Run, **extra) -> None:
    info = {
        "run_id": run.run_id,
        "directory": str(run.directory),
        "target": str(run.target),
        "ref": run.ref,
        "scan_root": str(run.scan_root),
    }
    if run.unpruned:
        info["unpruned"] = list(run.unpruned)
    _emit({**info, **extra}, sys.stdout)


def _run_verb(args: argparse.Namespace) -> int:
    script = __file__
    if args.verb == "open":
        run = open_run(args.target, skill=args.skill, ref=args.ref, script=script)
        _emit_run(run)
        with contextlib.suppress(RunFilesError):  # no place for a database: storing will say why
            if not_ignored(database := database_path(run)):
                note = (
                    f"{database.parent} is not ignored by git, so the database of a run that stores a contract will "
                    "show as an untracked file; add `.local/` to .gitignore if that is not wanted (this tool never "
                    "edits it)"
                )
                _emit({"note": note}, sys.stderr)
        return 0
    if args.verb == "join":
        joined = join_run(
            args.target, args.run, ref=args.ref, need=args.need, lacks=args.lacks, kinds=args.kind, script=script
        )
        database = database_path(joined)
        stored = database.is_file() and database.stat().st_size > 0  # an empty file is a crash's leftover
        _emit_run(joined, database=str(database) if stored else None)
        return 0
    given = resolve_target(args.target_arg, Path.cwd())
    run = load_run(args.run, script=script)
    if given != run.target:
        raise RunFilesError(f"run {run.run_id} belongs to target {run.target}, not {given}; start a new run for it")
    if args.verb == "scratch":
        print(scratch(run, args.skill.split(":", 1)[1]))
    elif args.verb == "draft":
        print(claim_draft(run, args.key))
    elif args.verb == "revise":
        print(revise(run, args.key))
    elif args.verb == "seal":
        print(seal(run, args.key))
    elif args.verb == "publish":
        published = publish(run, args.key)
        if published is not None:
            print(published)
        elif run.ref is not None:
            _emit({"note": "not published: the run is for a ref, not the working tree"}, sys.stderr)
        else:
            _emit({"note": "not published: the document differs only in its run id"}, sys.stderr)
    else:
        path = sealed_path(run, args.key)
        if is_stored(TABLE[args.key]):
            _restore(run, database_path(run))
        if not (is_sealed(run, args.key) and path.is_file()):
            raise RunFilesError(
                f"run {run.run_id}: {path.name} is not sealed in this run; produce it or start a new run"
            )
        print(path)
    return 0


def _precheck_run(argv: list[str]) -> None:
    """Validate a ``--run`` value before the argument parser is built (building it already reads locale files)."""
    for index, word in enumerate(argv):
        value = None
        if word == "--run":
            value = argv[index + 1] if index + 1 < len(argv) else None
        elif word.startswith("--run="):
            value = word.removeprefix("--run=")
        else:
            continue
        if value != "latest":  # only join accepts it; the other verbs reject it once the verb is known
            _check_run_id(value)


def parse_argv(argv: list[str]) -> argparse.Namespace:
    """Parse and vet a command line exactly as ``main`` does, touching no filesystem; raises RunFilesError.

    The result carries ``target_arg`` and ``key`` for the verbs that take them (None otherwise).
    """
    _precheck_run(argv)
    args, extra = _build_parser().parse_known_args(argv)
    args.target_arg = args.key = None
    if args.verb in ("path", "draft", "revise", "seal", "publish"):
        # Positionals around --run: argparse cannot split "target --run id key", so take them by hand.
        args.args = [*args.args, *extra]
        extra = [word for word in args.args if word.startswith("-")]
    if extra:
        raise RunFilesError(f"unrecognized arguments: {' '.join(extra)}")
    if args.verb == "open":
        _check_skill(args.skill)
        return args
    # Validate the id and the key before anything touches the filesystem; only join takes ``latest``.
    if args.verb == "join":
        if args.run != "latest":
            _check_run_id(args.run)
        return args
    _check_run_id(args.run)
    if args.verb == "scratch":
        _check_skill(args.skill)
        args.target_arg = args.target
    else:
        if not 1 <= len(args.args) <= 2:
            raise RunFilesError("expected [target] key after the verb")
        args.key = args.args[-1]
        _lookup(args.key)
        args.target_arg = args.args[0] if len(args.args) == 2 else None
    return args


def main(argv: list[str] | None = None) -> int:
    try:
        argv = sys.argv[1:] if argv is None else argv
        return _run_verb(parse_argv(argv))
    except RunFilesError as exc:
        _emit({"error": str(exc)}, sys.stderr)
        return 2
    except OSError as exc:
        _emit({"error": f"file system error: {exc}; fix the path or permissions, or start a new run"}, sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
