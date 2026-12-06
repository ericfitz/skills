#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render the run's resilience contract as one offline HTML report.

Usage:
    uv run --script resilience_report.py --run RUN_ID [--title TEXT] [--open]

Reads the run's sealed resilience.json, validates it against the resilience schema and runs it through the
resilience_check.py rules against the run's synthesis, scan and scan root, so the page can say it passed. Writes
resilience.html in the run (path printed; a second run replaces it). The report prints the run's id. Nothing is
written into the target. Exit 0 on success, 2 on any failure, reported as one {"error": ...} JSON object on
stderr; an existing report is then left untouched.
"""

import hashlib
import json
import sys
import webbrowser

from reportlib.inputs import Artifact, ReportInputError
from validate import CONTRACTS, validate

import runfiles
from jsonargs import JsonErrorParser
from resiliencelib.check import ScanRootMissing, check_documents
from resiliencelib.evidence import EvidenceError, load_run_inputs
from resiliencelib.modes import load_modes
from resiliencelib.render import render_resilience

CONTRACT_KEY = "resilience.json"
REPORT_KEY = "resilience.html"


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="resilience_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="request the default browser after successful generation")
    args = parser.parse_args(argv)
    try:
        run = runfiles.load_run(args.run, script=__file__)
        if not runfiles.sealed_path(run, CONTRACT_KEY).exists():
            raise ReportInputError(
                f"run {run.run_id}: {CONTRACT_KEY} is not sealed; check it first with "
                f"`resilience_check.py --run {run.run_id}`"
            )
        path = runfiles.sealed_path(run, CONTRACT_KEY)
        raw = runfiles.read_sealed_bytes(run, CONTRACT_KEY)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise runfiles.RunFilesError(
                f"run {run.run_id}: {path.name} is not UTF-8 ({exc}); start a new run"
            ) from exc
        runfiles.check_document(run, runfiles.TABLE[CONTRACT_KEY], path, text)  # refuses another run's file
        data = json.loads(text)
        artifact = Artifact(path.name, path, hashlib.sha256(raw).hexdigest(), "application/json", text, data)
        schema = json.loads((CONTRACTS / "resilience.schema.json").read_text(encoding="utf-8"))
        errors = validate(data, schema, base_dir=CONTRACTS)
        if errors:
            shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
            raise ReportInputError(f"{CONTRACT_KEY}: does not match the resilience schema: {shown}")
        modes = load_modes()
        synthesis, scan, exposure = load_run_inputs(run)
        try:
            problems = check_documents(data, synthesis, scan, modes, exposure, scan_root=run.scan_root)
        except (ScanRootMissing, EvidenceError) as exc:
            raise ReportInputError(f"{CONTRACT_KEY}: cannot be checked: {exc}") from exc
        except (KeyError, TypeError, AttributeError) as exc:
            raise ReportInputError(
                f"{CONTRACT_KEY}: cannot be checked, malformed input (contract, synthesis or depscan index): {exc!r}"
            ) from exc
        if problems:
            shown = "; ".join(" ".join(p.split()) for p in problems[:5])
            raise ReportInputError(f"{CONTRACT_KEY}: fails resilience_check.py ({len(problems)} errors): {shown}")
        html = render_resilience(artifact, modes, args.title, checked=True)
        output = runfiles.write_text(run, REPORT_KEY, html)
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
