#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Build the resilience worklist from a synthesis document and a depscan.py index.

Read-only and deterministic: the same inputs always yield byte-identical
output. The rules (correlation, requirements, coverage) are in
resiliencelib/evidence.py.

Usage:
    uv run --script resilience_evidence.py SYNTHESIS.json DEPSCAN.json [--exposure FILE] [--indent N]
    python3 resilience_evidence.py SYNTHESIS.json DEPSCAN.json [--exposure FILE] [--indent N]   # fallback

Exit codes:
    0  the worklist JSON is on stdout
    2  an input is unreadable, stale (the scan predates the resilience scans),
       malformed, or for another target or ref; {"error": ...} on stderr
"""

import json
import sys

from jsonargs import JsonErrorParser
from resiliencelib.evidence import EvidenceError, build_worklist, read_json_with_sha256
from resiliencelib.modes import load_modes


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(prog="resilience_evidence.py", description="Build the resilience worklist.")
    parser.add_argument("synthesis", metavar="SYNTHESIS.json", help="synthesis contract document")
    parser.add_argument("depscan", metavar="DEPSCAN.json", help="depscan.py evidence index")
    parser.add_argument("--exposure", metavar="FILE", help="exposure synthesis whose required_for[] names journeys")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent; 0 for compact output")
    args = parser.parse_args(argv)

    paths = {"synthesis": args.synthesis, "scan": args.depscan}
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
        result = build_worklist(
            docs["synthesis"], docs["scan"], load_modes(), docs.get("exposure"), synthesis_sha256=digest
        )
    except EvidenceError as exc:
        return _fail(str(exc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input: {exc!r}")

    indent = args.indent if args.indent > 0 else None
    print(json.dumps(result, indent=indent, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
