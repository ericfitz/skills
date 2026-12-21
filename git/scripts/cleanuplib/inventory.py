"""Discovery for git:cleanup: one subprocess runner, the precondition error, and the repo inventory."""

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PR_LIMIT = 1000  # shortcut: 1000 PRs, paginate if a repo exceeds it


class PreconditionError(Exception):
    """A precondition failed; the message is shown to the user verbatim."""


def run(cwd: Path | None, *argv: str, check: bool = True) -> str:
    """Run ``argv`` (``git ...`` or ``gh ...``) in ``cwd`` and return stdout."""
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=check)
    return result.stdout


@dataclass(frozen=True)
class Worktree:
    path: Path
    head: str | None
    branch: str | None
    locked: bool
    prunable: bool
    is_main: bool


@dataclass(frozen=True)
class Pr:
    number: int
    state: str
    head_ref: str
    head_oid: str
    base_ref: str


@dataclass(frozen=True)
class Inventory:
    main_root: Path
    current: Path
    repo_slug: str
    default_branch: str
    targets: tuple[str, ...]
    worktrees: tuple[Worktree, ...]
    local: dict[str, str]
    remote: dict[str, str]
    upstream: dict[str, tuple[str, bool]]
    prs: tuple[Pr, ...]
    protected: frozenset[str]


def _try(cwd: Path | None, *argv: str) -> str | None:
    """Stdout of a command that exits 0, else None (also None when the program is missing)."""
    try:
        return run(cwd, *argv)
    except (subprocess.CalledProcessError, FileNotFoundError, NotADirectoryError):
        return None


def check_preconditions(cwd: Path, apply: bool, remote: bool) -> str:
    """Raise PreconditionError for the first failed precondition; return the GitHub `owner/repo` slug."""
    if (_try(cwd, "git", "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
        raise PreconditionError(f"not inside a git work tree: {cwd}")
    if remote and not apply:
        raise PreconditionError("--remote needs --apply")
    if _try(cwd, "gh", "auth", "status") is None:
        raise PreconditionError("gh is missing or not logged in: run `gh auth login` (gh auth status failed)")
    url = _try(cwd, "git", "remote", "get-url", "origin")
    if url is None:
        raise PreconditionError("this repository has no remote named origin")
    slug = _try(cwd, "gh", "repo", "view", url.strip(), "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    if not slug or not slug.strip():
        raise PreconditionError(f"gh cannot resolve origin ({url.strip()}) to a GitHub repository")
    return slug.strip()


def _run_or_fail(cwd: Path, *argv: str) -> str:
    """`run`, but a failing command becomes a PreconditionError naming it (exit 2, nothing changed)."""
    try:
        return run(cwd, *argv)
    except subprocess.CalledProcessError as err:
        raise PreconditionError(
            f"`{' '.join(argv)}` failed: {err.stderr.strip() or f'exit {err.returncode}'}"
        ) from None
    except FileNotFoundError:
        raise PreconditionError(f"`{argv[0]}` not found while running `{' '.join(argv)}`") from None


def fetch(cwd: Path) -> None:
    _run_or_fail(cwd, "git", "fetch", "--prune", "origin")


def _worktrees(cwd: Path) -> tuple[Worktree, ...]:
    out = run(cwd, "git", "worktree", "list", "--porcelain", "-z")
    found = []
    for record in filter(None, out.split("\0\0")):
        fields = [f for f in record.split("\0") if f]
        path, head, branch = Path(fields[0].removeprefix("worktree ")), None, None
        flags = {f.split(" ", 1)[0] for f in fields[1:]}
        for f in fields[1:]:
            if f.startswith("HEAD "):
                head = f[5:]
            elif f.startswith("branch refs/heads/"):
                branch = f.removeprefix("branch refs/heads/")
        found.append(Worktree(path, head, branch, "locked" in flags, "prunable" in flags, not found))
    return tuple(found)


def _refs(cwd: Path, fmt: str, ns: str) -> list[list[str]]:
    # split on "\n" only: str.splitlines() also splits on U+2028/U+0085, which are legal in ref names
    out = run(cwd, "git", "for-each-ref", f"--format={fmt}", ns)
    return [line.split("\0") for line in out.split("\n") if line]


def collect(cwd: Path, slug: str, targets: list[str]) -> Inventory:
    """Read the repo after `fetch`. Raises PreconditionError for an unresolved origin/HEAD or a missing target."""
    head = _try(cwd, "git", "symbolic-ref", "refs/remotes/origin/HEAD")
    if head is None or _try(cwd, "git", "rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD") is None:
        raise PreconditionError("origin/HEAD is not set: run `git remote set-head origin --auto`")
    default = head.strip().removeprefix("refs/remotes/origin/")
    ordered = tuple(dict.fromkeys([default, *targets]))
    for t in ordered:
        if _try(cwd, "git", "rev-parse", "--verify", "-q", f"refs/remotes/origin/{t}") is None:
            raise PreconditionError(f"target branch {t} does not exist on origin (no refs/remotes/origin/{t})")
    worktrees = _worktrees(cwd)
    local, upstream = {}, {}
    for ref, sha, up, track in _refs(cwd, "%(refname)%00%(objectname)%00%(upstream)%00%(upstream:track)", "refs/heads"):
        name = ref.removeprefix("refs/heads/")
        local[name] = sha
        if up:
            upstream[name] = (up, track == "[gone]")
    prefix = "refs/remotes/origin/"
    remote = {
        ref.removeprefix(prefix): sha
        for ref, sha in _refs(cwd, "%(refname)%00%(objectname)", prefix.rstrip("/"))
        if ref != prefix + "HEAD"
    }
    names = _run_or_fail(cwd, "gh", "api", "--paginate", f"repos/{slug}/branches?protected=true", "--jq", ".[].name")
    raw = json.loads(
        _run_or_fail(
            cwd,
            *("gh", "pr", "list", "-R", slug, "--state", "all", "--limit", str(PR_LIMIT)),
            *("--json", "number,state,headRefName,headRefOid,baseRefName"),
        )
    )
    if len(raw) == PR_LIMIT:
        print(f"warning: gh returned exactly {PR_LIMIT} PRs; older PRs may be missing", file=sys.stderr)
    prs = tuple(Pr(p["number"], p["state"], p["headRefName"], p["headRefOid"], p["baseRefName"]) for p in raw)
    current = Path(run(cwd, "git", "rev-parse", "--show-toplevel").strip())
    return Inventory(
        worktrees[0].path,
        current,
        slug,
        default,
        ordered,
        worktrees,
        local,
        remote,
        upstream,
        prs,
        frozenset(names.split()),
    )
