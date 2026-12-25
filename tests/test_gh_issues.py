"""``gh-issues.py`` uses the repository's linked GitHub Project only when exactly one is open (#66)."""

from __future__ import annotations

import importlib.util
import json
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
    assert gh_issues.find_project("octo", "octo/widgets", None) == want
