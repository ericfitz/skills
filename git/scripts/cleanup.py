"""git:cleanup: find worktrees and branches, remove what is proven merged, label everything kept."""

import argparse
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from cleanuplib.classify import Row, classify
from cleanuplib.inventory import PreconditionError, check_preconditions, collect, fetch, run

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
        ordered = [a for a in ACTION_ORDER if a in counts] + [a for a in counts if a not in ACTION_ORDER]
        lines.append(f"  {kind}: " + ", ".join(f"{a} {counts[a]}" for a in ordered))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="append", default=[], metavar="BRANCH", help="extra merge target")
    parser.add_argument("--apply", action="store_true", help="delete what is proven merged (default: dry run)")
    parser.add_argument("--remote", action="store_true", help="with --apply, also delete merged origin branches")
    args = parser.parse_args(argv)
    try:
        try:
            top = Path(run(None, "git", "rev-parse", "--show-toplevel").strip())  # None: git reads the cwd itself
        except (subprocess.CalledProcessError, FileNotFoundError):
            raise PreconditionError("not inside a git work tree") from None
        slug = check_preconditions(top, args.apply, args.remote)
        fetch(top)
        rows = classify(collect(top, slug, args.target), time.time())
    except PreconditionError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    # Task 5: when args.apply, run the actions on `rows` here (fills Row.outcome, sets the exit code).
    print(render(rows, args.apply))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
