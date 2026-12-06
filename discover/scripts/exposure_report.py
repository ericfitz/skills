#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render the run's exposure contract as one offline HTML report.

Usage:
    uv run --script exposure_report.py --run RUN_ID [--title TEXT] [--open]

Reads the run's sealed exposure.json, validates it against exposure.schema.json and the exposure contract check
(cross-field consistency), and writes exposure.html in the run (path printed; a second run replaces it). The report
prints the run's id. Exit 0 on success, 2 on any failure, reported as one {"error": ...} JSON object on stderr; an
existing report is then left untouched.
"""

import json
import sys
import webbrowser

from reportlib.exposure import render_exposure
from reportlib.inputs import ReportInputError
from validate import CONTRACTS, resolve_refs, validate

import runfiles
from exposurelib.contract import check_contract
from jsonargs import JsonErrorParser

CONTRACT_KEY = "exposure.json"
REPORT_KEY = "exposure.html"


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="exposure_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    try:
        run = runfiles.load_run(args.run)
        data = runfiles.read_json(run, CONTRACT_KEY)
        schema = resolve_refs(json.loads((CONTRACTS / "exposure.schema.json").read_text(encoding="utf-8")), CONTRACTS)
        errors = validate(data, schema, base_dir=CONTRACTS)
        if errors:
            shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
            raise ReportInputError(f"{CONTRACT_KEY}: does not match the exposure schema: {shown}")
        problems = check_contract(data)
        if problems:
            raise ReportInputError(f"{CONTRACT_KEY}: fails the exposure contract check: " + "; ".join(problems[:5]))
        html = render_exposure(data, args.title)
        output = runfiles.write_text(runfiles.load_run(args.run, script=__file__), REPORT_KEY, html)
    except (runfiles.RunFilesError, OSError, ValueError, RuntimeError) as exc:
        json.dump({"error": str(exc)}, sys.stderr)
        sys.stderr.write("\n")
        return 2
    print(f"Report saved: {output}")
    if not args.open:
        print("Browser: not requested")
    else:
        try:
            opened = webbrowser.open(output.as_uri())
        except Exception as exc:
            print(f"Warning: report saved, but browser opening failed: {exc}", file=sys.stderr)
        else:
            if opened:
                print("Browser: opening requested successfully")
            else:
                print("Warning: report saved, but browser opening was unavailable or declined", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
