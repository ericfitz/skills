#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render saved profile contracts as one offline HTML report."""

import json
import sys
import webbrowser
from pathlib import Path

from reportlib.inputs import load_profile
from reportlib.output import resolve_destination, write_report
from reportlib.render import render_report

from jsonargs import JsonErrorParser


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(description=__doc__)
    parser.add_argument(
        "artifact_dir",
        type=Path,
        help="directory holding the four saved profile contracts and optionally personas.json, access-matrix.json",
    )
    parser.add_argument(
        "--support", type=Path, action="append", default=[], help="explicit JSON, text or Markdown file"
    )
    parser.add_argument("--out", type=Path, help="HTML destination (default: <artifact_dir>/project-report.html)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    try:
        artifact_dir = args.artifact_dir.expanduser()
        support = [path.expanduser() for path in args.support]
        inputs = [artifact_dir / f"{name}.json" for name in ("stack", "docs", "journeys", "topology")]
        inputs.extend(
            path for name in ("personas", "access-matrix") if (path := artifact_dir / f"{name}.json").exists()
        )
        inputs.extend(support)
        output = resolve_destination(args.out if args.out is not None else artifact_dir / "project-report.html", inputs)
        bundle = load_profile(artifact_dir, support)
        html = render_report(bundle, args.title)
        write_report(output, html, inputs)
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
