#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Build the resilience worklist from the run's synthesis and depscan files.

Read-only toward the target and deterministic: the same inputs always yield byte-identical output. The rules
(correlation, requirements, coverage) are in resiliencelib/evidence.py.

Usage:
    python3 resilience_evidence.py --run RUN_ID [--indent N]
    python3 resilience_evidence.py --run RUN_ID [--indent N]   # fallback

Reads the run's sealed synthesis.json and depscan.json. Writes worklist.json in the resilience scratch
directory of the run (`runfiles.py scratch`), replacing a previous one, and prints its path.

Exit codes:
    0  the worklist is written and its path is on stdout
    2  an input is unreadable, stale (the scan predates the resilience scans), malformed or another run's, or the
       run is unusable; {"error": ...} on stderr and no worklist left behind
"""

import json
import sys

import runfiles
from depscanlib.tree import refuse_changed_tree
from jsonargs import JsonErrorParser
from resiliencelib.evidence import EvidenceError, build_worklist, load_run_inputs
from resiliencelib.modes import load_modes
from resiliencelib.scratch import write_scratch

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

        def build():
            synthesis, scan = load_run_inputs(run)
            refuse_changed_tree(run)
            return build_worklist(synthesis, scan, load_modes())

        path = write_scratch(run, WORKLIST, build, args.indent if args.indent > 0 else None)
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
