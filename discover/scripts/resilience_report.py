#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render a resilience contract as one offline HTML report.

Usage:
    uv run --script resilience_report.py RESILIENCE.json [--synthesis FILE --depscan FILE [--exposure FILE]]
        [--out FILE.html] [--title TEXT] [--open]

The default output is resilience.html beside the input. With --synthesis and
--depscan (given together) the contract is also run through the
resilience_check.py rules and the page says it passed; without them the page
says it was validated against the schema only. Exit 0 on success, 2 when an
input is unreadable, fails the resilience schema or (checked run) the checker,
or the output destination is unsafe; an existing output is then left
untouched. A failure prints one {"error": ...} JSON object on stderr.
"""

import json
import sys
import webbrowser
from pathlib import Path

from reportlib.inputs import ReportInputError, read_artifact
from reportlib.output import resolve_destination, write_report
from validate import CONTRACTS, validate

from jsonargs import JsonErrorParser
from resiliencelib.check import ScanRootMissing, check_documents
from resiliencelib.evidence import EvidenceError, read_json_with_sha256
from resiliencelib.modes import load_modes
from resiliencelib.render import render_resilience


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="resilience_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("contract", type=Path, help="resilience contract JSON")
    parser.add_argument("--synthesis", type=Path, help="synthesis document; with --depscan, check the contract first")
    parser.add_argument("--depscan", type=Path, help="depscan.py index; used with --synthesis")
    parser.add_argument("--exposure", type=Path, help="exposure synthesis (needs --synthesis and --depscan)")
    parser.add_argument("--out", type=Path, help="HTML destination (default: resilience.html beside the input)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    if (args.synthesis is None) != (args.depscan is None):
        parser.error("--synthesis and --depscan must be given together")
    if args.exposure is not None and args.synthesis is None:
        parser.error("--exposure needs --synthesis and --depscan")
    checked = args.synthesis is not None
    try:
        source = args.contract.expanduser()
        output = resolve_destination(args.out if args.out is not None else source.parent / "resilience.html", [source])
        artifact = read_artifact(source, "application/json")
        schema = json.loads((CONTRACTS / "resilience.schema.json").read_text(encoding="utf-8"))
        errors = validate(artifact.data, schema, base_dir=CONTRACTS)
        if errors:
            shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
            raise ReportInputError(f"{source}: does not match the resilience schema: {shown}")
        modes = load_modes()
        if checked:
            docs, digest = {}, None
            for label, path in (("synthesis", args.synthesis), ("scan", args.depscan), ("exposure", args.exposure)):
                if path is None:
                    continue
                try:
                    if label == "synthesis":
                        docs[label], digest = read_json_with_sha256(path.expanduser())
                    else:
                        docs[label] = json.loads(path.expanduser().read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:  # ValueError covers JSONDecodeError and UnicodeDecodeError
                    raise ReportInputError(f"unreadable {label} document: {path}: {exc}") from exc
            try:
                problems = check_documents(
                    artifact.data,
                    docs["synthesis"],
                    docs["scan"],
                    modes,
                    docs.get("exposure"),
                    synthesis_sha256=digest,
                )
            except (ScanRootMissing, EvidenceError) as exc:
                raise ReportInputError(f"{source}: cannot be checked: {exc}") from exc
            except (KeyError, TypeError, AttributeError) as exc:
                raise ReportInputError(
                    f"{source}: cannot be checked, malformed input (contract, synthesis or depscan index): {exc!r}"
                ) from exc
            if problems:
                shown = "; ".join(" ".join(p.split()) for p in problems[:5])
                raise ReportInputError(f"{source}: fails resilience_check.py ({len(problems)} errors): {shown}")
        html = render_resilience(artifact, modes, args.title, checked=checked)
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
