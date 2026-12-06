#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render a chaos test plan as one self-contained HTML report.

Reads one saved plan from the target's ``.local/chaos/``, refuses a plan that fails the schema or the cross-field
checker, and writes ``chaos-plan.<run_id>.html`` beside it. Nothing is executed and no asset is fetched. The plan is
project data: this needs only the plan, so it works after the run that generated it is gone.

Usage:
    uv run --script chaos_report.py [TARGET] [--run RUN_ID|latest] [--title TEXT] [--force]

Exit codes:
    0  the report was written (prints "Report saved: <path>").
    2  any failure (usage, unreadable or invalid plan, existing report without --force); exactly one
       {"error": ...} JSON object on stderr and nothing on stdout.
"""

import sys

import runfiles
from chaoslib.check import check_plan
from chaoslib.cli import ChaosError, JsonErrorParser, run_guarded
from chaoslib.methods import load_methods
from chaoslib.render import render_plan

PLAN_KEY = "chaos-plan.json"
REPORT_KEY = "chaos-plan.html"


def _parser() -> JsonErrorParser:
    parser = JsonErrorParser(prog="chaos_report.py", description="Render a chaos test plan as an HTML report.")
    parser.add_argument("target", nargs="?", default=None, help="the target holding .local/chaos (default: this one)")
    parser.add_argument("--run", default="latest", help="run id of the plan, or latest (the newest plan)")
    parser.add_argument("--title", metavar="TEXT", help="page title (default: from the plan's target)")
    parser.add_argument("--force", action="store_true", help="replace an existing report")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.title is not None and not args.title.strip():
        parser.error("--title must not be empty")
    target = runfiles.cli_target(args.target)
    plan = runfiles.read_project_json(target, PLAN_KEY, args.run)
    run_id = plan["run_id"]
    plan_name = runfiles.project_path(target, PLAN_KEY, run_id).name
    try:
        table = load_methods()
    except ValueError as exc:
        raise ChaosError(f"injection-method table: {exc}") from exc
    errors = check_plan(plan, table)
    if errors:
        shown = "; ".join(errors[:5]) + (f" (+{len(errors) - 5} more)" if len(errors) > 5 else "")
        raise ChaosError(f"plan: {plan_name}: the plan failed its check: {shown}")
    out = runfiles.project_path(target, REPORT_KEY, run_id)
    if out.exists() and not args.force:
        raise ChaosError(f"{out}: exists; pass --force to replace it")
    try:
        text = render_plan(plan, args.title)
    except ValueError as exc:
        raise ChaosError(f"plan: {plan_name}: {exc}") from exc
    out = runfiles.write_project_text_for(target, REPORT_KEY, run_id, text, force=True)
    print(f"Report saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(run_guarded(main))
