"""``gh-issues.py``: the linked GitHub Project and the milestone taken from the branch (#66)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "issues" / "scripts" / "gh-issues.py"
spec = importlib.util.spec_from_file_location("gh_issues", SCRIPT)
gh_issues = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gh_issues)


@pytest.mark.parametrize(
    ("nodes", "want"),
    [
        ([{"number": 2, "closed": False}], 2),
        ([{"number": 2, "closed": False}, {"number": 3, "closed": True}], 2),
        ([], None),
        ([{"number": 3, "closed": True}], None),
        ([{"number": 2, "closed": False}, {"number": 4, "closed": False}], None),
    ],
)
def test_only_a_sole_open_linked_project_is_used(monkeypatch, nodes, want):
    def fake_run_gh(args):
        assert args == ["repo", "view", "octo/widgets", "--json", "projectsV2"], args
        return json.dumps({"projectsV2": {"Nodes": nodes}})

    monkeypatch.setattr(gh_issues, "run_gh", fake_run_gh)
    assert gh_issues.find_project("octo/widgets") == want


@pytest.mark.parametrize(("flags", "milestone"), [([], "1.4.0"), (["--branch", "main"], None)])
def test_the_milestone_comes_from_the_branch(monkeypatch, tmp_path, capsys, flags, milestone):
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    subprocess.run(["git", "init", "-q", "-b", "dev/1.4.0", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    listed = []

    def fake_run_gh(args):
        if args[:2] == ["issue", "list"]:
            listed.append(args)
            return "[]"
        assert args == ["repo", "view", "octo/widgets", "--json", "projectsV2"], args
        return json.dumps({"projectsV2": {"Nodes": []}})

    monkeypatch.setattr(gh_issues, "run_gh", fake_run_gh)
    monkeypatch.setattr(sys, "argv", ["gh-issues.py", "--repo", "octo/widgets", *flags])
    gh_issues.main()
    assert json.loads(capsys.readouterr().out) == []
    (args,) = listed
    assert (args[args.index("--milestone") + 1] if "--milestone" in args else None) == milestone


def test_project_fields_come_only_from_items_of_the_same_owner_and_repo(monkeypatch, capsys):
    items = [
        {"content": {"type": "Issue", "number": 7, "repository": "Octo/widgets"}, "status": "Mine"},
        {"content": {"type": "Issue", "number": 7, "repository": "fork/widgets"}, "status": "Theirs"},
    ]
    replies = {
        ("issue", "list"): [{"number": 7, "title": "t"}],
        ("repo", "view"): {"projectsV2": {"Nodes": [{"number": 2, "closed": False}]}},
        ("project", "item-list"): {"items": items},
    }
    monkeypatch.setattr(gh_issues, "run_gh", lambda args: json.dumps(replies[tuple(args[:2])]))
    monkeypatch.setattr(sys, "argv", ["gh-issues.py", "--repo", "octo/widgets", "--branch", "main"])
    gh_issues.main()
    assert [i["status"] for i in json.loads(capsys.readouterr().out)] == ["Mine"]
