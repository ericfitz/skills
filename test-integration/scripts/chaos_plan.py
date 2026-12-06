#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Generate or check a chaos test plan.

Read-only toward the analyzed repository: this reads saved contract files, builds the plan in memory, and writes
one JSON file outside the repository. It executes nothing against any environment.

Usage:
    uv run --script chaos_plan.py generate --resilience RESILIENCE.json --synthesis SYNTHESIS.json
        [--exposure EXPOSURE.json] [--profile PROFILE.json] [--accept-proposed MODE[,MODE...]]...
        [--out PLAN.json] [--force]
    uv run --script chaos_plan.py check PLAN.json

Exit codes:
    0  generate wrote the plan (one JSON summary line on stdout); check found no violation.
    1  check only: the plan is invalid; one violation per line on stdout.
    2  any failure (usage, unreadable or invalid input, refused output path, existing output without --force);
       exactly one {"error": ...} JSON object on stderr and nothing on stdout.
"""

import json
import sys
from pathlib import Path

from chaoslib.check import check_plan
from chaoslib.cli import (
    ChaosError,
    JsonErrorParser,
    destination,
    read_json_object,
    read_json_object_with_sha256,
    run_guarded,
    write_text_exclusive,
)
from chaoslib.generate import build_plan
from chaoslib.inputs import (
    STATUSES,
    read_exposure,
    read_profile,
    read_resilience,
    read_synthesis,
    require_same_analysis,
)
from chaoslib.methods import load_methods

DEFAULT_NAME = "chaos-plan.json"


def _parser() -> JsonErrorParser:
    parser = JsonErrorParser(prog="chaos_plan.py", description="Generate or check a chaos test plan.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    gen = commands.add_parser("generate", help="build a plan from saved discover contracts")
    gen.add_argument("--resilience", required=True, metavar="FILE", help="resilience contract (resilience.json)")
    gen.add_argument("--synthesis", required=True, metavar="FILE", help="synthesis contract (synthesis.json)")
    gen.add_argument(
        "--exposure", metavar="FILE", help="exposure contract (exposure.json), not synthesis.exposure.json"
    )
    gen.add_argument("--profile", metavar="FILE", help="environment profile JSON supplied by the dev owner")
    gen.add_argument(
        "--accept-proposed",
        action="append",
        default=[],
        metavar="MODES",
        help="proposed failure mode names to turn into scenarios; comma-separated; may repeat",
    )
    gen.add_argument(
        "--out", metavar="PLAN.json", help=f"output path (default: {DEFAULT_NAME} beside the resilience file)"
    )
    gen.add_argument("--force", action="store_true", help="replace an existing plan")
    check = commands.add_parser("check", help="check a plan against the schema and the cross-field rules")
    check.add_argument("plan", metavar="PLAN.json")
    return parser


def _accepted(values: list[str], parser: JsonErrorParser) -> list[str]:
    names: list[str] = []
    for value in values:
        for name in value.split(","):
            name = name.strip()
            if not name:
                parser.error(f"--accept-proposed: empty failure mode name in {value!r}")
            names.append(name)
    return names


def _table() -> dict:
    try:
        return load_methods()
    except ValueError as exc:
        raise ChaosError(f"injection-method table: {exc}") from exc


def _generate(args, parser: JsonErrorParser) -> int:
    accept = _accepted(args.accept_proposed, parser)
    resilience_path = Path(args.resilience).absolute()
    inputs = {"resilience": resilience_path, "synthesis": Path(args.synthesis).absolute()}
    if args.exposure:
        inputs["exposure"] = Path(args.exposure).absolute()
    if args.profile:
        inputs["profile"] = Path(args.profile).absolute()
    resilience = read_resilience(read_json_object(inputs["resilience"], "resilience"))
    synthesis_doc, synthesis_sha256 = read_json_object_with_sha256(inputs["synthesis"], "synthesis")
    synthesis = read_synthesis(synthesis_doc)
    exposure = read_exposure(read_json_object(inputs["exposure"], "exposure")) if "exposure" in inputs else None
    profile = read_profile(read_json_object(inputs["profile"], "profile")) if "profile" in inputs else None
    require_same_analysis(
        resilience,
        synthesis,
        exposure,
        synthesis_sha256=synthesis_sha256,
        resilience_file=inputs["resilience"],
        synthesis_file=inputs["synthesis"],
    )
    out = Path(args.out).absolute() if args.out else resilience_path.parent / DEFAULT_NAME
    out = destination(out, suffixes=(".json",), target=resilience["target"], inputs=list(inputs.values()))
    table = _table()
    plan = build_plan(resilience, synthesis, exposure, profile, table, accept)
    errors = check_plan(plan, table)
    if errors:
        shown = "; ".join(errors[:3]) + (f" (+{len(errors) - 3} more)" if len(errors) > 3 else "")
        raise ChaosError(f"internal error: the generated plan failed its own check: {shown}")
    write_text_exclusive(out, json.dumps(plan, indent=2, sort_keys=True) + "\n", force=args.force)
    scenarios = plan["scenarios"]
    summary = {
        "plan": str(out),
        "scenarios": len(scenarios),
        "by_status": {status: sum(1 for s in scenarios if s["status"] == status) for status in STATUSES},
        "journey_ordering": plan["journey_ordering"]["available"],
        "skipped_proposed": [s["finding_id"] for s in plan["skipped_proposed"]],
        "unresolved_targets": sum(1 for s in scenarios for t in s["targets"] if t["unresolved"]),
        "no_injection_method": sum(1 for s in scenarios if s["no_injection_method"]),
    }
    print(json.dumps(summary))
    return 0


def _check(args) -> int:
    plan = read_json_object(Path(args.plan), "plan")
    errors = check_plan(plan, _table())
    for line in errors:
        print(line)
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _generate(args, parser)
    return _check(args)


if __name__ == "__main__":
    sys.exit(run_guarded(main))
