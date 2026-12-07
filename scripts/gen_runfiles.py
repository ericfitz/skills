#!/usr/bin/env python3
"""Copy the canonical resolver ``scripts/runfiles.py`` into each plugin that uses it (#156).

Plugins carry byte-identical copies at ``<plugin>/scripts/runfiles.py`` so each installs on its own. A copy is
written only when missing or different, so a second run changes nothing; a run killed midway leaves at most one
``.runfiles.py.staging`` beside a copy, which the next run overwrites by name. ``--check`` writes nothing and exits 1
naming every copy that is missing or differs. ``--repo DIR`` points at another tree with the same layout.
"""

import argparse
import os
import shutil
import sys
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
SYMLINK = "is a symlink; replace it with a regular file"
NOT_REGULAR = "is not a regular file; remove it"


def _write_atomically(target: Path, content: bytes) -> None:
    """Stage beside the copy and rename over it, so a final name never holds a partial file.

    The staged name is fixed (``.<name>.staging``), so a run killed midway leaves one file that the next run removes
    and rewrites by name. An existing copy's mode is kept.
    """
    staged = target.with_name(f".{target.name}.staging")
    try:
        staged.unlink(missing_ok=True)  # a killed run's leftover, whatever its mode
        staged.write_bytes(content)
        if target.exists():
            shutil.copymode(target, staged)
        os.replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def copy_path(plugin: str) -> Path:
    return Path(plugin) / "scripts" / "runfiles.py"


def _problems(repo: Path) -> tuple[bytes, list[str]]:
    source = repo / CANONICAL
    try:
        content = source.read_bytes()
    except OSError as exc:
        raise SystemExit(f"error: cannot read the canonical resolver {source}: {exc}") from exc
    bad = []
    for plugin in PLUGINS:
        target = repo / copy_path(plugin)
        if target.is_symlink():
            bad.append(f"{copy_path(plugin)}: {SYMLINK}")
        elif target.exists() and not target.is_file():
            bad.append(f"{copy_path(plugin)}: {NOT_REGULAR}")
        elif not target.exists():
            bad.append(f"{copy_path(plugin)}: missing")
        elif target.read_bytes() != content:
            bad.append(f"{copy_path(plugin)}: differs from {CANONICAL}")
    return content, bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 naming stale or missing copies")
    parser.add_argument("--repo", type=Path, default=REPO, help="repository root (default: this repository)")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    content, bad = _problems(repo)
    if args.check:
        for line in bad:
            print(line, file=sys.stderr)
        if bad:
            print("run: uv run scripts/gen_runfiles.py", file=sys.stderr)
        return 1 if bad else 0
    refused = [line for line in bad if line.endswith((SYMLINK, NOT_REGULAR))]
    if refused:
        raise SystemExit("error: nothing written; " + "; ".join(refused))
    for plugin in PLUGINS:
        target = repo / copy_path(plugin)
        if any(line.startswith(f"{copy_path(plugin)}:") for line in bad):
            if not target.parent.is_dir():
                raise SystemExit(f"error: {target.parent} does not exist; is {plugin} a plugin of {repo}?")
            _write_atomically(target, content)
            print(f"wrote {copy_path(plugin)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
