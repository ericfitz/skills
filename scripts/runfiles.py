#!/usr/bin/env python3
"""One resolver for every file a skill writes or hands on (#156): root, run id, file table, paired read, atomic write.

Standard library only: skills document a ``python3`` fallback. The canonical copy is ``scripts/runfiles.py`` at the
repo root; plugins carry byte-identical copies, so nothing here derives a plugin from this module's own location. A
plugin script passes ``script=__file__``; only ``main()`` (the module run as a script) uses its own ``__file__``.

A run lives in ``<tempfile.gettempdir()>/estack-<uid>/runs/<run_id>/``. A path can be obtained only for a row of
``TABLE``. A file under its final name is complete; the draft name marks a producer still writing it. A consumer in
run R reads input X only from the path derived for (R, X) and rejects it unless the content's ``run_id`` is R.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

LAYOUT = 1
EXAMPLE_RUN_ID = "20261206T141503Z-3fa9c1"

RUN_ID_PATTERN = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}"
SKILL_PATTERN = r"[a-z0-9][a-z0-9-]*:[a-z0-9][a-z0-9-]*"
PLUGIN_PATTERN = r"[a-z0-9][a-z0-9-]*"
REF_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._/@~^-]*"
_NAMED_FILE = re.compile(rf"(?P<stem>.+)\.(?P<run_id>{RUN_ID_PATTERN})\.(?P<ext>[^.]+)")
_DRAFT_FILE = re.compile(rf"(?P<stem>.+)\.(?P<run_id>{RUN_ID_PATTERN})\.draft\.(?P<ext>[^.]+)")
_ID_ATTEMPTS = 32


class RunFilesError(Exception):
    """A resolver failure; the message names the run, the file and the remedy."""


class Row(NamedTuple):
    key: str  # "<stem>.<ext>", the name without the run id
    home: str  # "run", "project:<area>" or "published:<relative path>"; "run,published:<path>" has both
    kind: str  # "contract", "index", "rendering" or "tool"
    pairing: str  # "run" or "provenance"
    owner: str  # "plugin:skill", or "plugin" for a file any of its skills may write
    schema: str | None  # schema name in the owner plugin's contracts directory
    derived_from: tuple[str, ...]
    sealed_by: str  # "cli", "script" or a validator's file name


class Run(NamedTuple):
    run_id: str
    directory: Path
    target: Path
    ref: dict | None
    scan_root: Path
    root: Path


_ENVELOPES = ("service", "package", "config", "security", "platform", "network")
_ENVELOPE_FILES = tuple(f"{stem}.json" for stem in _ENVELOPES)


def _row(key, home, kind, owner, *, schema=None, derived=(), sealed="script", pairing="run") -> Row:
    return Row(key, home, kind, pairing, owner, schema, tuple(derived), sealed)


def _build_table() -> dict[str, Row]:
    rows = [
        _row("depscan.json", "run", "index", "discover"),
        _row("syft.json", "run", "tool", "discover:package", sealed="cli"),
        _row("stack.json", "run", "contract", "discover:stack", schema="stack", sealed="cli"),
        _row("topology.json", "run", "contract", "discover:topology", schema="topology", sealed="cli"),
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
        _row("docs.json", "run", "contract", "discover:docs", schema="docs"),
    ]
    for stem in ("personas", "journeys", "access-matrix"):
        rows.append(_row(f"{stem}.json", "run", "contract", f"discover:{stem}", schema=stem, sealed="validate.py"))
    rows += [
        _row("exposure.resolution.json", "run", "index", "discover:exposure", derived=["synthesis.json"]),
        _row("graph.calls.json", "run", "tool", "discover:exposure"),
        _row(
            "exposure.json",
            "run",
            "contract",
            "discover:exposure",
            schema="exposure",
            derived=["exposure.resolution.json"],
        ),
        _row("exposure.review.json", "run", "index", "discover:exposure", sealed="cli"),
        _row(
            "synthesis.exposure.json",
            "run",
            "index",
            "discover:exposure",
            derived=["synthesis.json", "exposure.json"],
        ),
        _row(
            "resilience.json",
            "run",
            "contract",
            "discover:resilience",
            schema="resilience",
            derived=["synthesis.json", "synthesis.exposure.json", "depscan.json"],
            sealed="resilience_check.py",
        ),
    ]
    for stem in ("conventions", "critique", "state"):
        rows.append(_row(f"{stem}.json", "run", "contract", f"test-integration:{stem}", schema=stem, sealed="cli"))
    rows += [
        _row(
            "scenarios.json",
            "run",
            "contract",
            "test-integration:integration-test-plan",
            schema="scenario",
            sealed="cli",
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
        _row("exposure.html", "run", "rendering", "discover:exposure"),
        _row("resilience.html", "run", "rendering", "discover:resilience"),
        _row("run-report.html", "run", "rendering", "report:project"),
        _row(
            "dependencies.md",
            "run,published:docs/dependencies.md",
            "rendering",
            "discover:dependency-report",
            sealed="cli",
        ),
        _row(
            "journeys.md",
            "run,published:docs/journeys.md",
            "rendering",
            "test-integration:integration-test-plan",
            sealed="cli",
        ),
        _row("dedupe-plan.txt", "run", "index", "localization:backfill"),
        _row(
            "chaos-plan.json",
            "project:chaos",
            "contract",
            "test-integration:chaos-plan",
            schema="chaos-plan",
            derived=["resilience.json", "synthesis.json", "exposure.json", "profile.json"],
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
    ]
    return {row.key: row for row in rows}


TABLE: dict[str, Row] = _build_table()


# ---------- pure helpers ----------


def _now() -> datetime:
    return datetime.now(UTC)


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


def key_of_draft(file_name: str) -> tuple[str, str | None]:
    """``synthesis.<id>.draft.json`` is ``("synthesis.json", "<id>")``; any other name is ``(file_name, None)``."""
    match = _DRAFT_FILE.fullmatch(file_name)
    if match is None:
        return file_name, None
    return f"{match['stem']}.{match['ext']}", match["run_id"]


def is_draft(file_name: str) -> bool:
    return _DRAFT_FILE.fullmatch(file_name) is not None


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
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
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


def plugin_of(script: str | os.PathLike | None) -> str | None:
    """The plugin owning ``script``: ``<script's directory>/../.claude-plugin/plugin.json`` names it; else None."""
    if script is None:
        return None
    manifest = Path(script).resolve().parent.parent / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        return None
    try:
        name = json.loads(manifest.read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunFilesError(f"{manifest} is not a readable plugin manifest with a name: {exc}") from exc
    if not isinstance(name, str) or re.fullmatch(PLUGIN_PATTERN, name) is None:
        raise RunFilesError(f"{manifest} names the plugin {name!r}, which is not a valid plugin name")
    return name


# ---------- root and run directories ----------


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _vet_root(root: Path, target: Path | None, *, create: bool) -> Path:
    """Refuse a root that is a symlink, not a directory, another user's, or inside the target."""
    root = Path(root)
    if target is not None:
        real = Path(os.path.realpath(root))
        if _inside(real, target) or _inside(root.absolute(), target):
            raise RunFilesError(f"root {root} lies inside the target {target}; set TMPDIR outside the target")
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
        with contextlib.suppress(FileExistsError):
            os.mkdir(directory, 0o700)


def _resolve_ref(target: Path, ref: str | None, root: Path) -> tuple[dict | None, Path]:
    if ref is None:
        return None, target
    if re.fullmatch(REF_PATTERN, ref) is None:
        raise RunFilesError(f"ref {ref!r} is not a plain git ref name")
    commit = _git(target, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if commit is None:
        raise RunFilesError(f"ref {ref!r} does not name a commit in {target}")
    return {"name": ref, "commit": commit}, root / "snapshots" / commit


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
            os.link(tmp_name, path)
            os.unlink(tmp_name)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp_name)
        raise


def _dumps(document: dict, what: str) -> bytes:
    try:
        return (json.dumps(document, indent=2, allow_nan=False) + "\n").encode()
    except (ValueError, TypeError) as exc:
        raise RunFilesError(
            f"{what} cannot be written as JSON ({exc}); NaN, Infinity and non-JSON values are refused"
        ) from exc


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
    with contextlib.suppress(FileExistsError):  # another session of the same plugin recorded it first
        _write_atomic(record, _dumps(body, record.name), replace=False)


def open_run(target, *, skill: str, ref: str | None = None, script=None, root: Path | None = None) -> Run:
    """Create a run for ``target`` (default: the git top level of the cwd) and write its manifest."""
    _check_skill(skill)
    resolved = resolve_target(None if target is None else os.fspath(target), Path.cwd())
    base = _vet_root(root if root is not None else default_root(), resolved, create=True)
    ref_record, scan_root = _resolve_ref(resolved, ref, base)
    runs = base / "runs"
    with contextlib.suppress(FileExistsError):
        os.mkdir(runs, 0o700)
    _vet_private(runs)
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
    return run


def load_run(run_id: str, *, script=None, root: Path | None = None) -> Run:
    """The existing run ``run_id``; its manifest must be this resolver's layout and agree with its directory."""
    _check_run_id(run_id)
    base = _vet_root(root if root is not None else default_root(), None, create=False)
    if (base / "runs").is_dir():
        _vet_private(base / "runs")
    directory = base / "runs" / run_id
    manifest_path = directory / _manifest_name(run_id)
    remedy = "update the plugin or start a new run"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RunFilesError(f"run {run_id} has no manifest at {manifest_path}; {remedy}") from None
    except (OSError, ValueError) as exc:
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} is unreadable ({exc}); {remedy}") from exc
    if not isinstance(manifest, dict) or manifest.get("layout") != LAYOUT or manifest.get("run_id") != run_id:
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} is another layout or names another run; {remedy}")
    target_value, ref_record = manifest.get("target"), manifest.get("ref")
    if not isinstance(target_value, str) or not (ref_record is None or isinstance(ref_record, dict)):
        raise RunFilesError(f"run {run_id}: manifest {manifest_path} has a malformed target or ref; {remedy}")
    target = Path(target_value)
    if _inside(Path(os.path.realpath(base)), target):
        raise RunFilesError(f"root {base} lies inside the target {target}; set TMPDIR outside the target")
    scan_root = target
    if ref_record is not None:
        commit = ref_record.get("commit")
        if not isinstance(commit, str) or re.fullmatch(r"[0-9a-f]{7,64}", commit) is None:
            raise RunFilesError(f"run {run_id}: manifest {manifest_path} has a malformed ref commit; {remedy}")
        scan_root = base / "snapshots" / commit
    run = Run(run_id, directory, target, ref_record, scan_root, base)
    _record_plugin(run, script)
    return run


# ---------- paths ----------


def _project_data_dir(run: Run, area: str) -> Path:
    top = _git(run.target, "rev-parse", "--show-toplevel")
    project = Path(top) if top else run.target
    local = project / ".local"
    if not local.is_dir():
        common = _git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
        main_local = Path(common).parent / ".local" if common else None
        if main_local is not None and main_local.is_dir():
            local = main_local
    return local / area


def _directory_for(run: Run, row: Row) -> Path:
    home = _homes(row)[0]
    if home == "run":
        return run.directory
    if home.startswith("project:"):
        return _project_data_dir(run, home.removeprefix("project:"))
    raise RunFilesError(f"{row.key}: home {home!r} has no directory of its own")


def _mode_for(row: Row) -> int:
    return 0o600 if _homes(row)[0] == "run" else 0o644


def sealed_path(run: Run, key: str) -> Path:
    """The final path of ``key`` in ``run``; nothing is checked or created."""
    row = _lookup(key)
    return _directory_for(run, row) / _sealed_name(key, run.run_id)


def _draft_path(run: Run, key: str) -> Path:
    row = _lookup(key)
    return _directory_for(run, row) / _draft_name(key, run.run_id)


def _is_json(row: Row) -> bool:
    return row.key.endswith(".json")


def claim_draft(run: Run, key: str) -> Path:
    """Create the draft of ``key`` exclusively and return its path; a second claim in this run is refused."""
    row = _lookup(key)
    final = sealed_path(run, key)
    draft = _draft_path(run, key)
    if final.exists():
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


def _check_document(run: Run, row: Row, path: Path, text: str) -> None:
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise RunFilesError(
            f"run {run.run_id}: {path.name} is not valid JSON ({exc}); fix it or start a new run"
        ) from exc
    if not isinstance(document, dict):
        raise RunFilesError(f"run {run.run_id}: {path.name} is not a JSON object; fix it or start a new run")
    if row.kind == "tool":
        return
    found = document.get("run_id")
    if found is None:
        raise RunFilesError(f'run {run.run_id}: {path.name} has no run_id; add "run_id": "{run.run_id}"')
    if found != run.run_id:
        raise RunFilesError(
            f"run {run.run_id}: {path.name} carries run_id {found!r}, which belongs to another run; "
            f"it was copied from run {found}"
        )


def seal(run: Run, key: str, *, validated_by: str | None = None) -> Path:
    """Rename the draft of ``key`` to its final name once it parses and carries this run's id."""
    row = _lookup(key)
    if row.sealed_by not in ("cli", "script") and validated_by != row.sealed_by:
        raise RunFilesError(
            f"{key} is sealed by {row.sealed_by}, not by seal; run {row.sealed_by} with --run {run.run_id}"
        )
    draft, final = _draft_path(run, key), sealed_path(run, key)
    if not draft.is_file():
        raise RunFilesError(f"run {run.run_id}: there is no draft {draft.name} to seal; claim it first with draft")
    if _is_json(row):
        _check_document(run, row, draft, draft.read_text(encoding="utf-8"))
    if row.kind == "rendering":
        os.replace(draft, final)
        return final
    try:
        os.link(draft, final)
    except FileExistsError:
        raise RunFilesError(f"run {run.run_id}: {final.name} is already sealed; start a new run") from None
    os.unlink(draft)
    return final


# ---------- read and write ----------


def _read_sealed(run: Run, key: str) -> tuple[Row, Path, str]:
    row = _lookup(key)
    path = sealed_path(run, key)
    try:
        return row, path, path.read_text(encoding="utf-8")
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
    _check_document(run, row, path, text)
    return json.loads(text)


def read_text(run: Run, key: str) -> str:
    row = _lookup(key)
    if _is_json(row) and row.kind != "tool":
        raise RunFilesError(f"{key} is a JSON contract; use read_json so its run_id is checked")
    return _read_sealed(run, key)[2]


def _write(run: Run, row: Row, data: bytes, force: bool) -> Path:
    final = sealed_path(run, row.key)
    _mkdirs(final.parent)
    replace = force or row.kind == "rendering"
    try:
        _write_atomic(final, data, mode=_mode_for(row), replace=replace)
    except FileExistsError:
        raise RunFilesError(
            f"run {run.run_id}: {final.name} already exists; start a new run (force replaces it in a fix loop)"
        ) from None
    return final


def write_json(run: Run, key: str, document: dict, *, force: bool = False) -> Path:
    """Write ``document`` as ``key`` atomically, stamping ``run_id`` (tool formats keep their own content)."""
    row = _lookup(key)
    if not _is_json(row):
        raise RunFilesError(f"{key} is not a JSON file; use write_text")
    if not isinstance(document, dict):
        raise RunFilesError(f"{key}: the document must be a JSON object")
    body = dict(document)
    if row.kind != "tool":
        body["run_id"] = run.run_id
    return _write(run, row, _dumps(body, key), force)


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


def schema_path(run: Run, key: str) -> Path | None:
    """The schema file for ``key`` in its owner plugin's recorded contracts directory, or None."""
    row = _lookup(key)
    if row.schema is None:
        return None
    plugin = row.owner.split(":")[0]
    record = run.directory / f"plugin.{plugin}.{run.run_id}.json"
    try:
        contracts = Path(json.loads(record.read_text(encoding="utf-8"))["contracts_dir"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = contracts / f"{row.schema}.schema.json"
    return path if path.is_file() else None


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
    for verb, helptext in (
        ("path", "print the path of a sealed file"),
        ("draft", "claim a draft and print its path"),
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


def _run_verb(args: argparse.Namespace) -> int:
    script = __file__
    if args.verb == "open":
        _check_skill(args.skill)
        run = open_run(args.target, skill=args.skill, ref=args.ref, script=script)
        _emit(
            {
                "run_id": run.run_id,
                "directory": str(run.directory),
                "target": str(run.target),
                "ref": run.ref,
                "scan_root": str(run.scan_root),
            },
            sys.stdout,
        )
        return 0
    # Validate the id and the key before anything touches the filesystem.
    _check_run_id(args.run)
    if args.verb == "scratch":
        _check_skill(args.skill)
        target_arg, key = args.target, None
    else:
        if not 1 <= len(args.args) <= 2:
            raise RunFilesError("expected [target] key after the verb")
        key = args.args[-1]
        _lookup(key)
        target_arg = args.args[0] if len(args.args) == 2 else None
    given = resolve_target(target_arg, Path.cwd())
    run = load_run(args.run, script=script)
    if given != run.target:
        raise RunFilesError(f"run {run.run_id} belongs to target {run.target}, not {given}; start a new run for it")
    if args.verb == "scratch":
        print(scratch(run, args.skill.split(":", 1)[1]))
    elif args.verb == "draft":
        print(claim_draft(run, key))
    elif args.verb == "seal":
        print(seal(run, key))
    else:
        path = sealed_path(run, key)
        if not path.is_file():
            raise RunFilesError(
                f"run {run.run_id}: {path.name} is not sealed in this run; produce it or start a new run"
            )
        print(path)
    return 0


def _precheck_run(argv: list[str]) -> None:
    """Validate a ``--run`` value before the argument parser is built (building it already reads locale files)."""
    for index, word in enumerate(argv):
        if word == "--run":
            _check_run_id(argv[index + 1] if index + 1 < len(argv) else None)
        elif word.startswith("--run="):
            _check_run_id(word.removeprefix("--run="))


def main(argv: list[str] | None = None) -> int:
    try:
        argv = sys.argv[1:] if argv is None else argv
        _precheck_run(argv)
        args, extra = _build_parser().parse_known_args(argv)
        if args.verb in ("path", "draft", "seal"):
            # Positionals around --run: argparse cannot split "target --run id key", so take them by hand.
            args.args = [*args.args, *extra]
            extra = [word for word in args.args if word.startswith("-")]
        if extra:
            raise RunFilesError(f"unrecognized arguments: {' '.join(extra)}")
        return _run_verb(args)
    except RunFilesError as exc:
        _emit({"error": str(exc)}, sys.stderr)
        return 2
    except OSError as exc:
        _emit({"error": f"file system error: {exc}; fix the path or permissions, or start a new run"}, sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
