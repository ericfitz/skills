"""The structural test for file handling (#156): every argument classified, no temp directory, cwd read or old wording.

A new argument must be classified in ``tests/runfiles_structure.py``; a new temp-directory or cwd use, or a retired
phrase in a SKILL.md, fails here. There is no table of pending violations to add to.
"""

from __future__ import annotations

import ast
import re
import subprocess
import textwrap
from pathlib import Path

import gen_runfiles
import pytest
from runfiles_structure import (
    ARGUMENTS,
    CLASSES,
    LANDING_1,
    LANDING_2,
    LANDING_3,
    PLUGINS,
    ROOT,
    _tracked,
    found_arguments,
    found_code,
    found_prose,
    plugin_scripts,
    scan_arguments,
    scan_code,
    scan_prose,
    skill_files,
)


def test_the_plugin_list_comes_from_the_marketplace():
    assert len(PLUGINS) == 11
    assert all((ROOT / name).is_dir() for name in PLUGINS)
    assert set(LANDING_2) == {"test-api-fuzzing"}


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


def test_no_plugin_script_names_a_temp_directory_or_the_cwd():
    assert scan_code() == {}


def test_no_skill_uses_the_retired_wording():
    assert scan_prose() == {}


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
        "Write it Beside\nthe plan, in the Current   Directory,\nvia `--out` and MKTEMP.\n"
        "Not --outdated, --output, or --out-dir.\n",
        encoding="utf-8",
    )
    assert found_prose(skill) == {"mktemp": 1, "--out": 2, "beside the": 1, "current directory": 1}

    quiet = tmp_path / "quiet.sh"
    quiet.write_text("echo hello\n", encoding="utf-8")
    assert found_code(quiet) == 0
    assert found_prose(quiet) == {}


@pytest.mark.parametrize(
    "line",
    [
        'root = Path("/tmp/estack-x")',
        'base = os.environ.get("TMPDIR")',
        "out=${TMPDIR:-/tmp}/x.$$",
        'out="$TMPDIR/x"',
        'here = Path(".")',
        "here = Path('.')",
        "here = Path().resolve()",
        "here = os.curdir",
        "import tempfile",
        "here = Path.cwd()",
    ],
)
def test_every_code_token_is_detected(tmp_path, line):
    script = tmp_path / "tool.py"
    script.write_text(f"{line}\n", encoding="utf-8")
    assert found_code(script) == 1


@pytest.mark.parametrize(
    ("text", "token"),
    [
        ("Write it to /tmp/plan.txt.", "/tmp/"),
        ("Write it to $TMPDIR/plan.txt.", "$tmpdir"),
        ("Run tool -o <path> now.", "-o <path>"),
        ("Run tool --out <path> now.", "--out"),
    ],
)
def test_every_prose_token_is_detected(tmp_path, text, token):
    skill = tmp_path / "SKILL.md"
    skill.write_text(text + "\n", encoding="utf-8")
    assert token in found_prose(skill)


def test_every_runfiles_py_is_a_generated_copy():
    allowed = {f"{plugin}/scripts/runfiles.py" for plugin in gen_runfiles.PLUGINS}
    found = {p for p in _tracked("*runfiles.py") if p.rsplit("/", 1)[-1] == "runfiles.py"}
    stray = sorted(found - allowed - {"scripts/runfiles.py"})
    assert not stray, f"not a generated copy (the scan exempts runfiles.py by name): {stray}"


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


def _plugin_of(path: str) -> str:
    return path.split("/", 1)[0]


def test_every_plugin_is_accounted_for():
    assert set(LANDING_1 + LANDING_2 + LANDING_3) | {"test-ui"} == set(PLUGINS)


def test_no_plugin_script_imports_tempfile_or_reads_the_cwd():
    offenders = []
    for path in plugin_scripts():
        if not path.endswith(".py") or Path(path).name == "runfiles.py":
            continue
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"), filename=path)):
            if isinstance(node, ast.Import) and any(a.name == "tempfile" for a in node.names):
                offenders.append(f"{path}:{node.lineno}: imports tempfile")
            elif isinstance(node, ast.ImportFrom) and node.module == "tempfile":
                offenders.append(f"{path}:{node.lineno}: imports from tempfile")
            elif (
                isinstance(node, ast.Attribute)
                and node.attr in ("cwd", "getcwd")
                and isinstance(node.value, ast.Name)
                and node.value.id in ("Path", "os")
            ):
                offenders.append(f"{path}:{node.lineno}: reads the cwd")
    assert not offenders, offenders


def test_no_old_name_is_left_in_prose():
    files = [p for p in skill_files() if _plugin_of(p) in LANDING_1]
    files.append("discover/references/running-discovery.md")
    assert len(files) == 28
    banned = ("synthesis_sha256", "--synthesis", "--resilience", "--exposure", "--input")
    problems = []
    for path in files:
        text = " ".join((ROOT / path).read_text(encoding="utf-8").split())
        problems += [f"{path}: {token}" for token in banned if token in text]
        # `<run_dir>` is the defined term; only a path built under it other than the graph's own directory is stale
        problems += [f"{path}: {hit}" for hit in re.findall(r"<run_dir>/(?!graphify-out/)\S*", text)]
        for hit in re.finditer(r"depscan\.json", text):
            before = text[max(0, hit.start() - 120) : hit.start()]
            if "runfiles.py" not in before and "sealed in the run" not in before:  # the key form only
                problems.append(f"{path}: depscan.json without a run-id form")
    assert not problems, problems


def test_no_old_name_is_left_in_fuzzing_prose():
    files = [p for p in skill_files() if _plugin_of(p) in LANDING_2]
    files.append("test-api-fuzzing/agents/cats-run.md")
    assert len(files) == 7
    banned = (
        "--db",
        "--results-dir",
        "results_dir",
        "test/results/cats",
        "--report",
        "report-<run_id>",
        "cats-results-<run_id>",
        "scratch file",
        "scratch rules",
        "throwaway copy",
        "temporary file",
    )
    problems = []
    for path in files:
        text = " ".join((ROOT / path).read_text(encoding="utf-8").split())
        problems += [f"{path}: {token}" for token in banned if token in text]
    assert not problems, problems


_REJECTED_ONLY = re.compile(r"dedupe_plan_file")


def _bare_dedupe_plan_file(text: str) -> bool:
    """The check test_no_old_name_is_left_in_localization_prose applies to one document."""
    text = " ".join(text.split())
    return any(not text[hit.end() :].lstrip("`").startswith(" is rejected") for hit in _REJECTED_ONLY.finditer(text))


def test_a_bare_dedupe_plan_file_is_flagged_and_the_rejected_form_is_not():
    assert _bare_dedupe_plan_file("Set `dedupe_plan_file` to a path.")
    assert _bare_dedupe_plan_file("It is `dedupe_plan_file`, a key. A config with `dedupe_plan_file` is rejected.")
    assert not _bare_dedupe_plan_file("A config with `dedupe_plan_file` is rejected.")
    assert not _bare_dedupe_plan_file("A config with dedupe_plan_file\nis rejected.")


def test_no_old_name_is_left_in_localization_prose():
    files = [p for p in skill_files() if _plugin_of(p) == "localization"]
    assert len(files) == 7
    banned = (
        "/tmp/",
        "$TMPDIR",
        "old-<basename>",
        ".bak",
        "--config",
        "--output",
        "`-o`",
        "localization_dedup_plan",
        "walked up from",
        "Walks up from",
        "current directory",
    )
    problems = []
    for path in files:
        text = " ".join((ROOT / path).read_text(encoding="utf-8").split())
        problems += [f"{path}: {token}" for token in banned if token in text]
        # the retired config key may be named only where a sentence says it is rejected
        if _bare_dedupe_plan_file(text):
            problems.append(f"{path}: dedupe_plan_file outside a sentence saying it is rejected")
        if path == "localization/skills/backfill/SKILL.md":
            problems += [
                f"{path}: missing {token}"
                for token in (
                    "runfiles.py open --skill localization:backfill",
                    "dedupe-plan.<run_id>.txt",
                    "--run <run_id>",
                )
                if token not in text
            ]
    assert not problems, problems
