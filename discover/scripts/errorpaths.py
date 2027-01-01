#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Follow each dependency's errors through the run's call graph to where nothing catches them (#204).

Read-only toward the target and deterministic: the same inputs always yield byte-identical output. The rules are in
resiliencelib/errorpaths.py.

Usage:
    python3 errorpaths.py --run RUN_ID

Reads the run's sealed synthesis.json and depscan.json and the call graph in its database. Writes errors.json in the
resilience scratch directory of the run, replacing a previous one, and prints its path.

Exit codes:
    0  errors.json is written and its path is on stdout
    2  an input is unreadable, stale, malformed or another run's, the run has no usable call graph, following
       the errors takes over 300 seconds or 2 GiB, or the run is unusable; {"error": ...} on
       stderr and no errors.json left behind
"""

import json
import sys

import runfiles
from depscanlib.tree import refuse_changed_tree
from jsonargs import JsonErrorParser
from resiliencelib.errorpaths import build_errors
from resiliencelib.evidence import EvidenceError, build_worklist, load_run_inputs
from resiliencelib.modes import load_modes
from resiliencelib.scratch import write_scratch


def _errors(run):
    synthesis, scan = load_run_inputs(run)
    refuse_changed_tree(run)
    worklist = build_worklist(synthesis, scan, load_modes())
    tables = runfiles.read_tables(run)
    if tables is None:
        if runfiles.is_sealed(run, "call-graph.json"):
            raise EvidenceError(f"run {run.run_id}: its call graph is of an earlier version; start a new run")
        raise EvidenceError(f"run {run.run_id}: it has no call graph; run discover:call-graph in this run first")
    return build_errors(synthesis, worklist, tables, run.scan_root)


def main(argv=None):
    parser = JsonErrorParser(prog="errorpaths.py", description="Follow dependency errors through the call graph.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)
    try:
        run = runfiles.load_run(args.run, script=__file__)
        print(write_scratch(run, "errors.json", lambda: _errors(run)))
        return 0
    except (runfiles.RunFilesError, EvidenceError) as exc:
        message = str(exc)
    except OSError as exc:
        message = f"file system error: {exc}"
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"malformed input: {exc!r}"
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
