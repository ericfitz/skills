#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render a resilience contract as one offline HTML report.

Usage:
    uv run --script resilience_report.py RESILIENCE.json [--out FILE.html] [--title TEXT] [--open]

The default output is resilience.html beside the input. Exit 0 on success, 2
when the input is unreadable or fails the resilience schema or the output
destination is unsafe; an existing output is then left untouched. A failure
prints one {"error": ...} JSON object on stderr.
"""

import json
import sys
import webbrowser
from pathlib import Path

from profile_report import _destination, write_report
from reportlib.inputs import ReportInputError, read_artifact
from validate import CONTRACTS, validate

from jsonargs import JsonErrorParser
from resiliencelib.modes import load_modes
from resiliencelib.render import render_resilience


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="resilience_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("contract", type=Path, help="resilience contract JSON")
    parser.add_argument("--out", type=Path, help="HTML destination (default: resilience.html beside the input)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    try:
        source = args.contract.expanduser()
        output = _destination(args.out if args.out is not None else source.parent / "resilience.html", [source])
        artifact = read_artifact(source, "application/json")
        schema = json.loads((CONTRACTS / "resilience.schema.json").read_text(encoding="utf-8"))
        errors = validate(artifact.data, schema, base_dir=CONTRACTS)
        if errors:
            shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
            raise ReportInputError(f"{source}: does not match the resilience schema: {shown}")
        html = render_resilience(artifact, load_modes(), args.title)
        write_report(output, html, [source])
    except (OSError, ValueError, RuntimeError) as exc:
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
