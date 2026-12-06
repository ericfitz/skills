#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Emit a deterministic JSON inventory of a repository.

Usage:
    uv run --script profile_inventory.py [PATH] [--json] [--indent N]
    python3 profile_inventory.py [PATH] [--json] [--indent N]   # fallback; no deps

PATH defaults to the git top level of the current directory (the directory itself outside git).

Exit codes:
    0  inventory emitted (possibly partial; see coverage_confidence)
    2  PATH is not a usable directory
"""

import json
import sys
from pathlib import Path

import runfiles
from inventorylib.report import build_inventory
from jsonargs import JsonErrorParser


def main(argv=None):
    parser = JsonErrorParser(
        prog="profile_inventory.py", description="Emit a deterministic JSON inventory of a repository."
    )
    parser.add_argument("path", nargs="?", default=None, help="repo root to inventory (default: the git top level)")
    parser.add_argument("--json", action="store_true", help="emit JSON (default; accepted for explicitness)")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent; 0 for compact output")
    args = parser.parse_args(argv)

    try:
        root = runfiles.resolve_target(args.path, Path("."))
    except runfiles.RunFilesError:
        json.dump({"error": f"not a directory: {args.path}"}, sys.stderr)
        sys.stderr.write("\n")
        return 2

    indent = args.indent if args.indent > 0 else None
    print(json.dumps(build_inventory(root), indent=indent, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
