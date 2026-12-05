#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6.0"]
# ///
"""Render the explicitly handed-in run outputs as one offline HTML report."""

import argparse
import json
import os
import sys
import traceback
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from runreport.inputs import InputSpec, load_bundle
from runreport.model import build_model
from runreport.output import resolve_destination, write_report
from runreport.render import render_report
from runreport.summaries import load_summaries, schema_errors, unresolved_cites


class _Usage(argparse.ArgumentParser):
    def error(self, message):
        json.dump({"error": f"usage: {message}"}, sys.stderr)
        sys.stderr.write("\n")
        sys.exit(2)


class _AddInput(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        namespace.specs.append([Path(values).expanduser(), None])


class _AddSchema(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if not namespace.specs:
            parser.error("--schema must follow the --input it validates")
        if namespace.specs[-1][1] is not None:
            parser.error("--schema given twice for one --input")
        namespace.specs[-1][1] = Path(values).expanduser()


_EPILOG = """\
Exit codes:
  Exit 0  The report was written; or, with --check-summaries, the summaries file is valid. Output on stdout.
  Exit 1  Only with --check-summaries: the summaries file is missing, unreadable, not JSON or schema-invalid.
          One {"errors": [...]} JSON line on stderr.
  Exit 2  A usage error; or an input, schema, OpenAPI file or destination that is unreadable or invalid.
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
    parser.set_defaults(specs=[])
    parser.add_argument("--input", action=_AddInput, metavar="FILE", help="a run output; repeatable")
    parser.add_argument("--schema", action=_AddSchema, metavar="FILE", help="schema for the preceding --input")
    parser.add_argument("--openapi", type=Path, help="the OpenAPI spec (JSON or YAML)")
    parser.add_argument("--summaries", type=Path, help="model-written summaries file")
    parser.add_argument("--out", type=Path, help="HTML destination (required unless --check-summaries)")
    parser.add_argument("--title", help="report title")
    parser.add_argument("--open", action="store_true", help="open the saved report in the default browser")
    parser.add_argument("--check-summaries", action="store_true", help="validate --summaries and write nothing")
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


def _run(argv: list[str] | None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.specs:
        parser.error("at least one --input is required")
    if args.check_summaries and args.summaries is None:
        parser.error("--check-summaries requires --summaries")
    if not args.check_summaries and args.out is None:
        parser.error("--out is required unless --check-summaries is given")
    specs = [InputSpec(path, schema) for path, schema in args.specs]
    openapi = args.openapi.expanduser() if args.openapi else None
    summaries = args.summaries.expanduser() if args.summaries else None
    try:
        if args.check_summaries:
            errors = schema_errors(summaries)
            if errors:
                json.dump({"errors": errors}, sys.stderr)
                sys.stderr.write("\n")
                return 1
            model = build_model(load_bundle(specs, openapi))
            print(json.dumps({"summaries": "valid", "unresolved_cites": unresolved_cites(summaries, model)}))
            return 0
        guarded = [s.path for s in specs] + [s.schema for s in specs if s.schema]
        guarded += [p for p in (openapi, summaries) if p is not None]
        output = resolve_destination(args.out, guarded)
        model = build_model(load_bundle(specs, openapi))
        html = render_report(model, load_summaries(summaries, model), args.title)
        write_report(output, html, guarded)
    except (OSError, ValueError, RuntimeError) as exc:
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
