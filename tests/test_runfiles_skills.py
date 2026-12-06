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
    assert "runfiles.py open" in text or "defaults to `--run latest`" in text, rel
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
        if not [r for r in refs if r != own]:
            continue
        if re.search(
            r"\b(?:never|not) (?:invoke|run)\b|\bis not\b.*\bavailable\b|\bavailable skills?\b", sentence, re.IGNORECASE
        ):
            continue
        window = " ".join(sentences[i : i + 2])
        if "--run" not in window:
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
