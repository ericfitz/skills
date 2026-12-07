#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Derive the synthesis contract's health[] from depgraph.py's output.

Read-only and deterministic: the same depgraph document always yields byte-identical output. The rules are in
depgraphlib/health.py; synthesize's SKILL.md says which fields the skill may refine afterwards.

Usage:
    uv run --script health.py --run RUN_ID [--indent N]
    python3 health.py --run RUN_ID [--indent N]   # fallback; no deps

Reads `depgraph.json` from the run's `synthesize` scratch directory, where depgraph.py wrote it, and writes
`health.json` beside it (replaced on a second run); the path is printed.

Exit codes:
    0  {"health": [...], "unattached": [...]} written
    2  the run or the depgraph document was unusable (depgraph.py was not run for this run, or the file is not a
       depgraph.py document: missing `inventory` or `graph`, or a malformed entry), or a package's
       `details.loading_sites` evidence is not `file:line`
"""

import json
import sys

import stagedwrite
from depgraph import GRAPH_KEY, graph_path

import runfiles
from depgraphlib.health import InvalidLoadingSiteError, derive_health
from jsonargs import JsonErrorParser

HEALTH_KEY = "health.json"


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(prog="health.py", description="Derive health[] from depgraph.py output.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent; 0 for compact output")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        source = graph_path(run)
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    try:
        with open(source, encoding="utf-8") as f:
            result = derive_health(json.load(f))
    except FileNotFoundError:
        return _fail(f"run {run.run_id}: {GRAPH_KEY} is missing; run depgraph.py --run {run.run_id} first")
    except (OSError, json.JSONDecodeError) as exc:
        return _fail(f"unreadable document: {source}: {exc}")
    except InvalidLoadingSiteError as exc:
        return _fail(f"invalid loading site: {exc}")
    except (KeyError, TypeError, AttributeError) as exc:
        return _fail(f"not a depgraph.py document: {exc!r}")

    indent = args.indent if args.indent > 0 else None
    out = source.parent / HEALTH_KEY
    try:
        stagedwrite.write_text(out, json.dumps(result, indent=indent, sort_keys=True) + "\n")
    except OSError as exc:
        return _fail(f"cannot write {HEALTH_KEY}: {exc}")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
