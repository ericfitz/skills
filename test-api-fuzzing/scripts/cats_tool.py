#!/usr/bin/env -S uv run --no-config --locked --directory / --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""CATS fuzzing toolkit: run, parse, classify, query and report API fuzz results."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catslib import report as reporting
from catslib import results
from catslib.classify import ClassifyError, classify_db
from catslib.config import (
    INITIAL_RULES_YAML,
    Config,
    ConfigError,
    load_config,
    render_init_config,
)
from catslib.parse import DEFAULT_SECRET_HEADERS, parse_report
from catslib.results import ResultsError
from catslib.rules import RuleError, load_rules
from catslib.runner import (
    FixtureError,
    HookError,
    PreflightError,
    RunResult,
    checks,
    execute,
    prune_leftovers,
    prune_orphan_reports,
    prune_run_dbs,
    spared_orphans,
    spared_runs,
)

import runfiles

DEFAULT_SERVER = "http://localhost:8080"
DEFAULT_RULES = "test/cats/false-positives.yaml"
DEFAULT_TOKEN_CMD = "echo REPLACE_ME"

# Tried in order; the first pattern that yields any match decides the outcome (one
# match: use it; several: ambiguous, stop and ask for --spec). Later patterns are
# only tried if an earlier one matched nothing at all. Deliberately stack-agnostic —
# no project-specific directory names (e.g. a source repo's own schema-folder
# convention) belong in this list.
SPEC_GLOB_PATTERNS = (
    "openapi.json",
    "openapi.yaml",
    "api/openapi*.json",
    "api/openapi*.yaml",
    "docs/openapi*.json",
    "docs/openapi*.yaml",
)

DELTA_CAP = 20


def print_table(headers: list[str], rows: Sequence[Sequence[object]]) -> None:
    """Print rows as a column-aligned table with header and separator."""
    if not rows:
        print("  (no results)")
        return
    widths = [len(h) for h in headers]
    str_rows = [[str(v) for v in row] for row in rows]
    for row in str_rows:
        for i, val in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], len(val))
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * w for w in widths]))
    for row in str_rows:
        print(fmt.format(*row))


def _human_bytes(n: int) -> str:
    """Format a byte count as e.g. '4.2 GB' (binary units, one decimal place)."""
    if n < 1024:
        return f"{n} B"
    size = float(n)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
    return f"{size:.1f} TB"  # unreachable, satisfies static analysis


def _print_capped(label: str, items: list[str], cap: int = DELTA_CAP) -> None:
    if not items:
        return
    print(f"{label} ({len(items)}):")
    for item in items[:cap]:
        print(f"  {item}")
    if len(items) > cap:
        print(f"  ... and {len(items) - cap} more")


def _config_path(root: Path) -> Path:
    return runfiles.local_dir(root, "cats") / "config.yaml"


def _note_unignored(directory: Path) -> None:
    if runfiles.not_ignored(directory):
        print(
            f"note: {directory} is not ignored by git, so results show as untracked files; "
            "add `.local/` to .gitignore if that is not wanted (this tool never edits it)",
            file=sys.stderr,
        )


def load() -> Config:
    """Load the config of the project root (the git top level, never the working directory), or exit 2."""
    root = runfiles.cli_target(None)
    path = _config_path(root)
    if not path.is_file():
        print(
            f"No .local/cats/config.yaml for {root}. Run /test-api-fuzzing:init to create one.",
            file=sys.stderr,
        )
        sys.exit(2)
    return load_config(path, repo_root=root)


def open_results_db(path: Path) -> sqlite3.Connection:
    """Open a CATS results database read-only, or exit 2 with a clean message.

    `results.resolve` only checks that a regular file of the right name exists — a stale,
    truncated, or plain-wrong database still reaches here. Without this guard, the
    first query against it (in `query`, `report`, or the post-`run` summary) would
    surface as a raw sqlite3 traceback instead of an actionable message; read-only
    mode additionally means a destructive `--sql` (e.g. `DROP TABLE tests`) fails
    the same clean way instead of corrupting a database — possibly the shared
    `latest.db` — that other commands depend on.
    """
    try:
        # read_only_uri percent-encodes reserved characters and adds immutable=1 only for a finished run.
        conn = sqlite3.connect(results.read_only_uri(path), uri=True)
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as exc:
        print(f"{path}: not a valid CATS results database ({exc})", file=sys.stderr)
        sys.exit(2)
    if "run_meta" not in tables:
        conn.close()
        print(
            f"{path}: no run_meta table — not created by catslib.parse.create_schema",
            file=sys.stderr,
        )
        sys.exit(2)
    return conn


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------


def _discover_spec(repo_root: Path, *, non_interactive: bool) -> str:
    for pattern in SPEC_GLOB_PATTERNS:
        matches = sorted(repo_root.glob(pattern))
        if len(matches) == 1:
            return matches[0].relative_to(repo_root).as_posix()
        if len(matches) > 1:
            print("Multiple OpenAPI spec candidates found:", file=sys.stderr)
            for m in matches:
                print(f"  {m.relative_to(repo_root).as_posix()}", file=sys.stderr)
            print("Pass --spec to choose one.", file=sys.stderr)
            sys.exit(2)

    tried = ", ".join(SPEC_GLOB_PATTERNS)
    if non_interactive:
        print(
            f"No OpenAPI spec found automatically (tried: {tried}). Pass --spec explicitly.",
            file=sys.stderr,
        )
        sys.exit(2)

    prompt = (
        f"No OpenAPI spec found automatically (tried: {tried}).\n"
        "Enter the path to your spec, relative to the repo root: "
    )
    while True:
        spec = input(prompt).strip()
        if not spec:
            print("No spec path entered.", file=sys.stderr)
            sys.exit(2)
        if (repo_root / spec).exists():
            return spec
        print(f"{repo_root / spec} does not exist. Try again, or Ctrl-C to cancel.", file=sys.stderr)
        prompt = "Enter the path to your spec, relative to the repo root: "


def _project_flag_file(repo_root: Path, value: str, label: str) -> None:
    """Refuse an empty value, one outside the repository, or one that is the repository's top level itself."""
    if not value.strip():
        raise runfiles.RunFilesError(f"{label} is empty; give a file path relative to the repository's top level")
    path = runfiles.project_file(repo_root, value, label=label)
    if path.resolve() == repo_root.resolve():
        raise runfiles.RunFilesError(
            f"{label} is {value!r}, the repository's top level itself; give a file path inside it"
        )


def cmd_init(args: argparse.Namespace) -> None:
    repo_root = runfiles.cli_target(None)
    config_path = _config_path(repo_root)

    if config_path.exists() and not args.force:
        print(f"{config_path} already exists; pass --force to overwrite.")
        sys.exit(0)

    if args.spec is not None:
        _project_flag_file(repo_root, args.spec, "--spec")
    rules = args.rules
    _project_flag_file(repo_root, rules, "--rules")
    spec = args.spec if args.spec is not None else _discover_spec(repo_root, non_interactive=args.non_interactive)
    server = args.server
    health_url = args.health_url or server

    config_text = render_init_config(
        spec=spec,
        server=server,
        health_url=health_url,
        rules=rules,
    )
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(config_text)
    print(f"Wrote {config_path}")

    rules_path = repo_root / rules
    if rules_path.exists():
        print(f"Rules file already exists, left untouched: {rules_path}")
    else:
        rules_path.parent.mkdir(parents=True, exist_ok=True)
        rules_path.write_text(INITIAL_RULES_YAML)
        print(f"Wrote {rules_path}")

    results_path = config_path.parent / "results"
    results_path.mkdir(parents=True, exist_ok=True)
    _note_unignored(results_path)

    print()
    print(
        f"IMPORTANT: identities.default.token_cmd is a placeholder ({DEFAULT_TOKEN_CMD!r}). "
        "Nothing will work — not even `doctor`'s health check working around it — "
        "until you replace it with a real command that prints a bearer token on stdout."
    )


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> None:
    """Print every environment check runner.checks() knows about, ✓ or ✗, and
    exit 1 if any failed. Deliberately does NOT call runner.preflight() — that
    function is fail-fast (raises on the first failing check) by design for
    `run`, so it physically cannot produce a full report. Both this and
    `preflight` are built from the same `runner.checks()` so they can't drift on
    wording or on what counts as "ready"."""
    config = load()
    all_ok = True
    for name, passed, detail in checks(config):
        mark = "✓" if passed else "✗"
        print(f"{mark} {name}: {detail}")
        all_ok = all_ok and passed

    sys.exit(0 if all_ok else 1)


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def _print_run_summary(result: RunResult) -> None:
    print(f"run_id: {result.run_id}")
    print(f"db: {result.db_path}")

    if result.parse_stats is None:
        print("(parse skipped; no result summary available)")
        return

    print(
        f"parsed: {result.parse_stats.processed} processed, "
        f"{result.parse_stats.skipped} skipped, {result.parse_stats.errors} errors"
    )

    # Derived from reporting.summary() rather than its own queries so the printed
    # summary and the HTML report can't drift on the same numbers (they briefly
    # did: this used to run a top-10, no-fuzzer-column path query while report.py
    # ran a top-25 query with GROUP_CONCAT(DISTINCT fuzzer)). Trimmed to the
    # summary's top 10 paths here, dropping the fuzzer column, purely for
    # terminal width — the underlying data is the one true_positives_by_path list.
    data = reporting.summary(result.db_path)

    print("\nResults by type:")
    print_table(
        ["result", "count"],
        sorted(data["by_result"].items(), key=lambda kv: kv[1], reverse=True),
    )

    print(f"\nFalse positives: {data['false_positive_total']}")

    print("\nTop 10 true-positive paths:")
    print_table(
        ["path", "count"],
        [(r["path"], r["count"]) for r in data["true_positives_by_path"][:10]],
    )


def cmd_run(args: argparse.Namespace) -> None:
    config = load()
    result = execute(
        config,
        identity_name=args.identity,
        path_filter=args.path,
        rate=args.rate,
        blackbox=args.blackbox,
        skip_seed=args.skip_seed,
        skip_parse=args.skip_parse,
        allow_port_forward=args.allow_port_forward,
        no_prune=args.no_prune,
    )
    _print_run_summary(result)

    if result.connection_errors is not None and result.total_tests:
        pct = 100.0 * result.connection_errors / result.total_tests
        print(f"\nConnection errors (code 953/999): {result.connection_errors} / {result.total_tests} ({pct:.2f}%)")

    if result.unauthenticated is not None and result.total_tests:
        pct = 100.0 * result.unauthenticated / result.total_tests
        print(f"Unauthenticated (non-false-positive 401): {result.unauthenticated} / {result.total_tests} ({pct:.2f}%)")

    if result.dead_fixtures:
        print(f"Fixtures destroyed by this campaign: {len(result.dead_fixtures)} (see RUN INVALID below)")

    if result.pruned:
        print(
            f"\nPruned {len(result.pruned)} old run database(s), reclaimed "
            f"{_human_bytes(result.pruned_bytes)} (keep_runs: {config.keep_runs})"
        )

    if result.pruned_reports:
        print(f"Removed {len(result.pruned_reports)} raw report(s) of runs without a database")

    _note_unignored(config.results_dir)

    reasons = result.contamination_reasons
    if reasons:
        detail = "\n".join(f"  - {reason}" for reason in reasons)
        print(
            f"\nRUN INVALID:\n{detail}\n"
            "Per-rule and per-path conclusions from this run are meaningless. "
            f"{result.db_path} was NOT made latest.db. Fix the cause and re-run.",
            file=sys.stderr,
        )
        sys.exit(3)

    sys.exit(result.cats_exit_code)


# ---------------------------------------------------------------------------
# prune
# ---------------------------------------------------------------------------


def _tree_size(path: Path) -> int:
    """The sum of the sizes of the files under *path*; links are counted as links and never followed."""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def cmd_prune(args: argparse.Namespace) -> None:
    """Standalone pruning of old run databases, of raw reports without a database, and of the leftovers of an
    interrupted prune (orphan `-wal`/`-shm` files and HTML reports, #182), outside a `run` invocation.

    Uses the same candidate regex and latest.db-target protection as the
    pruning `run` does automatically after a successful campaign (see
    `runner.prune_run_dbs` and `runner.prune_orphan_reports`) — this is just
    a manually-triggered pass over whatever `results_dir` already holds.
    """
    config = load()
    keep = args.keep if args.keep is not None else config.keep_runs

    # Always preview first (dry_run=True never deletes) so file sizes can be
    # stat'd while the candidates still exist — once the real pass unlinks
    # them there is nothing left to stat. One clock for every pass, so they
    # agree on which runs are old enough to prune.
    now = time.time()
    planned = prune_run_dbs(config.results_dir, keep, dry_run=True, now=now)
    sizes: dict[Path, int] = {}
    for p in planned:
        try:
            sizes[p] = p.stat().st_size
        except OSError:
            sizes[p] = 0

    planned_reports = prune_orphan_reports(config.results_dir, keep, dry_run=True, now=now)
    report_sizes = {p: _tree_size(p) for p in planned_reports}

    deleted = planned if args.dry_run else prune_run_dbs(config.results_dir, keep, now=now)
    deleted_reports = planned_reports if args.dry_run else prune_orphan_reports(config.results_dir, keep, now=now)
    # Like the passes above, disabled by keep_runs <= 0. One call: under --dry-run it only lists.
    deleted_leftovers = prune_leftovers(config.results_dir, now=now, dry_run=args.dry_run) if keep > 0 else []
    spared = [
        *spared_runs(config.results_dir, keep, now=now),
        *spared_orphans(config.results_dir, keep, now=now),
    ]

    if not deleted and not deleted_reports and not deleted_leftovers:
        note = f"; {len(spared)} run(s) spared as possibly in progress" if spared else ""
        print(f"Nothing to prune (keep_runs: {keep}{note}).")
        return

    verb = "Would delete" if args.dry_run else "Deleted"
    for p in deleted:
        print(f"{verb} {p.name} ({_human_bytes(sizes.get(p, 0))})")
    if deleted:
        total_bytes = sum(sizes.get(p, 0) for p in deleted)
        print(f"\nTotal: {len(deleted)} database(s), {_human_bytes(total_bytes)} (keep_runs: {keep})")
    for p in deleted_reports:
        print(f"{verb} {p.name} ({_human_bytes(report_sizes.get(p, 0))})")
    if deleted_reports:
        report_bytes = sum(report_sizes.get(p, 0) for p in deleted_reports)
        print(
            f"\nTotal: {len(deleted_reports)} raw report(s) without a database, "
            f"{_human_bytes(report_bytes)} (keep_runs: {keep})"
        )
    if deleted_leftovers:
        print(f"\n{verb} {len(deleted_leftovers)} leftover file(s) of an interrupted prune:")
        for p in deleted_leftovers:
            print(f"  {p.name}")


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------


def cmd_parse(args: argparse.Namespace) -> None:
    """Parse the retained raw report of run ``--run`` into a new run and database (a rerun is a new run)."""
    config = load()
    source = results.check_run_arg(args.run)
    if source == "latest":
        raise ResultsError(
            "parse --run needs a run id, not 'latest': give the id of the run whose raw report to parse "
            f"(for example {runfiles.EXAMPLE_RUN_ID}); nothing was read or written"
        )
    report_dir = results.raw_dir(config.repo_root, source)
    if not report_dir.is_dir():
        raise ResultsError(
            f"Report directory not found: {report_dir}. A run leaves its raw report only with "
            "`retain_raw_report: true`, with `run --skip-parse`, or after a failed parse."
        )

    tracked = results.tracked_in(report_dir)
    if tracked is not None:
        raise ResultsError(
            f"{report_dir} is not from a run here: git tracks {tracked}, so it came with the repository. "
            "If this report is yours, `git rm -r --cached` it and ignore `.local/`."
        )

    # A concurrent prune spares a report that changed within 24 hours: mark this one in use before reading it (#160).
    with contextlib.suppress(OSError):
        os.utime(report_dir, follow_symlinks=False)

    run = runfiles.open_run(config.repo_root, skill="test-api-fuzzing:run", script=Path(__file__).resolve())
    db_path = runfiles.sealed_path(run, results.DB_KEY)
    config.results_dir.mkdir(parents=True, exist_ok=True)

    stats = parse_report(
        report_dir,
        db_path,
        {"run_id": run.run_id},
        secret_headers=DEFAULT_SECRET_HEADERS | {config.auth_header.lower()},
    )
    print(f"run_id: {run.run_id}")
    print(f"db: {db_path}")
    print(f"parsed from: {report_dir}")
    print(f"processed: {stats.processed}")
    print(f"skipped: {stats.skipped}")
    print(f"errors: {stats.errors}")


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------


def cmd_classify(args: argparse.Namespace) -> None:
    if args.draft and not args.dry_run:
        print("--draft needs --dry-run (a draft rule is only ever previewed, never written).", file=sys.stderr)
        sys.exit(2)
    if args.draft and sys.stdin.isatty():
        print("--draft reads the rules from standard input; pipe the draft rules in (a YAML list).", file=sys.stderr)
        sys.exit(2)
    config = load()
    _run_id, db_path = results.resolve(config.repo_root, args.run)
    # --draft reads one or more draft rules (a YAML list) from standard input and classifies against the
    # configured rules plus them, in a read-only dry run: neither the database nor the rules file is written.
    draft = sys.stdin.read() if args.draft else None
    rules = load_rules(config.false_positives, draft=draft)

    result = classify_db(db_path, rules, allow_5xx=config.allow_suppressing_5xx, dry_run=args.dry_run)

    if args.dry_run:
        print(f"(dry run: {db_path} was opened read-only; the database was not modified)\n")

    print(f"flagged: {result.flagged} / {result.total}")

    if result.by_rule:
        print("\nBy rule:")
        print_table(
            ["rule_id", "matches"],
            sorted(result.by_rule.items(), key=lambda kv: kv[1], reverse=True),
        )

    zero_match = [r.id for r in rules if r.id not in result.by_rule]
    if zero_match:
        print("\nZero-match rules:")
        for rule_id in zero_match:
            print(f"  {rule_id}")

    _print_capped("\nNewly suppressed", result.newly_suppressed)
    _print_capped("\nNewly surfaced", result.newly_surfaced)

    if result.violations:
        print(f"\n{len(result.violations)} rule match(es) refused for hitting a 5xx response:")
        for rule_id, test_id in result.violations[:DELTA_CAP]:
            print(f"  {rule_id}: {test_id}")
        if len(result.violations) > DELTA_CAP:
            print(f"  ... and {len(result.violations) - DELTA_CAP} more")
        sys.exit(1)


# ---------------------------------------------------------------------------
# query
# ---------------------------------------------------------------------------


def _query_canned(conn: sqlite3.Connection) -> None:
    print("Summary (excluding false positives):")
    print_table(
        ["result", "count", "percentage"],
        conn.execute(
            """
            SELECT rt.name, COUNT(*), ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2)
            FROM tests t
            JOIN result_types rt ON t.result_type_id = rt.id
            WHERE t.is_false_positive = 0
            GROUP BY rt.name
            ORDER BY COUNT(*) DESC
            """
        ).fetchall(),
    )

    print("\nFalse positives:")
    fp_count = conn.execute("SELECT COUNT(*) FROM tests WHERE is_false_positive = 1").fetchone()[0]
    print(f"  {fp_count}")

    print("\nErrors by path (top 10, true positives only):")
    print_table(
        ["path", "error_count", "fuzzers"],
        conn.execute(
            """
            SELECT p.path, COUNT(*), GROUP_CONCAT(DISTINCT f.name)
            FROM tests t
            JOIN result_types rt ON t.result_type_id = rt.id
            JOIN paths p ON t.path_id = p.id
            JOIN fuzzers f ON t.fuzzer_id = f.id
            WHERE rt.name = 'error' AND t.is_false_positive = 0
            GROUP BY p.path
            ORDER BY COUNT(*) DESC
            LIMIT 10
            """
        ).fetchall(),
    )

    print("\nWarnings by path (top 10, true positives only):")
    print_table(
        ["path", "warn_count"],
        conn.execute(
            """
            SELECT p.path, COUNT(*)
            FROM tests t
            JOIN result_types rt ON t.result_type_id = rt.id
            JOIN paths p ON t.path_id = p.id
            WHERE rt.name = 'warn' AND t.is_false_positive = 0
            GROUP BY p.path
            ORDER BY COUNT(*) DESC
            LIMIT 10
            """
        ).fetchall(),
    )


def cmd_query(args: argparse.Namespace) -> None:
    if args.json and not args.sql:
        print("--json requires --sql (the canned summaries are text-table only).", file=sys.stderr)
        sys.exit(2)

    config = load()
    _run_id, db_path = results.resolve(config.repo_root, args.run)
    conn = open_results_db(db_path)
    try:
        if args.sql:
            try:
                cur = conn.execute(args.sql)
            except sqlite3.Error as exc:
                print(f"SQL error: {exc}", file=sys.stderr)
                sys.exit(2)
            rows = cur.fetchall()
            if args.json:
                print(json.dumps([dict(row) for row in rows], indent=2, default=str))
            else:
                headers = [d[0] for d in cur.description] if cur.description else []
                print_table(headers, [tuple(row) for row in rows])
        else:
            _query_canned(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def cmd_report(args: argparse.Namespace) -> None:
    config = load()
    run_id, db_path = results.resolve(config.repo_root, args.run)

    # open_results_db validates the DB and exits 2 with a clean message on a bad
    # one; reporting.render_html can't do that itself (it's a library, not a CLI
    # command, so it never calls sys.exit) — without this, a malformed database would
    # surface as a raw sqlite3 traceback instead.
    open_results_db(db_path).close()

    out = results.write_report(config.repo_root, run_id, reporting.render_html(db_path))
    print(f"report: {out}")

    if args.open:
        webbrowser.open(out.resolve().as_uri())


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cats_tool.py",
        description="Run, parse, classify, query and report CATS API fuzz results.",
    )
    parser.add_argument("--cwd", metavar="DIR", help="the directory to work in (default: the current one)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create .local/cats/config.yaml for this repo")
    p_init.add_argument("--spec")
    p_init.add_argument("--server", default=DEFAULT_SERVER)
    p_init.add_argument("--health-url")
    p_init.add_argument("--rules", default=DEFAULT_RULES)
    p_init.add_argument("--non-interactive", action="store_true")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_run = sub.add_parser("run", help="Run a CATS fuzzing campaign")
    p_run.add_argument("--identity")
    p_run.add_argument("--path")
    p_run.add_argument("--rate", type=int)
    p_run.add_argument("--blackbox", action="store_true")
    p_run.add_argument("--skip-seed", action="store_true")
    p_run.add_argument("--skip-parse", action="store_true")
    p_run.add_argument(
        "--allow-port-forward",
        action="store_true",
        help="Permit fuzzing through a kubectl port-forward (normally a fatal preflight error)",
    )
    p_run.add_argument(
        "--no-prune",
        action="store_true",
        help="Skip pruning old run databases and orphan raw reports for this invocation, regardless of keep_runs",
    )
    p_run.set_defaults(func=cmd_run)

    p_parse = sub.add_parser("parse", help="Parse a run's retained raw CATS report into a new run's SQLite database")
    p_parse.add_argument("--run", required=True, help="id of the run whose raw report to parse")
    p_parse.set_defaults(func=cmd_parse)

    p_classify = sub.add_parser("classify", help="Apply false-positive rules to a run's database")
    p_classify.add_argument("--run", help="run id, or 'latest' (the default)")
    p_classify.add_argument(
        "--draft",
        action="store_true",
        help="With --dry-run: read draft rules (a YAML list) from standard input and classify against the "
        "configured rules plus them",
    )
    p_classify.add_argument("--dry-run", action="store_true", help="Open the database read-only; write nothing")
    p_classify.set_defaults(func=cmd_classify)

    p_query = sub.add_parser("query", help="Query a run's results database")
    p_query.add_argument("--run", help="run id, or 'latest' (the default)")
    p_query.add_argument("--sql")
    p_query.add_argument("--json", action="store_true")
    p_query.set_defaults(func=cmd_query)

    p_report = sub.add_parser("report", help="Render a self-contained HTML report")
    p_report.add_argument("--run", help="run id, or 'latest' (the default)")
    p_report.add_argument("--open", action="store_true")
    p_report.set_defaults(func=cmd_report)

    p_doctor = sub.add_parser("doctor", help="Check the environment is ready to fuzz")
    p_doctor.set_defaults(func=cmd_doctor)

    p_prune = sub.add_parser(
        "prune", help="Delete old run databases, and raw reports without a database, beyond keep_runs"
    )
    p_prune.add_argument("--keep", type=int, help="Override config.yaml's keep_runs for this run")
    p_prune.add_argument("--dry-run", action="store_true")
    p_prune.set_defaults(func=cmd_prune)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        runfiles.enter_project(args.cwd, __file__)
        args.func(args)
    # sqlite3.Error closes this off at the class level rather than per call site.
    # open_results_db() already guards the call sites that go through it with a
    # more specific, better-worded message; this is the backstop for the rest —
    # e.g. reporting.summary()/render_html(), reached via report._connect(), which
    # can't call sys.exit itself since it's a library, not a CLI command — so a
    # malformed database doesn't traceback wherever it's touched next.
    except (
        ConfigError,
        RuleError,
        ClassifyError,
        FixtureError,
        HookError,
        PreflightError,
        ResultsError,
        runfiles.RunFilesError,
        sqlite3.Error,
    ) as exc:
        # A message can hold a name from the repository (a tracked file): control characters are shown, not sent to
        # the terminal. Each argument of the error is one line.
        for line in map(str, exc.args):
            print("".join(c if c.isprintable() else repr(c)[1:-1] for c in line), file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        # main() already turns the five typed library errors into a clean message;
        # this catches only a truncated pipe (e.g. `cats_tool.py query | head`), so
        # that doesn't end in a traceback on stdout write. Python flushes stdout at
        # exit, so the closed pipe has to be replaced before exiting or the flush
        # itself re-raises the same error.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        sys.exit(1)
