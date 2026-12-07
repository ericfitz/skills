#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Generate or check a chaos test plan.

Read-only toward the analyzed repository's source: this reads the run's sealed contract files, builds the plan in
memory, and writes the plan as project data under the target's ``.local/chaos/``. It executes nothing against any
environment.

Usage:
    uv run --script chaos_plan.py generate [TARGET] --run RUN_ID [--profile NAME]
        [--accept-proposed MODE[,MODE...]]... [--force]
    uv run --script chaos_plan.py check [TARGET] [--run RUN_ID|latest]

``generate`` reads the run's sealed ``resilience.json`` and ``synthesis.json``, ``exposure.json`` when the run has
sealed it, and ``profile.json`` when sealed (else the profile NAME from ``.local/chaos/profiles/NAME.json``, which
becomes the run's ``profile.json``). A file that carries another run's id is refused. It writes
``.local/chaos/chaos-plan.<run_id>.json``. ``check`` reads only that plan (``--run`` defaults to the newest) and
works after the run is gone.

Exit codes:
    0  generate wrote the plan (one JSON summary line on stdout); check found no violation.
    1  check only: the plan is invalid; one violation per line on stdout.
    2  any failure (usage, unreadable, invalid or another run's input, existing plan without --force); exactly one
       {"error": ...} JSON object on stderr and nothing on stdout.
"""

import argparse
import contextlib
import json
import re
import subprocess
import sys
from pathlib import Path

import runfiles
from chaoslib.check import check_plan
from chaoslib.cli import ChaosError, JsonErrorParser, read_json_object, run_guarded
from chaoslib.generate import build_plan
from chaoslib.inputs import (
    STATUSES,
    read_exposure,
    read_profile,
    read_resilience,
    read_synthesis,
)
from chaoslib.methods import load_methods

PLAN_KEY = "chaos-plan.json"
PROFILE_KEY = "profile.json"


def _profile_name(value: str) -> str:
    """A profile is named, never pathed: checked in the parser, so nothing is read for a bad name."""
    if re.fullmatch(runfiles.PROFILE_PATTERN, value) is None:
        raise argparse.ArgumentTypeError(
            f"profile name {value!r} must be lower case letters, digits and hyphens, never a path"
        )
    return value


def _parser() -> JsonErrorParser:
    parser = JsonErrorParser(prog="chaos_plan.py", description="Generate or check a chaos test plan.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    gen = commands.add_parser("generate", help="build a plan from the run's sealed discover contracts")
    gen.add_argument("target", nargs="?", default=None, help="the run's target (default: the run's own)")
    gen.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    gen.add_argument(
        "--profile",
        type=_profile_name,
        metavar="NAME",
        help="environment profile NAME in .local/chaos/profiles/; it becomes the run's profile.json",
    )
    gen.add_argument(
        "--accept-proposed",
        action="append",
        default=[],
        metavar="MODES",
        help="proposed failure mode names to turn into scenarios; comma-separated; may repeat",
    )
    gen.add_argument("--force", action="store_true", help="replace an existing plan of this run")
    check = commands.add_parser("check", help="check a plan against the schema and the cross-field rules")
    check.add_argument("target", nargs="?", default=None, help="the target holding .local/chaos (default: this one)")
    check.add_argument("--run", default="latest", help="run id of the plan, or latest (the newest plan)")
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


def _profile(run, name: str | None) -> tuple[dict | None, dict | None]:
    """(profile, the named profile's document to seal): the run's sealed profile.json, or the named one."""
    sealed = runfiles.sealed_path(run, PROFILE_KEY).exists()
    if name is not None and sealed:
        raise ChaosError(
            f"run {run.run_id} already holds a sealed {PROFILE_KEY}, so --profile {name} cannot replace it; "
            "omit --profile to use the run's profile, or start a new run"
        )
    if name is not None:
        document = read_json_object(runfiles.profile_path(run.target, name), "profile")
        return read_profile(document), document  # a named file is the user's: it carries no run_id
    if sealed:
        return read_profile(runfiles.read_json(run, PROFILE_KEY), stamped=True), None
    return None, None


def _not_ignored(path: Path) -> bool:
    """True when git says ``path`` is in a repository and not ignored; false when it is ignored or git cannot say."""
    try:
        done = subprocess.run(["git", "-C", str(path.parent), "check-ignore", "-q", str(path)], capture_output=True)
    except OSError:
        return False
    return done.returncode == 1


def _generate(args, parser: JsonErrorParser) -> int:
    accept = _accepted(args.accept_proposed, parser)
    run = runfiles.load_run(args.run, script=__file__)
    if args.target is not None:
        given = runfiles.cli_target(args.target)
        if given != run.target:
            raise ChaosError(f"run {run.run_id} belongs to target {run.target}, not {given}; start a new run for it")
    resilience = read_resilience(runfiles.read_json(run, "resilience.json"))
    synthesis = read_synthesis(runfiles.read_json(run, "synthesis.json"))
    exposed = runfiles.sealed_path(run, "exposure.json").exists()
    exposure = read_exposure(runfiles.read_json(run, "exposure.json")) if exposed else None
    profile, named = _profile(run, args.profile)
    out = runfiles.sealed_path(run, PLAN_KEY)
    if out.exists() and not args.force:
        raise ChaosError(f"{out}: exists; pass --force to replace it (it may hold results an executor filled in)")
    table = _table()
    plan = build_plan(resilience, synthesis, exposure, profile, table, accept)
    errors = check_plan(plan, table)
    if errors:
        shown = "; ".join(errors[:3]) + (f" (+{len(errors) - 3} more)" if len(errors) > 3 else "")
        raise ChaosError(f"internal error: the generated plan failed its own check: {shown}")
    sealed_here = named is not None
    if sealed_here:
        runfiles.write_json(run, PROFILE_KEY, named)
    try:
        out = runfiles.write_project_json(run, PLAN_KEY, plan, force=args.force)
    except BaseException:
        # Leave no profile this invocation sealed, so the same command can run again, unless a plan now exists: an
        # overlapping invocation derived it from that profile. A failed unlink never replaces the original error.
        if sealed_here and not out.exists():
            with contextlib.suppress(OSError):
                runfiles.sealed_path(run, PROFILE_KEY).unlink(missing_ok=True)
        raise
    if _not_ignored(out):
        print(
            f"note: {out.parent} is not ignored by git, so the plan shows as an untracked file; "
            "add `.local/` to .gitignore if that is not wanted (this tool never edits it)",
            file=sys.stderr,
        )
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
    target = runfiles.cli_target(args.target)
    plan = runfiles.read_project_json(target, PLAN_KEY, args.run)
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
