"""The structural test for file handling (#156): every argument classified, every pending use listed.

The tables in ``tests/runfiles_structure.py`` are today's state. A task that removes a violation removes its entry in
the same commit; a task that adds an argument classifies it. Both directions fail here, so the list cannot go stale.
"""

from __future__ import annotations

import subprocess
import textwrap

import pytest
from runfiles_structure import (
    ARGUMENTS,
    CLASSES,
    CODE,
    LANDING_1,
    PLUGINS,
    PROSE,
    ROOT,
    _tracked,
    found_arguments,
    found_code,
    found_prose,
    scan_arguments,
    scan_code,
    scan_prose,
)


def test_the_plugin_list_comes_from_the_marketplace():
    assert len(PLUGINS) == 11
    assert all((ROOT / name).is_dir() for name in PLUGINS)
    assert set(LANDING_1) <= set(PLUGINS)


def test_every_argument_is_classified():
    found = scan_arguments()
    problems = []
    for path in sorted(set(found) | set(ARGUMENTS)):
        have = found.get(path, [])
        want = [name for name, _ in ARGUMENTS.get(path, [])]
        if have != want:
            added = [n for n in have if n not in want]
            removed = [n for n in want if n not in have]
            problems.append(f"{path}: new {added}, gone {removed}, found {have}, table {want}")
    assert not problems, "unclassified or stale arguments:\n" + "\n".join(problems)


def test_classes_are_known():
    unknown = [(path, name, cls) for path, rows in ARGUMENTS.items() for name, cls in rows if cls not in CLASSES]
    assert not unknown, f"unknown classes: {unknown}"


def test_target_cwd_is_only_for_a_dot_default():
    # A target-cwd row is a violation that must name a script whose argument really defaults to ".".
    for path, rows in ARGUMENTS.items():
        text = (ROOT / path).read_text(encoding="utf-8")
        for name, cls in rows:
            if cls == "target-cwd":
                assert "default='.'" in text or 'default="."' in text, f"{path}: {name} has no '.' default"


def test_pending_code_matches_the_tree():
    found = scan_code()
    stale = sorted(set(CODE) - set(found))
    wrong = {p: (CODE.get(p), n) for p, n in found.items() if CODE.get(p) != n}
    assert not stale, f"CODE lists files with no hit left (remove the entry): {stale}"
    assert not wrong, f"CODE disagrees with the tree (path: (table, found)): {wrong}"


def test_pending_prose_matches_the_tree():
    found = scan_prose()
    stale = sorted(set(PROSE) - set(found))
    wrong = {p: (PROSE.get(p), c) for p, c in found.items() if PROSE.get(p) != c}
    assert not stale, f"PROSE lists SKILL.md files with no hit left (remove the entry): {stale}"
    assert not wrong, f"PROSE disagrees with the tree (path: (table, found)): {wrong}"


def test_detectors_on_synthetic_sources(tmp_path):
    script = tmp_path / "tool.py"
    script.write_text(
        textwrap.dedent(
            """
            import argparse, tempfile
            from pathlib import Path

            p = argparse.ArgumentParser()
            p.add_argument("--top")
            sub = p.add_subparsers()
            s = sub.add_parser("go")
            s.add_argument("target", "ignored")
            s.add_argument("--flag", action="store_true")
            here = Path.cwd()
            """
        ),
        encoding="utf-8",
    )
    assert found_arguments(script) == ["--top", "target", "--flag"]
    assert found_code(script) == 2  # the tempfile import and Path.cwd()

    bad = tmp_path / "bad.py"
    bad.write_text("import argparse\nname = 'x'\nargparse.ArgumentParser().add_argument(name)\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.py:3"):
        found_arguments(bad)

    skill = tmp_path / "SKILL.md"
    skill.write_text(
        "Write it Beside\nthe plan, in the Current   Directory,\nvia `--out` and MKTEMP.\n", encoding="utf-8"
    )
    assert found_prose(skill) == {"mktemp": 1, "--out": 1, "beside the": 1, "current directory": 1}

    quiet = tmp_path / "quiet.sh"
    quiet.write_text("echo hello\n", encoding="utf-8")
    assert found_code(quiet) == 0
    assert found_prose(quiet) == {}


def test_the_resolver_is_exempt_by_name_only(tmp_path):
    body = "import tempfile\nroot = tempfile.gettempdir()\n"
    (tmp_path / "runfiles.py").write_text(body, encoding="utf-8")
    (tmp_path / "myrunfiles.py").write_text(body, encoding="utf-8")
    assert found_code(tmp_path / "runfiles.py") == 0
    assert found_code(tmp_path / "myrunfiles.py") == 2


def test_the_file_scan_sees_untracked_files_and_survives_a_plain_rm(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "kept.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "gone.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    git("add", "kept.py", "gone.py", ".gitignore")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "seed")
    (tmp_path / "gone.py").unlink()  # rm, not git rm
    (tmp_path / "fresh.py").write_text("x = 3\n", encoding="utf-8")  # untracked
    (tmp_path / "ignored.py").write_text("x = 4\n", encoding="utf-8")
    assert _tracked("*.py", root=tmp_path) == ["fresh.py", "kept.py"]
