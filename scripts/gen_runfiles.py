#!/usr/bin/env python3
"""Copy the resolver ``scripts/runfiles.py``, its tables and their shapes into each plugin that uses them (#156, #212).

Plugins carry byte-identical copies of ``FILES`` under ``<plugin>/scripts/`` so each installs on its own.
``scripts/runshapes.json`` is built here from the contract schema of every file a run's database stores (found by
``runfiles.TABLE``), and from ``scripts/run-schemas/`` for those without a contract. A copy is written only when
missing or different, so a second run changes nothing. Each process stages under its own name
(``.runfiles.py.<random>.staging``), so concurrent generators never collide and all end with byte-identical copies; a
run killed midway leaves one staging file, which a later run that writes that copy removes once it is older than 60
seconds (a younger one may belong to a live run and is left alone). ``--check`` writes nothing and exits 1
naming every file that is missing or differs. A schema construct storage does not support, or two names that map to
one, stops either mode. ``--repo DIR`` points at another tree with the same layout.
"""

import argparse
import json
import os
import secrets
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGINS = (
    "discover",
    "test-integration",
    "report",
    "test-api-workflows",
    "test-api-fuzzing",
    "dependencies",
    "localization",
)
CANONICAL = Path("scripts") / "runfiles.py"
SHAPES = Path("scripts") / "runshapes.json"
FILES = ("runfiles.py", "runtables.py", "runshapes.json")
# the resolver's own modules, before discover's copies of them, and the one $ref merge
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "discover" / "scripts")]
from validate import resolve_refs  # noqa: E402

import runfiles  # noqa: E402
import runtables  # noqa: E402

# what a shape keeps or, being the validators' business, may drop
_SCHEMA_KEYS = frozenset(
    (
        *("$schema", "title", "description", "type", "enum", "properties", "required", "items"),
        *("additionalProperties", "minItems", "maxItems", "minLength", "pattern"),
    )
)
STALE_STAGING_SECONDS = 60
SYMLINK = "is a symlink; replace it with a regular file"
NOT_REGULAR = "is not a regular file; remove it"


def _remove_stale_staging(target: Path) -> None:
    """Unlink sibling staging files (``.<name>.staging``, ``.<name>.<x>.staging``) older than 60 seconds."""
    cutoff = time.time() - STALE_STAGING_SECONDS
    patterns = (f".{target.name}.staging", f".{target.name}.*.staging")
    for leftover in (p for pattern in patterns for p in target.parent.glob(pattern)):
        try:
            if leftover.lstat().st_mtime < cutoff:
                leftover.unlink(missing_ok=True)
        except OSError:
            continue  # another generator removed or renamed it first


def _write_atomically(target: Path, content: bytes) -> None:
    """Stage beside the copy and rename over it, so a final name never holds a partial file.

    The staged name is per process (``.<name>.<random>.staging``), so concurrent generators do not collide; each
    renames a complete file over the copy and they all write the same bytes. Staging files older than 60 seconds
    (a killed run's, or the old fixed ``.<name>.staging``) are removed first; younger ones are left alone. An
    existing copy's mode is kept.
    """
    _remove_stale_staging(target)
    staged = target.with_name(f".{target.name}.{secrets.token_hex(4)}.staging")
    try:
        staged.write_bytes(content)
        if target.exists():
            shutil.copymode(target, staged)
        os.replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def copy_path(plugin: str, name: str = "runfiles.py") -> Path:
    return Path(plugin) / "scripts" / name


def _shape(schema: dict, where: str) -> dict:
    """``schema`` (its $refs resolved) reduced to what storage needs; SystemExit for a construct it cannot store."""

    def stop(reason: str) -> SystemExit:
        return SystemExit(f"error: {where}: {reason}, which the run database cannot store")

    if unknown := sorted(set(schema) - _SCHEMA_KEYS):
        raise stop(f"uses {', '.join(unknown)}")
    kind, enum = schema.get("type"), schema.get("enum")
    null = False
    if isinstance(kind, list):
        if len(kind) != 2 or kind[1] != "null":
            raise stop(f"has type {kind}")
        kind, null = kind[0], True
    if enum is not None:
        null = null or None in enum
        enum = [value for value in enum if value is not None]
        if kind not in (None, "string") or not all(isinstance(value, str) for value in enum):
            raise stop("has an enum that is not of strings")
        kind = "string"
    if kind not in ("object", "array", "string", "integer", "number", "boolean"):
        raise stop(f"has type {kind!r}")
    shape = {"type": kind}
    if null:
        shape["null"] = True
    if enum is not None:
        shape["enum"] = enum
    if kind == "array" and "items" in schema:
        shape["items"] = _shape(schema["items"], f"{where}[]")
    if kind == "object":
        extra = schema.get("additionalProperties")
        if "properties" in schema:
            if isinstance(extra, dict):
                raise stop("has both properties and additionalProperties")
            shape["properties"] = {name: _shape(sub, f"{where}.{name}") for name, sub in schema["properties"].items()}
            shape["required"] = schema.get("required", [])
        elif isinstance(extra, dict):
            shape["values"] = _shape(extra, f"{where}.*")
    return shape


def _schema_of(repo: Path, key: str) -> dict:
    row = runfiles.TABLE.get(key)
    if row is None or row.schema is None:
        path = repo / "scripts" / "run-schemas" / f"{key[: -len('.json')]}.schema.json"
    else:
        path = repo / row.owner.split(":")[0] / "references" / "contracts" / f"{row.schema}.schema.json"
    try:
        schema = resolve_refs(json.loads(path.read_text(encoding="utf-8")), path.parent)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"error: cannot read the schema of {key}, {path}: {exc}") from exc
    if row is not None and row.schema == "discovery":  # an envelope holds only its own category
        categories = schema["properties"]["categories"]
        own = key[: -len(".json")]
        schema["properties"]["categories"] = {**categories, "properties": {own: categories["properties"][own]}}
    return schema


def build_shapes(repo: Path) -> bytes:
    """``runshapes.json`` for the schemas of ``repo``: one line per stored key."""
    keys = [*(key for key, row in runfiles.TABLE.items() if runfiles.is_stored(row)), "run.json"]
    shapes = {key: _shape(_schema_of(repo, key), f"{key} $") for key in keys}
    try:
        made = runtables.declare(shapes)
    except ValueError as exc:
        raise SystemExit(f"error: {exc}") from exc
    # checked here, not at import: the shapes in place may be older than runtables.py
    for end in sorted({*runtables.FOREIGN_KEYS, *runtables.FOREIGN_KEYS.values()}):
        if end[1] not in made.columns.get(end[0], ()):
            raise SystemExit(f"error: runtables.FOREIGN_KEYS names {end[0]}.{end[1]}, which no schema has")
    lines = (f"{json.dumps(key)}: {json.dumps(shape, separators=(',', ':'))}" for key, shape in shapes.items())
    return ("{\n" + ",\n".join(lines) + "\n}\n").encode()


def _problems(repo: Path) -> tuple[dict[Path, bytes], list[str]]:
    """Every generated file's content by its path in ``repo``, and what is wrong with those there now."""
    contents = {}
    for name in FILES[:-1]:
        source = repo / "scripts" / name
        try:
            contents[name] = source.read_bytes()
        except OSError as exc:
            raise SystemExit(f"error: cannot read the canonical resolver {source}: {exc}") from exc
    contents[SHAPES.name] = build_shapes(repo)
    wanted = {SHAPES: contents[SHAPES.name]}
    wanted.update({copy_path(plugin, name): contents[name] for plugin in PLUGINS for name in FILES})
    bad = []
    for path, content in wanted.items():
        target = repo / path
        if target.is_symlink():
            bad.append(f"{path}: {SYMLINK}")
        elif target.exists() and not target.is_file():
            bad.append(f"{path}: {NOT_REGULAR}")
        elif not target.exists():
            bad.append(f"{path}: missing")
        elif target.read_bytes() != content:
            source = "the schemas" if path == SHAPES else f"scripts/{path.name}"
            bad.append(f"{path}: differs from {source}")
    return wanted, bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 naming stale or missing copies")
    parser.add_argument("--repo", type=Path, default=REPO, help="repository root (default: this repository)")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    wanted, bad = _problems(repo)
    if args.check:
        for line in bad:
            print(line, file=sys.stderr)
        if bad:
            print("run: uv run scripts/gen_runfiles.py", file=sys.stderr)
        return 1 if bad else 0
    refused = [line for line in bad if line.endswith((SYMLINK, NOT_REGULAR))]
    if refused:
        raise SystemExit("error: nothing written; " + "; ".join(refused))
    for path, content in wanted.items():
        target = repo / path
        if any(line.startswith(f"{path}:") for line in bad):
            if not target.parent.is_dir():
                raise SystemExit(f"error: {target.parent} does not exist; is {path.parts[0]} a plugin of {repo}?")
            _write_atomically(target, content)
            print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
