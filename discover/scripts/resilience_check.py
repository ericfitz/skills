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
       longer exists (start a new run: depscan.py --run); {"error": ...} on stderr
"""

import json
import sys

from jsonargs import JsonErrorParser
from resiliencelib.check import ScanRootMissing, check_documents
from resiliencelib.evidence import EvidenceError, read_json_with_sha256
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
    docs, digest = {}, None
    for label, path in paths.items():
        try:
            if label == "synthesis":
                docs[label], digest = read_json_with_sha256(path)
            else:
                docs[label] = _load(path)
        except (OSError, ValueError) as exc:  # ValueError covers JSONDecodeError and UnicodeDecodeError
            return _fail(f"unreadable {label} document: {path}: {exc}")
    try:
        errors = check_documents(
            docs["contract"],
            docs["synthesis"],
            docs["scan"],
            load_modes(),
            docs.get("exposure"),
            synthesis_sha256=digest,
        )
    except (ScanRootMissing, EvidenceError) as exc:
        return _fail(str(exc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input (contract, synthesis or depscan index): {exc!r}")
    for error in errors:
        print(" ".join(error.split()))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
