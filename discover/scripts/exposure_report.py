#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render an exposure contract as one offline HTML report.

Usage:
    uv run --script exposure_report.py EXPOSURE.json [--out FILE.html] [--title TEXT] [--open]

The default output is exposure.html beside the input. The contract is validated against exposure.schema.json
first. The report is never written under the contract's scan root (its `target`). Exit 0 on success, 2 on any
failure, reported as one {"error": ...} JSON object on stderr; an existing output is then left untouched.
"""

import json
import sys
import webbrowser
from pathlib import Path

from profile_report import _destination, write_report
from reportlib.exposure import render_exposure
from reportlib.inputs import ReportInputError, read_artifact
from validate import CONTRACTS, resolve_refs, validate

from jsonargs import JsonErrorParser


def _outside_scan_root(output: Path, target: object) -> None:
    root = Path(str(target))
    if not root.is_absolute():
        return
    if output.is_relative_to(root.resolve()):
        raise ReportInputError(f"{output}: output is inside the scan root {root}; the report never writes there")


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="exposure_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("contract", type=Path, help="exposure contract JSON")
    parser.add_argument("--out", type=Path, help="HTML destination (default: exposure.html beside the input)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    try:
        source = args.contract.expanduser()
        artifact = read_artifact(source, "application/json")
        schema = resolve_refs(json.loads((CONTRACTS / "exposure.schema.json").read_text(encoding="utf-8")), CONTRACTS)
        errors = validate(artifact.data, schema, base_dir=CONTRACTS)
        if errors:
            shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
            raise ReportInputError(f"{source}: does not match the exposure schema: {shown}")
        output = _destination(args.out if args.out is not None else source.parent / "exposure.html", [source])
        _outside_scan_root(output, artifact.data["target"])
        html = render_exposure(artifact.data, args.title)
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
