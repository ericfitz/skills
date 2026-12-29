#!/usr/bin/env python3
"""Check a run's test-integration contract against its JSON schema and seal it (#217).

Usage: validate_contract.py <key> --run <id>

<key> is conventions.json, critique.json, state.json or scenarios.json. Exit 0 sealed (prints the path); 1 invalid,
with one {"errors": [...]} object on stderr, and the draft stays; 2 usage or read error, with one {"error": ...}
object on stderr.
"""

import json
import sys

import runfiles
from chaoslib.cli import ChaosError, JsonErrorParser, run_guarded
from chaoslib.schema import CONTRACTS, validate

NAME = "validate_contract.py"


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog=NAME)
    parser.add_argument("key")
    parser.add_argument("--run", required=True)
    args = parser.parse_args(argv)
    keys = sorted(key for key, row in runfiles.TABLE.items() if row.sealed_by == NAME)
    if args.key not in keys:
        raise ChaosError(f"{args.key!r} is not checked here; choose from: {', '.join(keys)}")
    row = runfiles.TABLE[args.key]
    run = runfiles.load_run(args.run, script=__file__)
    text = runfiles.read_draft(run, args.key)
    runfiles.check_document(run, row, runfiles.draft_path(run, args.key), text)
    schema = json.loads((CONTRACTS / f"{row.schema}.schema.json").read_text(encoding="utf-8"))
    errors = validate(runfiles.parse_json(text), schema)
    if errors:
        sys.stderr.write(json.dumps({"errors": errors}) + "\n")
        return 1
    print(runfiles.seal(run, args.key, validated_by=NAME, text=text))
    return 0


if __name__ == "__main__":
    sys.exit(run_guarded(main))
