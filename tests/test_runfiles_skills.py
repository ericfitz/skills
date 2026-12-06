"""Every skill works in a run and hands ``--run <id>``, never a directory (#156, landing 1 Task 7)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SKILLS = [
    *(
        f"discover/skills/{name}/SKILL.md"
        for name in [
            "service",
            "package",
            "config",
            "security",
            "platform",
            "network",
            "synthesize",
            "dependency-model",
            "dependency-report",
            "exposure",
            "resilience",
            "stack",
            "topology",
            "docs",
            "personas",
            "journeys",
            "access-matrix",
        ]
    ),
    *(
        f"test-integration/skills/{name}/SKILL.md"
        for name in ["conventions", "critique", "state", "integration-test-plan", "chaos-plan"]
    ),
    *(f"report/skills/{name}/SKILL.md" for name in ["profile", "project"]),
]

FORBIDDEN = ("handed a run dir", "handing it the run dir", "handing each the run dir", "the run dir you were handed")
SKILL_REF = re.compile(
    r"`/?(?:discover|test-integration|report):[a-z-]+`|/(?:discover|test-integration|report):[a-z-]+"
)


def flat(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())


def frontmatter_hint(rel: str) -> str | None:
    lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
    for line in lines[1 : lines.index("---", 1)]:
        if line.startswith("argument-hint:"):
            return line.split(":", 1)[1].strip().strip('"')
    return None


def usage_line(rel: str) -> str:
    plugin, _, skill = rel.split("/")[0], None, rel.split("/")[2]
    prefix = f"    /{plugin}:{skill}"
    for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return line.strip()
    raise AssertionError(f"{rel}: no usage line starting {prefix!r}")


def test_there_are_24_skills():
    assert len(SKILLS) == 24 == len(set(SKILLS))
    for rel in SKILLS:
        assert (ROOT / rel).is_file(), rel


@pytest.mark.parametrize("rel", SKILLS)
def test_every_landing_1_skill_states_the_run_rule(rel):
    text = flat(rel)
    if rel == "report/skills/project/SKILL.md":
        assert "defaults to `--run latest`" in text and "runfiles.py join [path] --run latest" in text, rel
    else:
        assert "runfiles.py open" in text, rel
    assert "--run <id>" in text, rel
    if "report/skills/project" not in rel:
        assert "runfiles.py join" in text, rel


@pytest.mark.parametrize("rel", SKILLS)
def test_no_skill_hands_or_is_handed_a_directory(rel):
    text = flat(rel).lower()
    for phrase in FORBIDDEN:
        assert phrase not in text, f"{rel}: {phrase!r}"
    for token in ("mktemp", "scratchpad"):
        assert token not in text, f"{rel}: {token!r}"


@pytest.mark.parametrize("rel", SKILLS)
def test_an_invoking_skill_passes_run_and_target(rel):
    own = f"{rel.split('/')[0]}:{rel.split('/')[2]}"
    sentences = re.split(r"(?<=[.:;?!])\s+(?=[A-Z0-9*(])|\s+(?=##\s)|\s+-\s+(?=[A-Z`])", flat(rel))
    offenders = []
    for i, sentence in enumerate(sentences):
        if not re.search(r"\binvok(?:e|es|ed|ing)\b", sentence, re.IGNORECASE):
            continue
        refs = [r.strip("`/") for r in SKILL_REF.findall(sentence)]
        # report:project takes no target of its own: it reads the files it is handed
        if not [r for r in refs if r != own and r != "report:project"]:
            continue
        if re.search(
            r"\b(?:never|not) (?:invoke|run)\b|\bis not\b.*\bavailable\b|\bavailable skills?\b", sentence, re.IGNORECASE
        ):
            continue
        window = " ".join(sentences[i : i + 2])
        if "--run" not in window or not re.search(r"\btarget\b|\[path\]|<scan_root>|<path>", window):
            offenders.append(sentence[:120])
    assert not offenders, f"{rel}: {offenders}"


def test_profile_skills_do_not_learn_who_calls_them():
    for rel in ("discover/skills/stack/SKILL.md", "discover/skills/topology/SKILL.md"):
        text = flat(rel).lower()
        for caller in (
            "synthesize",
            "dependency-model",
            "integration-test-plan",
            "chaos-plan",
            "report:",
            "exposure",
            "resilience",
        ):
            assert caller not in text, f"{rel} names {caller!r}"
        assert "--run <id>" in text


@pytest.mark.parametrize("rel", SKILLS)
def test_argument_hints_agree_with_usage_lines(rel):
    hint = frontmatter_hint(rel)
    assert hint is not None, f"{rel}: no argument-hint"
    usage = usage_line(rel).split("#", 1)[0]
    assert re.findall(r"--[a-z-]+", hint) == re.findall(r"--[a-z-]+", usage), (hint, usage)
    assert ("[path]" in hint) == ("[path]" in usage), (hint, usage)
    if "report/skills/project" not in rel:
        assert "--run <id>" in hint, rel


@pytest.mark.parametrize("rel", SKILLS)
def test_a_skill_that_takes_a_run_says_how_it_joins_one(rel):
    if "report/skills/project" in rel:
        return
    text = flat(rel)
    assert "runfiles.py join [path] --run <id>" in text or "runfiles.py join [path] --run" in text, rel
    assert "`directory`" in text, rel


# ---- every `runfiles.py <verb> ...` command in prose is accepted by the real CLI ----

VERBS = "open|join|path|draft|seal|publish|scratch"
TARGET_VERBS = ("path", "draft", "seal", "publish", "scratch")
VALID_ID = "20261206T141503Z-3fa9c1"
COMMAND_SOURCES = [*SKILLS, "discover/references/running-discovery.md"]


def _load_resolver():
    import importlib.util

    spec = importlib.util.spec_from_file_location("runfiles_cli_under_test", ROOT / "discover/scripts/runfiles.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _commands(rel: str) -> list[tuple[str, str]]:
    """(verb, argument text) of every command: indented code lines, and backtick spans (whitespace collapsed)."""
    raw = (ROOT / rel).read_text(encoding="utf-8")
    found = []
    for line in raw.splitlines():
        match = re.match(rf"^\s{{4,}}(?:python3 )?\S*runfiles\.py ({VERBS})\b(.*)$", line)
        if match:
            found.append((match.group(1), match.group(2).split("#", 1)[0]))
    for match in re.finditer(rf"`(?:python3 )?\S*runfiles\.py ({VERBS})\b([^`]*)`", " ".join(raw.split())):
        found.append((match.group(1), match.group(2)))
    return [(verb, args) for verb, args in found if args.strip()]


def _argv(verb: str, args: str) -> list[str]:
    out = [verb]
    for token in args.replace("[", " ").replace("]", " ").split():
        if token in {"path", "<path>", "<repo>", "<scan_root>", "<target>"}:
            token = "/tmp/target"
        elif token in {"<run_id>", "<id>"}:
            token = VALID_ID
        elif token == "<plugin:skill>":
            token = "discover:x"
        elif token.startswith("<") and token.endswith(">"):
            token = "main"
        out.append(token)
    return out


def _check_command(resolver, verb: str, args: str) -> None:
    argv = _argv(verb, args)
    parsed, extra = resolver._build_parser().parse_known_args(argv)  # as resolver.main does
    if verb in ("path", "draft", "seal", "publish"):
        parsed.args = [*parsed.args, *extra]
        extra = [word for word in parsed.args if word.startswith("-")]
    assert not extra, f"unrecognized arguments: {extra}"
    if verb in TARGET_VERBS and verb != "scratch":
        assert len(parsed.args) == 2, f"{verb} needs [target] key: {args!r}"
        resolver._lookup(parsed.args[-1])
    if verb in ("open", "scratch"):
        resolver._check_skill(parsed.skill)
    if verb != "open" and parsed.run != "latest":
        resolver._check_run_id(parsed.run)
    if verb in TARGET_VERBS:
        assert re.search(r"\[?<?path>?\]?", args) and "path" in args, f"{verb} names no target: {args!r}"


def test_the_checker_rejects_a_bad_command():
    resolver = _load_resolver()
    for verb, args in (
        ("scratch", " --run <run_id> --skill docs"),
        ("scratch", " --run <run_id> --skill discover:docs"),
        ("path", " --run <run_id> depscan.json"),
        ("join", " [path] --run-id <id>"),
        ("open", " [path]"),
    ):
        with pytest.raises(Exception):  # noqa: B017
            _check_command(resolver, verb, args)
    _check_command(resolver, "scratch", " [path] --run <run_id> --skill discover:docs")
    _check_command(resolver, "path", " [path] --run <run_id> depscan.json")


@pytest.mark.parametrize("rel", COMMAND_SOURCES)
def test_every_runfiles_command_in_prose_parses_with_the_real_cli(rel):
    resolver = _load_resolver()
    commands = _commands(rel)
    for verb, args in commands:
        try:
            _check_command(resolver, verb, args)
        except Exception as exc:
            raise AssertionError(f"{rel}: runfiles.py {verb}{args}: {exc}") from exc


def test_the_extractor_finds_the_commands_it_is_meant_to_check():
    docs = {verb for verb, _ in _commands("discover/skills/docs/SKILL.md")}
    assert {"open", "join", "scratch"} <= docs
    assert "path" in {verb for verb, _ in _commands("discover/skills/config/SKILL.md")}
