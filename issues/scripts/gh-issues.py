#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# ///
"""Fetch GitHub issues with Projects v2 fields (status, priority) as JSON.

Usage:
    gh-issues.py --repo OWNER/REPO [--branch BRANCH]

The milestone filter is the version in the branch name (the current branch by default).
"""

import argparse
import json
import re
import subprocess
import sys


def run_gh(args: list[str]) -> str:
    """Run a gh CLI command and return stdout. Exit on failure."""
    try:
        result = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout
    except FileNotFoundError:
        print("Error: 'gh' CLI not found. Install it from https://cli.github.com/", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f"Error running 'gh {' '.join(args)}':\n{e.stderr.strip()}", file=sys.stderr)
        sys.exit(1)


def current_branch() -> str | None:
    """The checked-out branch, or None outside a repository or on a detached HEAD."""
    try:
        result = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip() or None


def fetch_issues(repo: str, milestone: str | None) -> list[dict]:
    """Fetch open issues from the repo using gh issue list."""
    gh_args = [
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--json",
        "number,title,milestone,assignees,state,body,labels,comments",
        "--limit",
        "200",
    ]
    if milestone:
        gh_args.extend(["--milestone", milestone])

    output = run_gh(gh_args)
    return json.loads(output)


def find_project(repo: str) -> int | None:
    """The number of the repository's linked GitHub Project, or None unless exactly one is open."""
    output = run_gh(["repo", "view", repo, "--json", "projectsV2"])
    linked = [p["number"] for p in json.loads(output)["projectsV2"]["Nodes"] if not p["closed"]]
    return linked[0] if len(linked) == 1 else None


def fetch_project_items(project_number: int, owner: str) -> list[dict]:
    """Fetch all items from a GitHub Project."""
    output = run_gh(
        [
            "project",
            "item-list",
            str(project_number),
            "--owner",
            owner,
            "--format",
            "json",
            "--limit",
            "500",
        ]
    )
    return json.loads(output).get("items", [])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch GitHub issues with Projects v2 fields as JSON.")
    parser.add_argument("--repo", required=True, help="GitHub repo in owner/repo format")
    parser.add_argument("--branch", help="Git branch name for semver extraction (default: the current branch)")
    return parser.parse_args()


def main():
    args = parse_args()
    repo = args.repo
    match = re.search(r"(\d+\.\d+(?:\.\d+)?)", args.branch or current_branch() or "")
    milestone = match.group(1) if match else None

    owner = repo.split("/")[0]

    # Fetch issues
    issues = fetch_issues(repo, milestone)

    # Find project and fetch project items
    project_number = find_project(repo)
    project_items = []
    if project_number:
        project_items = fetch_project_items(project_number, owner)
    else:
        print(
            "Warning: no single linked GitHub Project for this repo. Status and priority will be null.", file=sys.stderr
        )

    # Build lookup: issue_number -> {status, priority}
    project_lookup = {}
    repo_name = repo.split("/")[-1]
    for item in project_items:
        content = item.get("content", {})
        if content.get("type") != "Issue":
            continue
        item_repo = content.get("repository", "")
        # repository field is "owner/repo" format
        if item_repo == repo or item_repo.endswith(f"/{repo_name}"):
            project_lookup[content["number"]] = {
                "status": item.get("status"),
                "priority": item.get("priority"),
            }

    # Flatten and join
    results = []
    for issue in issues:
        milestone_title = None
        if issue.get("milestone"):
            milestone_title = issue["milestone"].get("title")

        assignee_login = None
        if issue.get("assignees"):
            assignee_login = issue["assignees"][0].get("login")

        proj_data = project_lookup.get(issue["number"], {})
        status = proj_data.get("status")
        priority = proj_data.get("priority")

        labels = [lbl["name"] for lbl in issue.get("labels", [])]
        comments = [
            {"author": c.get("author", {}).get("login"), "body": c.get("body")} for c in issue.get("comments", [])
        ]

        results.append(
            {
                "number": issue["number"],
                "title": issue["title"],
                "milestone": milestone_title,
                "assignee": assignee_login,
                "status": status,
                "priority": priority,
                "labels": labels,
                "body": issue.get("body", ""),
                "comments": comments,
            }
        )

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
