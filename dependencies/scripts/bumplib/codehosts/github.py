"""GitHub code-host adapter: Dependabot alerts, dependency PRs, PR lifecycle."""

import json
import shutil
import subprocess

from .. import contracts as c
from ..failures import exit_note, mask, warn

# GitHub's package ecosystem names -> the contract's ecosystem names.
_ECOSYSTEMS = {"pip": "python", "npm": "node", "go": "go"}


def _alert_ids(advisory: dict) -> list:
    """GHSA id first, then CVE ids, from the advisory's identifiers list."""
    ids = advisory.get("identifiers") or []
    ordered = [i.get("value", "") for i in ids if i.get("type") == "GHSA"]
    ordered += [i.get("value", "") for i in ids if i.get("type") != "GHSA"]
    return [i for i in dict.fromkeys(ordered) if i]


def parse_alerts(json_text: str) -> list:
    """Parse Dependabot alerts from GitHub API response.

    Args:
        json_text: one JSON array, or several concatenated (gh --paginate may print
            one array per page), from repos/{owner}/{repo}/dependabot/alerts

    Returns:
        List of Advisory objects
    """
    decoder = json.JSONDecoder()
    data: list = []
    text = json_text or ""
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        page, pos = decoder.raw_decode(text, pos)
        if not isinstance(page, list):
            raise ValueError(f"gh api alerts page is {type(page).__name__}, not a list")
        for item in page:
            if not isinstance(item, dict):
                raise ValueError(f"gh api alerts element is {type(item).__name__}, not an object")
            dep = item.get("dependency")
            pkg = dep.get("package") if isinstance(dep, dict) else None
            name = pkg.get("name") if isinstance(pkg, dict) else None
            if not isinstance(name, str) or not name:
                raise ValueError("gh api alerts element has no package name")
        data.extend(page)
    advs = []
    for a in data:
        if a.get("state") != "open":
            continue
        sa = a.get("security_advisory", {})
        dep = a.get("dependency", {}).get("package", {})
        # first_patched_version can be JSON null (no fix released yet); `or {}`
        # guards against None.get(...) when the key is present but null.
        fixed = (a.get("security_vulnerability", {}).get("first_patched_version") or {}).get("identifier", "")
        eco = (dep.get("ecosystem") or "").lower()
        # current stays "": an alert names the vulnerable range, not the installed version.
        advs.append(
            c.Advisory(
                package=dep.get("name", ""),
                ecosystem=_ECOSYSTEMS.get(eco, eco),
                severity=sa.get("severity", "").upper(),
                current="",
                fixed=fixed,
                ids=_alert_ids(sa),
                summary=sa.get("summary", ""),
                source="dependabot",
                location=a.get("dependency", {}).get("manifest_path") or "",
            )
        )
    return advs


def parse_prs(json_text: str) -> c.Context:
    """Parse dependency PRs from gh pr list output.

    Args:
        json_text: JSON array from gh pr list --json number,title,headRefName,url

    Returns:
        Context with pullRequests list
    """
    data = json.loads(json_text or "[]")
    if not isinstance(data, list):
        raise ValueError(f"gh pr list output is {type(data).__name__}, not a list")
    if not all(isinstance(p, dict) and "number" in p for p in data):
        raise ValueError("gh pr list output has an element that is not a PR object")
    prs = [
        {
            "id": f"#{p['number']}",
            "title": p.get("title", ""),
            "head": p.get("headRefName", ""),
            "url": p.get("url", ""),
        }
        for p in data
    ]
    return c.Context(pullRequests=prs)


def open_pr_cmd(branch, base, title, body):
    """Return an argv list for creating a pull request.

    Title and body are passed as separate args, never shell-interpolated,
    so a PR title containing shell metacharacters cannot inject.

    Args:
        branch: Head ref (the bump branch)
        base: Base branch the PR targets (the repo's resolved default branch).
            Required; there is deliberately no default.
        title: PR title
        body: PR body

    Returns:
        List form argv for subprocess
    """
    if not base:
        raise ValueError("open_pr_cmd: base branch is required")
    return ["gh", "pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body]


def merge_cmd(number):
    """Return an argv list for merging a pull request.

    Args:
        number: PR number

    Returns:
        List form argv for subprocess
    """
    return ["gh", "pr", "merge", str(number), "--squash", "--delete-branch"]


def _run(args):
    """Safe: list form, no shell."""
    return subprocess.run(args, capture_output=True, text=True)


def resolve_default_branch():
    """Resolve the repository's default branch; never guess.

    Tries `git symbolic-ref --short refs/remotes/origin/HEAD` (strip the `origin/`
    prefix), then `gh repo view --json defaultBranchRef`.

    Returns:
        {"ok": True, "branch": str, "source": str} or {"ok": False, "output": str}
        naming every attempt and why it failed.
    """
    tried = []
    r = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    out = r.stdout.strip()
    if r.returncode == 0 and out.startswith("origin/") and len(out) > len("origin/"):
        return {"ok": True, "branch": out[len("origin/") :], "source": "origin/HEAD"}
    tried.append(
        "git symbolic-ref --short refs/remotes/origin/HEAD: " + mask(r.stderr.strip() or out or "no usable output")
    )
    if shutil.which("gh") is None:
        tried.append("gh repo view: gh not installed")
    else:
        r = _run(["gh", "repo", "view", "--json", "defaultBranchRef", "--jq", ".defaultBranchRef.name"])
        out = r.stdout.strip()
        if r.returncode == 0 and out:
            return {"ok": True, "branch": out, "source": "gh repo view"}
        tried.append("gh repo view --json defaultBranchRef: " + mask(r.stderr.strip() or out or "no usable output"))
    return {
        "ok": False,
        "output": "Could not resolve the default branch. Tried: "
        + "; ".join(tried)
        + ". Fix with `git remote set-head origin --auto` or `gh auth login`.",
    }


def handle(verb, argv):
    """Main entry point for GitHub codehost operations.

    Args:
        verb: Operation verb (detect, alerts, prs, default-branch, open-pr, pr-status, merge-pr)
        argv: Arguments for the verb

    Returns:
        Operation-specific result
    """
    if verb == "detect":
        r = _run(["git", "remote", "get-url", "origin"])
        return {"present": "github.com" in r.stdout}

    if verb == "alerts":
        # Return empty list if gh is not installed (graceful degradation)
        if shutil.which("gh") is None:
            warn("gh not found; alerts skipped")
            return []
        # gh substitutes {owner}/{repo} from the current repo automatically.
        r = _run(["gh", "api", "--paginate", "repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100"])
        if r.returncode != 0:
            raise RuntimeError(f"gh api dependabot alerts failed {exit_note(r)}")
        if not r.stdout.strip():
            raise RuntimeError("gh api dependabot alerts printed nothing (exit 0)")
        return parse_alerts(r.stdout)

    if verb == "prs":
        # Return empty Context if gh is not installed (graceful degradation)
        if shutil.which("gh") is None:
            warn("gh not found; prs skipped")
            return c.Context()
        r = _run(
            ["gh", "pr", "list", "--label", "dependencies", "--json", "number,title,headRefName,url", "--limit", "20"]
        )
        if r.returncode != 0:
            raise RuntimeError(f"gh pr list failed {exit_note(r)}")
        if not r.stdout.strip():
            raise RuntimeError("gh pr list printed nothing (exit 0)")
        return parse_prs(r.stdout)

    if verb == "open-pr":
        # Check if gh is installed for write operations
        if shutil.which("gh") is None:
            return {"ok": False, "output": "gh not installed"}
        if len(argv) != 4 or not argv[1]:
            return {"ok": False, "output": "open-pr requires: <branch> <base> <title> <body>"}
        branch, base, title, body = argv
        r = _run(open_pr_cmd(branch, base, title, body))
        # `gh pr create` prints the PR URL to stdout and the failure reason to stderr,
        # so on failure stdout is empty by construction. Append stderr only then: the
        # skill scrapes the URL out of `output` on success and gh may still emit
        # unrelated warnings on stderr in that case (#36).
        ok = r.returncode == 0
        return {"output": mask((r.stdout if ok else r.stdout + r.stderr).strip()), "ok": ok}

    if verb == "default-branch":
        return resolve_default_branch()

    if verb == "pr-status":
        # Check if gh is installed for read operations
        if shutil.which("gh") is None:
            return {"error": "gh not installed"}
        number = argv[0]
        r = _run(["gh", "pr", "view", str(number), "--json", "state,mergeable,mergeStateStatus,reviewDecision"])
        return json.loads(r.stdout) if r.returncode == 0 else {"error": mask(r.stderr.strip())}

    if verb == "merge-pr":
        # Check if gh is installed for write operations
        if shutil.which("gh") is None:
            return {"ok": False, "output": "gh not installed"}
        r = _run(merge_cmd(argv[0]))
        return {"ok": r.returncode == 0, "output": mask((r.stdout + r.stderr).strip())}

    raise ValueError(f"github codehost: unknown verb {verb}")
