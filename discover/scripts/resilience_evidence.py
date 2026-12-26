#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Build the resilience worklist from the run's synthesis and depscan files.

Read-only toward the target and deterministic: the same inputs always yield byte-identical output. The rules
(correlation, requirements, coverage) are in resiliencelib/evidence.py.

Usage:
    uv run --script resilience_evidence.py --run RUN_ID [--indent N]
    python3 resilience_evidence.py --run RUN_ID [--indent N]   # fallback

Reads the run's sealed synthesis.json and depscan.json, and synthesis.exposure.json when the run has sealed it
(its required_for[] journeys fill each item's journeys[]). Writes worklist.json in the resilience scratch
directory of the run (`runfiles.py scratch`), replacing a previous one, and prints its path.

Exit codes:
    0  the worklist is written and its path is on stdout
    2  an input is unreadable, stale (the scan predates the resilience scans), malformed or another run's, or the
       run is unusable; {"error": ...} on stderr and no worklist left behind
"""

import json
import os
import sys

import runfiles
from depscanlib.tree import refuse_changed_tree
from jsonargs import JsonErrorParser
from resiliencelib.evidence import EvidenceError, build_worklist, load_run_inputs
from resiliencelib.modes import load_modes

WORKLIST = "worklist.json"


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(prog="resilience_evidence.py", description="Build the resilience worklist.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent; 0 for compact output")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        path = runfiles.scratch(run, "resilience") / WORKLIST
        path.unlink(missing_ok=True)  # a failure below must not leave an earlier worklist to be mistaken for this one
        synthesis, scan, exposure = load_run_inputs(run)
        refuse_changed_tree(run)
        result = build_worklist(synthesis, scan, load_modes(), exposure)
        indent = args.indent if args.indent > 0 else None
        temporary = path.with_name(f".{WORKLIST}.{os.getpid()}.tmp")
        try:
            temporary.write_text(json.dumps(result, indent=indent, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    except (runfiles.RunFilesError, EvidenceError) as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"file system error: {exc}")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input: {exc!r}")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
