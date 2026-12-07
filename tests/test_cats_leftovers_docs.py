"""The fuzzing skills and architecture describe crash leftovers and the CATS working directory (#160)."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / "test-api-fuzzing" / "skills"


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_run_says_stale_headers_are_swept_and_cats_runs_in_the_scratch():
    text = flat(SKILLS / "run" / "SKILL.md")
    assert "removes the `cats-headers*` files of earlier runs of the same target at start" in text
    assert "as soon as that run is no longer alive" in text
    assert "CATS itself runs with the run's scratch (`work/run/`) as its working directory" in text
    assert "still run in the repository root" in text


def test_run_says_what_spares_a_run_and_which_gates_each_cleanup_obeys():
    text = flat(SKILLS / "run" / "SKILL.md")
    assert (
        "any of its files, the `.running` marker included, changed within 24 hours; a marker older than that spares nothing"
        in text
    )
    assert "This sweep runs on every run, even with `--no-prune` or `keep_runs: 0`" in text
    assert (
        "This cleanup shares the pruning gate: it is skipped by `--no-prune`, by `keep_runs: 0`, "
        "by a run with `--skip-parse` and by a contaminated run" in text
    )
    assert "A `.running` marker whose run has neither a database nor a raw report goes the same way" in text


def test_run_says_a_lock_tells_whether_an_earlier_run_is_alive():
    text = flat(SKILLS / "run" / "SKILL.md")
    assert "holds an exclusive lock on `cats-run.lock` in its scratch directory while it works" in text
    assert "The lock file stays in the scratch directory after the run ends" in text
    assert "A process that inherited the lock descriptor and outlives CATS keeps the lock" in text
    assert "(its own lifetime, not the 24-hour rule)" in text
    assert "no 24-hour cap applies while the lock is held" in text
    assert "The 24-hour rule applies only to a run without a usable lock" in text


def test_init_says_extra_args_paths_are_absolute_and_a_relative_one_is_refused():
    text = flat(SKILLS / "init" / "SKILL.md")
    assert "a file named in `cats.extra_args` must be an absolute path" in text
    assert "`run` refuses a relative value" in text
    assert "before any hook runs, and prints the absolute path to use instead" in text


def test_report_says_an_orphan_raw_report_is_pruned_beyond_keep_runs():
    text = flat(SKILLS / "report" / "SKILL.md")
    assert "a raw report with no database is pruned once it is beyond `keep_runs` and a day old" in text


def test_architecture_describes_sibling_scratch_and_the_orphan_lifetime():
    text = flat(REPO / "docs" / "ARCHITECTURE.md")
    assert (
        "`test-api-fuzzing` also asks the resolver for `sibling_scratch(run, skill)`, a read-only listing of "
        "`(run id, work/<skill>)` for every other run of the run's target (it creates nothing, and skips links, "
        "non-run names and runs of another layout or target), which `run` uses to sweep the token-bearing "
        "`cats-headers*` files that a crashed earlier run left in `work/run/`."
    ) in text
    assert "and so are raw reports with no database once beyond `keep_runs` and a day old" in text


def test_readme_says_a_relative_extra_args_path_is_refused_and_orphans_are_deleted():
    text = flat(REPO / "README.md")
    assert (
        "A relative file path in `cats.extra_args` now resolves against the run's scratch, so `run` refuses one that "
        "names a file under the repository root, before any hook runs; make it absolute."
    ) in text
    assert "is now deleted by the next trusted `run` or by `prune` once it is beyond `keep_runs` and a day old" in text
