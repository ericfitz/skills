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
    ARGV_BY_HAND,
    _tracked,
    diff_arguments,
    entry_scripts,
    found_argv,
    found_arguments,
    found_code,
    found_prose,
    plugin_scripts,
    scan_argv,
    scan_arguments,
    scan_code,
    scan_prose,
    skill_files,
    subparser_names,
    uses_runfiles,
)


def test_the_plugin_list_comes_from_the_marketplace():
    assert len(PLUGINS) == 12
    assert all((ROOT / name).is_dir() for name in PLUGINS)
    assert set(LANDING_2) == {"test-api-fuzzing"}


def test_every_argument_is_classified():
    problems = diff_arguments(scan_arguments(), ARGUMENTS)
    assert not problems, "unclassified or stale arguments:\n" + "\n".join(problems)


def test_diff_arguments_sees_a_gone_a_new_an_emptied_and_a_reordered_row():
    table = {"a.py": [("--x", "value"), ("--y", "run")]}
    assert diff_arguments({"a.py": ["--x", "--y"]}, table) == []
    assert diff_arguments({}, {}) == []
    (gone,) = diff_arguments({"a.py": ["--x"]}, table)
    assert "gone ['--y']" in gone and "new []" in gone
    (new,) = diff_arguments({"a.py": ["--x", "--y", "--z"]}, table)
    assert "new ['--z']" in new and "gone []" in new
    (unlisted,) = diff_arguments({"a.py": ["--x", "--y"], "b.py": ["--q"]}, table)
    assert unlisted.startswith("b.py:") and "new ['--q']" in unlisted  # a script with no table row at all
    both = diff_arguments({"b.py": ["--q"]}, table)
    assert [line.split(":")[0] for line in both] == ["a.py", "b.py"]  # a row with no arguments at all is "gone"
    assert "gone ['--x', '--y']" in both[0]
    (reordered,) = diff_arguments({"a.py": ["--y", "--x"]}, table)
    assert "new []" in reordered and "gone []" in reordered  # same names, different order


def test_no_plugin_script_parses_argv_by_hand():
    assert scan_argv() == []
    for path in ARGV_BY_HAND:
        assert found_argv(ROOT / path), f"{path} no longer reads sys.argv; drop its ARGV_BY_HAND row"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import sys\nflags = sys.argv[1:]\n", True),
        ("from sys import argv\n", True),
        ("import sys\nsys.exit(0)\n", False),
        ("class A:\n    argv = 1\nA.argv\n", False),
        ("import sys as s\nflags = s.argv[1:]\n", True),
        ("import sys as s\nimport os as o\nflags = o.argv\n", False),
    ],
)
def test_found_argv_on_synthetic_sources(tmp_path, source, expected):
    script = tmp_path / "tool.py"
    script.write_text(source, encoding="utf-8")
    assert found_argv(script) is expected


def test_a_script_that_parses_argv_by_hand_is_flagged(tmp_path, monkeypatch):
    import runfiles_structure

    (tmp_path / "scripts").mkdir()
    hand = tmp_path / "scripts" / "hand.py"
    hand.write_text("import sys\nroot = sys.argv[1]\n", encoding="utf-8")
    argp = tmp_path / "scripts" / "argp.py"
    argp.write_text("import argparse, sys\np = argparse.ArgumentParser()\np.add_argument('--x')\nsys.argv\n")
    monkeypatch.setattr(runfiles_structure, "ROOT", tmp_path)
    monkeypatch.setattr(runfiles_structure, "plugin_scripts", lambda: ["scripts/hand.py", "scripts/argp.py"])
    assert runfiles_structure.scan_argv() == ["scripts/hand.py"]
    monkeypatch.setitem(runfiles_structure.ARGV_BY_HAND, "scripts/hand.py", "a reason")
    assert runfiles_structure.scan_argv() == []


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


_READS_A_COPY = re.compile(r"sealed_path\((?:[^()]|\([^()]*\))*\)\s*\.(?:exists|is_file|unlink|read_)")


def test_no_plugin_script_reads_or_tests_a_sealed_path():
    """A stored key's file is a copy of the database's document: ask is_sealed, read_json or read_sealed_bytes."""
    offenders = []
    for path in plugin_scripts():
        if not path.endswith(".py") or Path(path).name == "runfiles.py":
            continue
        text = (ROOT / path).read_text(encoding="utf-8")
        offenders += [f"{path}:{text.count(chr(10), 0, m.start()) + 1}" for m in _READS_A_COPY.finditer(text)]
    assert not offenders, offenders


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


_CWD_NAMES = ("cwd", "getcwd", "getcwdb")
_CWD_ROOTS = ("os", "Path", "pathlib")


def _attribute_root(node: ast.expr) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _bound_roots(tree: ast.AST) -> set[str]:
    """The names an ``os`` or ``pathlib`` import binds in ``tree``: ``import os as o``, ``from pathlib import Path as P``."""
    roots = set(_CWD_ROOTS)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.asname for a in node.names if a.name in ("os", "pathlib") and a.asname}
        elif isinstance(node, ast.ImportFrom) and node.module in ("os", "pathlib") and node.level == 0:
            roots |= {a.asname or a.name for a in node.names if a.name != "*"}
    return roots


def cwd_reads(tree: ast.AST) -> list[tuple[int, str]]:
    """Every spelling of a cwd read: a called ``X.cwd``/``getcwd``/``getcwdb`` whatever ``X`` is (an alias such as
    ``P.cwd()`` included), an uncalled one on ``os``/``Path``/``pathlib`` or on a name an ``os``/``pathlib`` import
    binds (``f = os.getcwd``, ``f = P.cwd``), ``from os``/``from pathlib`` importing one of the names, and a star
    import from either. An uncalled attribute on anything else (``args.cwd``) is a value."""
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    roots = _bound_roots(tree)
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _CWD_NAMES:
            if id(node) in called or _attribute_root(node.value) in roots:
                hits.append((node.lineno, f"reads the cwd ({node.attr})"))
        elif isinstance(node, ast.ImportFrom) and node.module in ("os", "pathlib"):
            hits += [(node.lineno, f"imports {a.name} from {node.module}") for a in node.names if a.name in _CWD_NAMES]
            hits += [(node.lineno, f"star-imports {node.module}") for a in node.names if a.name == "*"]
    return hits


def test_no_plugin_script_imports_tempfile_or_reads_the_cwd():
    offenders = []
    for path in plugin_scripts():
        if not path.endswith(".py") or Path(path).name == "runfiles.py":
            continue
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"), filename=path)
        offenders += [f"{path}:{line}: {what}" for line, what in cwd_reads(tree)]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(a.name == "tempfile" for a in node.names):
                offenders.append(f"{path}:{node.lineno}: imports tempfile")
            elif isinstance(node, ast.ImportFrom) and node.module == "tempfile":
                offenders.append(f"{path}:{node.lineno}: imports from tempfile")
    assert not offenders, offenders


@pytest.mark.parametrize(
    "source",
    [
        "from os import getcwd\n",
        "from pathlib import Path\nfrom os import getcwdb as g\n",
        "import pathlib\nhere = pathlib.Path.cwd()\n",
        "from pathlib import Path as P\nhere = P.cwd()\n",
        "import os\nhere = os.getcwdb()\n",
        "import os\nhere = os.getcwd()\n",
        "import os\nf = os.getcwd\n",
        "from pathlib import Path as P\nf = P.cwd\n",
        "import os as o\nf = o.getcwd\n",
        "from os import *\n",
        "from pathlib import *\n",
    ],
)
def test_every_cwd_spelling_is_detected(source):
    assert cwd_reads(ast.parse(source))


@pytest.mark.parametrize(
    "source",
    [
        "cwd = Path(args.cwd) if args.cwd else None\n",
        "from os import path\n",
        "import os\nos.chdir('x')\n",
        "import os as o\nname = args.cwd\n",
    ],
)
def test_a_value_named_cwd_is_not_a_cwd_read(source):
    assert not cwd_reads(ast.parse(source))


# Trade-off: "e.g.", "i.e.", "etc." and "vs." do not end a sentence, so a real sentence that ends in "etc." or "vs."
# runs on into the next one and a bare mention there is excused by a form in the earlier sentence.
_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)[.!?:](?=\s|$)")


def _span_of(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence around ``text[start:end]``: from the last sentence end before it to the next one after it."""
    before = [m.end() for m in _SENTENCE_END.finditer(text, 0, start)]
    after = _SENTENCE_END.search(text, end)
    return (before[-1] if before else 0), (after.start() if after else len(text))


def bare_depscan_mentions(text: str) -> list[int]:
    """Offsets of ``depscan.json`` whose own sentence holds neither ``runfiles.py path`` nor ``sealed in the run``.
    A bullet, a table row and a heading each start a sentence: a line beginning ``- ``, ``* ``, ``|`` or ``#`` is
    split off before whitespace is collapsed. Backticks play no part: a backtick span is read as plain text."""
    text = " ".join(re.sub(r"\n(?=[ \t]*(?:[-*] |[|#]))", " . ", text).split())
    bare = []
    for hit in re.finditer(r"depscan\.json", text):
        lo, hi = _span_of(text, hit.start(), hit.end())
        sentence = text[lo:hi]
        if not any(form in sentence for form in ("runfiles.py path", "sealed in the run")):
            bare.append(hit.start())
    return bare


def test_a_depscan_mention_needs_its_run_id_form_in_its_own_sentence():
    unrelated = "See `runfiles.py path` for the root. " + "x" * 12 + " Then read depscan.json now."
    assert bare_depscan_mentions(unrelated)  # an earlier sentence's mention does not count, however near
    assert bare_depscan_mentions("Mentions runfiles.py path here. " + "y" * 50 + " The depscan.json is next.")
    long_sentence = "Resolve it with " + "`runfiles.py path <run_id> depscan.json`" + ", and so on " + "z" * 200 + "."
    assert not bare_depscan_mentions(long_sentence)
    spread = "The scan is depscan.json, " + "w" * 200 + " which is sealed in the run."
    assert not bare_depscan_mentions(spread)  # same sentence, 200+ characters apart
    assert not bare_depscan_mentions("Run `runfiles.py path depscan.json` first.")
    assert bare_depscan_mentions("Run `cat depscan.json` first.")


@pytest.mark.parametrize("abbreviation", ["e.g.", "i.e.", "etc.", "vs."])
def test_an_abbreviation_does_not_end_the_sentence_for_the_depscan_rule(abbreviation):
    text = f"Resolve it with `runfiles.py path`, {abbreviation} depscan.json."
    assert not bare_depscan_mentions(text)


def test_a_stray_backtick_does_not_change_the_sentence_rule():
    assert not bare_depscan_mentions("A stray ` here. Run `runfiles.py path depscan.json` now.")
    assert bare_depscan_mentions("A stray ` here. Read depscan.json now.")
    # a stray backtick never stretches a span over a later bare mention
    assert bare_depscan_mentions("A stray ` here. Read depscan.json now. Use runfiles.py path` later.")


def test_a_fenced_block_is_read_by_the_sentence_rule():
    assert not bare_depscan_mentions("Run it:\n```\nrunfiles.py path RUN depscan.json\n```\n")
    assert bare_depscan_mentions("Run it:\n```\ncat depscan.json\n```\n")


@pytest.mark.parametrize(
    "text",
    [
        "- Reads `runfiles.py path RUN stack.json`\n- Reads depscan.json",
        "* Reads `runfiles.py path RUN stack.json`\n* Reads depscan.json",
        "| Reads `runfiles.py path RUN stack.json` | x |\n| Reads depscan.json | y |",
        "# Seal it with runfiles.py path\n# Reads depscan.json",
    ],
)
def test_a_bullet_row_or_heading_is_its_own_sentence_for_the_depscan_rule(text):
    assert bare_depscan_mentions(text)


def test_a_bullet_that_carries_its_own_run_id_form_passes():
    assert not bare_depscan_mentions("- Reads `runfiles.py path RUN depscan.json`\n- Reads sealed stack.json")


def test_no_old_name_is_left_in_prose():
    files = [p for p in skill_files() if _plugin_of(p) in LANDING_1]
    files.append("discover/references/running-discovery.md")
    assert len(files) == 28
    banned = ("synthesis_sha256", "--synthesis", "--resilience", "--exposure", "--input")
    problems = []
    for path in files:
        raw = (ROOT / path).read_text(encoding="utf-8")
        text = " ".join(raw.split())
        problems += [f"{path}: {token}" for token in banned if token in text]
        # `<run_dir>` is the defined term; a path built under it is stale
        problems += [f"{path}: {hit}" for hit in re.findall(r"<run_dir>/\S*", text)]
        problems += [f"{path}: depscan.json without a run-id form" for _ in bare_depscan_mentions(raw)]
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


def _tree(tmp_path, files):
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(text), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "source",
    [
        "import runfiles\n",
        "from runfiles import cli_target\n",
        "import importlib\nrunfiles = importlib.import_module('runfiles')\n",
        "from importlib import import_module\nimport_module('runfiles')\n",
        "import importlib\nimportlib.import_module(name='runfiles')\n",
        "__import__(name='runfiles')\n",
        "runfiles = __import__('runfiles')\n",
        "from . import runfiles\n",
        "from .runfiles import x\n",
    ],
)
def test_uses_runfiles_sees_every_direct_spelling(tmp_path, source):
    _tree(tmp_path, {"plug/scripts/tool.py": source})
    assert uses_runfiles(tmp_path / "plug/scripts/tool.py", root=tmp_path)


def test_uses_runfiles_follows_a_sibling_module_and_a_package_module(tmp_path):
    _tree(
        tmp_path,
        {
            "plug/scripts/viasibling.py": "import helper\n",
            "plug/scripts/helper.py": "import runfiles\n",
            "plug/scripts/viapkg.py": "import pkg.mod\n",
            "plug/scripts/viafrom.py": "from pkg import mod\n",
            "plug/scripts/pkg/__init__.py": "",
            "plug/scripts/pkg/mod.py": "from runfiles import x\n",
            "plug/scripts/pkg/rel.py": "from . import mod\n",
            "plug/scripts/clean.py": "import json\nimport pkg.plain\n",
            "plug/scripts/pkg/plain.py": "x = 1\n",
        },
    )
    for name in ("viasibling", "viapkg", "viafrom", "pkg/rel"):
        assert uses_runfiles(tmp_path / f"plug/scripts/{name}.py", root=tmp_path), name
    assert not uses_runfiles(tmp_path / "plug/scripts/clean.py", root=tmp_path)


def test_uses_runfiles_reads_a_shell_script_that_names_the_resolver(tmp_path):
    _tree(tmp_path, {"a.sh": 'python3 "$ROOT/runfiles.py" path x\n', "b.sh": "echo hi\n"})
    assert uses_runfiles(tmp_path / "a.sh", root=tmp_path)
    assert not uses_runfiles(tmp_path / "b.sh", root=tmp_path)


def test_uses_runfiles_ignores_a_comment_line_in_a_shell_script(tmp_path):
    _tree(
        tmp_path,
        {
            "c.sh": "# see runfiles.py\n   # python3 runfiles.py\necho hi\n",
            "d.sh": "# see runfiles.py\npython3 runfiles.py path x\n",
        },
    )
    assert not uses_runfiles(tmp_path / "c.sh", root=tmp_path)
    assert uses_runfiles(tmp_path / "d.sh", root=tmp_path)


def test_uses_runfiles_ignores_a_string_or_a_comment_and_ends_on_an_import_cycle(tmp_path):
    _tree(
        tmp_path,
        {
            "plug/scripts/talk.py": '# import runfiles\n"""import runfiles"""\nx = "runfiles"\n',
            "plug/scripts/one.py": "import two\n",
            "plug/scripts/two.py": "import one\n",
        },
    )
    assert not uses_runfiles(tmp_path / "plug/scripts/talk.py", root=tmp_path)
    assert not uses_runfiles(tmp_path / "plug/scripts/one.py", root=tmp_path)


def test_a_non_literal_add_parser_raises_with_the_file_and_line(tmp_path):
    _tree(
        tmp_path,
        {
            "p.py": "import argparse\nsub = argparse.ArgumentParser().add_subparsers()\nsub.add_parser('ok')\nsub.add_parser(NAME)\n"
        },
    )
    with pytest.raises(ValueError, match=r"p\.py:4"):
        subparser_names(tmp_path / "p.py")


def test_two_scripts_with_one_name_in_two_plugins_stay_two_entries():
    paths = ["a/scripts/tool.py", "b/scripts/tool.py", "a/scripts/lib/inner.py"]
    assert entry_scripts(paths) == ["a/scripts/tool.py", "b/scripts/tool.py"]


_SHORT_FORM = re.compile(r"(?<![/\w])runfiles\.py\s+[a-z]")
_PREFIXED_FORM = "${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py"


def short_form_without_declaration(text: str) -> bool:
    """True when ``text`` runs the short form ``runfiles.py <verb>`` but never names the prefixed script path."""
    return bool(_SHORT_FORM.search(text)) and _PREFIXED_FORM not in text


def test_the_short_form_check_flags_an_undeclared_use():
    assert short_form_without_declaration("run `runfiles.py open --skill a:b` first")
    assert not short_form_without_declaration(
        "run `runfiles.py open x`; `runfiles.py` is `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`"
    )
    assert not short_form_without_declaration("run `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open x`")
    assert not short_form_without_declaration("the runfiles.py, in prose")


def test_every_skill_using_the_short_runfiles_form_names_the_prefixed_script_path():
    undeclared = [
        path for path in skill_files() if short_form_without_declaration((ROOT / path).read_text(encoding="utf-8"))
    ]
    assert not undeclared, (
        f"short `runfiles.py <verb>` with no ${{CLAUDE_PLUGIN_ROOT}}/scripts/runfiles.py: {undeclared}"
    )
