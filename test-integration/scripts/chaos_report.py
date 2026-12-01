#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render a chaos test plan as one self-contained HTML report.

Reads one saved plan JSON, refuses a plan that fails the schema or the cross-field checker, and writes one HTML
file outside the analyzed repository. Nothing is executed and no asset is fetched.

Usage:
    uv run --script chaos_report.py PLAN.json [--out FILE.html] [--title TEXT] [--force]

Exit codes:
    0  the report was written (prints "Report saved: <path>").
    2  any failure (usage, unreadable or invalid plan, refused output path, existing output without --force);
       exactly one {"error": ...} JSON object on stderr and nothing on stdout.
"""

import sys
from pathlib import Path

from chaoslib.check import check_plan
from chaoslib.cli import ChaosError, JsonErrorParser, destination, read_json_object, run_guarded, write_text_exclusive
from chaoslib.methods import load_methods
from chaoslib.render import render_plan

DEFAULT_NAME = "chaos-plan.html"


def _parser() -> JsonErrorParser:
    parser = JsonErrorParser(prog="chaos_report.py", description="Render a chaos test plan as an HTML report.")
    parser.add_argument("plan", metavar="PLAN.json")
    parser.add_argument("--out", metavar="FILE.html", help=f"output path (default: {DEFAULT_NAME} beside the plan)")
    parser.add_argument("--title", metavar="TEXT", help="page title (default: from the plan's target)")
    parser.add_argument("--force", action="store_true", help="replace an existing report")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.title is not None and not args.title.strip():
        parser.error("--title must not be empty")
    plan_path = Path(args.plan).absolute()
    plan = read_json_object(plan_path, "plan")
    try:
        table = load_methods()
    except ValueError as exc:
        raise ChaosError(f"injection-method table: {exc}") from exc
    errors = check_plan(plan, table)
    if errors:
        shown = "; ".join(errors[:5]) + (f" (+{len(errors) - 5} more)" if len(errors) > 5 else "")
        raise ChaosError(f"plan: {plan_path}: the plan failed its check: {shown}")
    out = Path(args.out).absolute() if args.out else plan_path.parent / DEFAULT_NAME
    out = destination(out, suffixes=(".html", ".htm"), target=plan["target"], inputs=[plan_path])
    try:
        text = render_plan(plan, args.title)
    except ValueError as exc:
        raise ChaosError(f"plan: {plan_path}: {exc}") from exc
    write_text_exclusive(out, text, force=args.force)
    print(f"Report saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(run_guarded(main))
