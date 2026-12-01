#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Validate a resilience contract: schema, status floor, completeness and citations.

Read-only. Rebuilds the worklist from the synthesis document and the
depscan.py index, then checks the contract against it and against the files
under the index's scan_root (lines are counted; content is never printed).
The rules are in resiliencelib/check.py.

Usage:
    uv run --script resilience_check.py RESILIENCE.json SYNTHESIS.json DEPSCAN.json [--exposure FILE]
    python3 resilience_check.py RESILIENCE.json SYNTHESIS.json DEPSCAN.json [--exposure FILE]   # fallback

Exit codes:
    0  valid
    1  invalid; one "<finding id or $>: <rule>: <detail>" per line on stdout
    2  an input is unreadable, the worklist cannot be built, or scan_root no
       longer exists (re-run depscan.py --write); {"error": ...} on stderr
"""

import json
import sys
from pathlib import Path

from jsonargs import JsonErrorParser
from resiliencelib.check import check_contract
from resiliencelib.evidence import EvidenceError, build_worklist
from resiliencelib.modes import load_modes


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(prog="resilience_check.py", description="Validate a resilience contract.")
    parser.add_argument("contract", metavar="RESILIENCE.json", help="resilience contract document")
    parser.add_argument("synthesis", metavar="SYNTHESIS.json", help="synthesis contract document")
    parser.add_argument("depscan", metavar="DEPSCAN.json", help="depscan.py evidence index")
    parser.add_argument("--exposure", metavar="FILE", help="exposure synthesis whose required_for[] names journeys")
    args = parser.parse_args(argv)

    paths = {"contract": args.contract, "synthesis": args.synthesis, "scan": args.depscan}
    if args.exposure:
        paths["exposure"] = args.exposure
    docs = {}
    for label, path in paths.items():
        try:
            docs[label] = _load(path)
        except (OSError, ValueError) as exc:  # ValueError covers JSONDecodeError and UnicodeDecodeError
            return _fail(f"unreadable {label} document: {path}: {exc}")
    try:
        modes = load_modes()
        worklist = build_worklist(docs["synthesis"], docs["scan"], modes, docs.get("exposure"))
    except EvidenceError as exc:
        return _fail(str(exc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input: {exc!r}")

    scan_root = Path(worklist["scan_root"])
    if not scan_root.is_dir():
        return _fail(f"scan_root {str(scan_root)!r} no longer exists; re-run depscan.py --write to rebuild the index")
    try:
        errors = check_contract(docs["contract"], worklist, docs["scan"], scan_root, modes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed contract: {exc!r}")
    for error in errors:
        print(" ".join(error.split()))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
