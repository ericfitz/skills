"""git:cleanup: find worktrees and branches, remove what is proven merged, label everything kept."""

import argparse
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from cleanuplib.classify import Row, classify
from cleanuplib.inventory import Inventory, PreconditionError, check_preconditions, collect, run

ACTION_ORDER = ("remove", "prune", "delete -d", "delete -D", "delete remote", "keep")


def render(rows: list[Row], applied: bool) -> str:
    """A left-aligned table (OUTCOME column only after apply), then per-kind action counts."""
    header = ["KIND", "ACTION", "NAME", "REASON", *(["OUTCOME"] if applied else [])]
    table = [header, *([r.kind, r.action, r.name, r.reason, *([r.outcome or ""] if applied else [])] for r in rows)]
    widths = [max(len(line[i]) for line in table) for i in range(len(header))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(line, widths, strict=True)).rstrip() for line in table]
    lines += ["", "Summary:"]
    for kind in dict.fromkeys(r.kind for r in rows):
        counts = Counter(r.action for r in rows if r.kind == kind)
        ordered = [a for a in ACTION_ORDER if a in counts]
        lines.append(f"  {kind}: " + ", ".join(f"{a} {counts[a]}" for a in ordered))
    return "\n".join(lines)


def _first_line(err: subprocess.CalledProcessError) -> str:
    lines = (err.stderr or "").strip().splitlines()
    # git push prints "To <url>" first; the reason is the " ! [rejected] ..." or error:/fatal: line
    best = next((ln for ln in lines if ln.startswith((" !", "error:", "fatal:"))), lines[0] if lines else None)
    return best.strip() if best else f"exit {err.returncode}"


def _attempt(row: Row, cwd: Path, *argv: str) -> None:
    """Run one git command for ``row`` and record done or failed (git's first message line)."""
    try:
        run(cwd, *argv)
        row.outcome = "done"
    except subprocess.CalledProcessError as err:
        row.outcome = f"failed: {_first_line(err)}"


def apply(inv: Inventory, rows: list[Row], remote: bool) -> None:
    """Act on the rows, setting each acted row's outcome. The only code that deletes anything.

    Everything runs from the current worktree: it is kept, so it is never the one being removed, and
    `branch -d` judges merged-ness against the same HEAD the classification used.
    """
    cwd = inv.current
    for row in rows:
        if row.kind == "worktree" and row.action == "remove":
            try:
                head = run(Path(row.name), "git", "rev-parse", "HEAD").strip()
            except (subprocess.CalledProcessError, OSError):
                head = None
            if head != row.sha:
                row.outcome = "skipped: changed during run"
                continue
            _attempt(row, cwd, "git", "worktree", "remove", row.name)  # never --force
    if prunes := [r for r in rows if r.action == "prune"]:
        _attempt(prunes[0], cwd, "git", "worktree", "prune")  # one prune covers every prunable worktree
        for row in prunes:
            row.outcome = prunes[0].outcome
    for row in rows:
        if row.kind == "local" and row.action in ("delete -d", "delete -D"):
            try:
                tip = run(cwd, "git", "rev-parse", f"refs/heads/{row.name}").strip()
            except subprocess.CalledProcessError:
                tip = None
            if tip != row.sha:
                row.outcome = "skipped: changed during run"
                continue
            _attempt(
                row, cwd, "git", "branch", row.action[-2:], "--", row.name
            )  # "-d" or "-D"; -d refusal is a failure
    for row in rows:
        if row.kind == "remote" and row.action == "delete remote":
            if not remote:
                row.outcome = "skipped: --remote not given"
                continue
            lease = f"--force-with-lease=refs/heads/{row.name}:{row.sha}"
            _attempt(row, cwd, "git", "push", lease, "origin", f":refs/heads/{row.name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="append", default=[], metavar="BRANCH", help="extra merge target")
    parser.add_argument("--apply", action="store_true", help="delete what is proven merged (default: dry run)")
    parser.add_argument("--remote", action="store_true", help="with --apply, also delete merged origin branches")
    args = parser.parse_args(argv)
    if args.remote and not args.apply:
        parser.error("--remote needs --apply")
    try:
        try:
            top = Path(run(None, "git", "rev-parse", "--show-toplevel").strip())  # None: git reads the cwd itself
        except (subprocess.CalledProcessError, FileNotFoundError):
            raise PreconditionError("not inside a git work tree; run this from the repository to clean up") from None
        slug = check_preconditions(top)
        run(top, "git", "fetch", "--prune", "origin")
        inv = collect(top, slug, args.target)
        rows = classify(inv, time.time())
    except PreconditionError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as err:  # exit 1 means "an action failed", so never let this traceback
        print(f"error: {' '.join(map(str, err.cmd))} failed: {_first_line(err)}", file=sys.stderr)
        return 2
    if args.apply:
        apply(inv, rows, args.remote)
    print(render(rows, args.apply))
    return 1 if any((r.outcome or "").startswith("failed") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
