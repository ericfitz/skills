"""The fuzzing skills and architecture describe crash leftovers and the CATS working directory (#160)."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / "test-api-fuzzing" / "skills"


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_run_says_stale_headers_are_swept_and_cats_runs_in_the_scratch():
    text = flat(SKILLS / "run" / "SKILL.md")
    assert "removes the `cats-headers*` files of earlier runs of the same target at start" in text
    assert "unless that run may still be in progress" in text
    assert "CATS itself runs with the run's scratch (`work/run/`) as its working directory" in text
    assert "still run in the repository root" in text


def test_init_says_extra_args_paths_are_absolute():
    text = flat(SKILLS / "init" / "SKILL.md")
    assert "a file named in `cats.extra_args` must be an absolute path" in text


def test_report_says_an_orphan_raw_report_is_pruned_beyond_keep_runs():
    text = flat(SKILLS / "report" / "SKILL.md")
    assert "a raw report with no database is pruned once it is beyond `keep_runs` and a day old" in text


def test_architecture_names_sibling_scratch():
    text = flat(REPO / "docs" / "ARCHITECTURE.md")
    assert "`sibling_scratch(run, skill)`" in text


def test_readme_warns_about_relative_extra_args_paths():
    text = flat(REPO / "README.md")
    assert "A relative file path in `cats.extra_args` now resolves against the run's scratch" in text
