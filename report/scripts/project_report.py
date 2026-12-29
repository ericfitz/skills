#!/usr/bin/env -S uv run --no-config --locked --directory / --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6.0"]
# ///
"""Render a run's outputs as one offline HTML report in the run (run-report.<run_id>.html)."""

import argparse
import json
import os
import sys
import traceback
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import runfiles
from runreport.model import build_model
from runreport.render import render_report
from runreport.runinputs import SUMMARIES_KEY, load_run_bundle
from runreport.summaries import Prose, load_summaries, schema_errors, unresolved_cites

REPORT_KEY = "run-report.html"
SEALED_BY = "project_report.py"


class _Usage(argparse.ArgumentParser):
    def error(self, message):
        json.dump({"error": f"usage: {message}"}, sys.stderr)
        sys.stderr.write("\n")
        sys.exit(2)


_EPILOG = """\
The run holds the inputs: every sealed contract of the run, the chaos plan of this run in .local/chaos/, the
journeys document docs/journeys.md under the scan root (the snapshot for a --ref run), and the openapi_spec and
arazzo_spec files that .local/openapi/config.yaml names. Each contract is validated against the schema in the
directory its plugin's record in the run names; a contract whose plugin left no record is rendered "not validated".
--check-summaries validates the draft summaries.json of the run and seals it.

Exit codes:
  Exit 0  The report was written; or, with --check-summaries, the summaries file is valid and sealed.
  Exit 1  Only with --check-summaries: the summaries draft is missing, unreadable, not JSON, schema-invalid or
          carries no run_id of this run. One {"errors": [...]} JSON line on stderr; the draft stays a draft.
  Exit 2  A usage error; or a run, input, schema or spec that is missing, another run's or invalid.
          Nothing was written. One {"error": "..."} JSON line on stderr.

Set RUN_REPORT_TRACEBACK=1 to print the traceback of an exit-2 error raised while loading or rendering to stderr.
"""


def _parser() -> argparse.ArgumentParser:
    parser = _Usage(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "target", nargs="?", default=None, help="the project the run is for (default: the current repo)"
    )
    parser.add_argument("--cwd", metavar="DIR", help="the directory to work in (default: the current one)")
    parser.add_argument("--run", default="latest", help="run id, or latest (the newest run of the target; default)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="open the saved report in the default browser")
    parser.add_argument("--check-summaries", action="store_true", help="validate the draft summaries.json and seal it")
    return parser


def _traceback_wanted() -> bool:
    return os.environ.get("RUN_REPORT_TRACEBACK", "") not in ("", "0")


def _fail(message: str) -> int:
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _open_browser(output: Path) -> None:
    try:
        opened = webbrowser.open(output.as_uri())
    except Exception as exc:
        print(f"Warning: report saved, but browser opening failed: {exc}", file=sys.stderr)
        return
    if opened:
        print("Browser: opening requested successfully")
    else:
        print("Warning: report saved, but browser opening was unavailable or declined", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(argv)
    except SystemExit as exc:  # usage errors and --help exit from inside argparse
        return exc.code if isinstance(exc.code, int) else 2


def _summaries(run: runfiles.Run, model) -> Prose:
    """The run's sealed summaries; a draft is never read, and another run's file is an error."""
    if not runfiles.is_sealed(run, SUMMARIES_KEY):
        return Prose("absent")
    document = runfiles.read_json(run, SUMMARIES_KEY)  # refuses a summaries file of another run
    return load_summaries(json.dumps(document), model)


def _check_summaries(run: runfiles.Run) -> int:
    draft, sealed = runfiles.draft_path(run, SUMMARIES_KEY), runfiles.sealed_path(run, SUMMARIES_KEY)
    drafted = draft.exists()
    path = draft if drafted else sealed  # with no draft, the stored document is checked, not its copy
    if not drafted and not runfiles.is_sealed(run, SUMMARIES_KEY):
        errors = [f"run {run.run_id}: there is no draft {draft.name}; claim it with `runfiles.py draft` and write it"]
    else:
        try:
            # read once: what is checked below is what is sealed
            if drafted:
                text = runfiles.read_regular_text(path)
            else:
                text = runfiles.read_sealed_bytes(run, SUMMARIES_KEY).decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors = [f"{path}: cannot be read ({exc})"]  # the one read failed: nothing is checked or sealed from it
        else:
            errors = schema_errors(text)
            if not errors:
                try:
                    runfiles.check_document(run, runfiles.TABLE[SUMMARIES_KEY], path, text)
                except (runfiles.RunFilesError, OSError) as exc:
                    errors = [str(exc)]
    if errors:
        json.dump({"errors": errors}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    model = build_model(load_run_bundle(run))
    cites = unresolved_cites(text, model)
    if drafted:
        runfiles.seal(run, SUMMARIES_KEY, validated_by=SEALED_BY, text=text)
    print(json.dumps({"summaries": "valid", "unresolved_cites": cites}))
    return 0


def _run(argv: list[str] | None) -> int:
    args = _parser().parse_args(argv)
    try:
        runfiles.enter_project(args.cwd, __file__)
        target = runfiles.cli_target(args.target)
        run = runfiles.join_run(target, args.run, lacks=REPORT_KEY, kinds=("contract",), script=__file__)
        if args.check_summaries:
            return _check_summaries(run)
        model = build_model(load_run_bundle(run))
        html = render_report(model, _summaries(run, model), args.title)
        output = runfiles.write_text(run, REPORT_KEY, html)
    except (OSError, ValueError, RuntimeError, runfiles.RunFilesError) as exc:
        if _traceback_wanted():
            traceback.print_exc(file=sys.stderr)
        return _fail(str(exc))
    except Exception as exc:  # last resort: always one JSON error and exit 2; traceback only on request
        if _traceback_wanted():
            traceback.print_exc(file=sys.stderr)
        return _fail(f"unexpected {type(exc).__name__}: {exc}")
    print(f"Report saved: {output}")
    if not args.open:
        print("Browser: not requested")
    else:
        _open_browser(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
