#!/usr/bin/env python3
"""Copy the canonical resolver ``scripts/runfiles.py`` into each plugin that uses it (#156).

Plugins carry byte-identical copies at ``<plugin>/scripts/runfiles.py`` so each installs on its own. A copy is
written only when missing or different, so a second run changes nothing. ``--check`` writes nothing and exits 1
naming every copy that is missing or differs. ``--repo DIR`` points at another tree with the same layout.
"""

import argparse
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
        if not target.is_file():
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
    for plugin in PLUGINS:
        target = repo / copy_path(plugin)
        if any(line.startswith(f"{copy_path(plugin)}:") for line in bad):
            if not target.parent.is_dir():
                raise SystemExit(f"error: {target.parent} does not exist; is {plugin} a plugin of {repo}?")
            target.write_bytes(content)
            print(f"wrote {copy_path(plugin)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
