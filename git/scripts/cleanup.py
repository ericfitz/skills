"""git:cleanup: find worktrees and branches, remove what is proven merged, label everything kept."""

import argparse
import subprocess
import sys
from pathlib import Path

from cleanuplib.inventory import PreconditionError, check_preconditions, run


def main(argv: list[str]) -> int:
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
        check_preconditions(top, args.apply, args.remote)
    except PreconditionError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
