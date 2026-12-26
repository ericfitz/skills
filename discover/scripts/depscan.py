#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Emit a deterministic JSON evidence index of a repository's dependencies.

Read-only: this walks and reads files. It resolves no names, opens no
sockets, boots no containers, and runs no build.

Usage:
    uv run --script depscan.py --run RUN_ID [--force]
    uv run --script depscan.py [PATH] [--indent N]
    python3 depscan.py ...   # fallback; no deps

--run scans the target (and, for a --ref run, the snapshot of the commit) that
`runfiles.py open` recorded for RUN_ID, writes the index as the run's depscan
file and prints that file's path. A run's scan is written once; --force
replaces it, unless the files changed and drafts were already written from it.
A path is refused with --run: the run names its target and ref.
--indent shapes the stdout index only; the run's file uses the resolver's format.
Without --run the index of the working tree goes to stdout (PATH
defaults to the git top level of the current directory) and nothing is written.

Exit codes:
    0  index emitted (possibly partial; see coverage.confidence)
    2  PATH is not a usable directory, or the run cannot be used
"""

import json
import sys

import runfiles
from depscanlib.report import build_scan
from depscanlib.run import RefError, prepare
from depscanlib.tree import refuse_rescan_under_drafts
from jsonargs import JsonErrorParser


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(prog="depscan.py", description="Emit a deterministic JSON dependency-evidence index.")
    parser.add_argument(
        "path", nargs="?", default=None, help="repo to scan (default: the git top level; not with --run)"
    )
    parser.add_argument("--json", action="store_true", help="emit JSON (default; accepted for explicitness)")
    parser.add_argument("--run", help="run id from `runfiles.py open`: scan its target and write its scan file")
    parser.add_argument("--force", action="store_true", help="replace the run's existing scan")
    parser.add_argument("--indent", type=int, default=2, help="stdout JSON indent; 0 for compact (ignored with --run)")
    args = parser.parse_args(argv)

    try:
        if args.run is not None:
            if args.path is not None:
                return _fail("a path is not accepted with --run: the run names its target and ref")
            run = runfiles.load_run(args.run, script=__file__)
            prepared = prepare(run)
            scan = build_scan(
                prepared.scan_root,
                target=run.target,
                ref=run.ref,
                refused=prepared.refused,
                run_id=run.run_id,
            )
            if args.force:
                refuse_rescan_under_drafts(run, scan)
            print(runfiles.write_json(run, "depscan.json", scan, force=args.force))
            return 0
        if args.force:
            return _fail("--force replaces a run's scan and needs --run")
        root = runfiles.cli_target(args.path)
    except (runfiles.RunFilesError, RefError) as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"file system error: {exc}")

    indent = args.indent if args.indent > 0 else None
    print(json.dumps(build_scan(root, target=root), indent=indent, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
