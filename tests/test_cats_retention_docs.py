"""The fuzzing skills say retention spares a run that may still be in progress (#159)."""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SKILLS = [REPO / "test-api-fuzzing" / "skills" / name / "SKILL.md" for name in ("run", "report")]


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_skill_says_a_run_in_progress_is_never_pruned(path):
    text = flat(path)
    assert "A run that may still be in progress is never pruned" in text
    assert "finished_at" in text
    assert "24 hours after its last change or its last read" in text
    assert ".running" in text


def test_run_says_readers_of_a_finished_run_leave_no_sidecars_and_a_prune_removes_leftovers():
    text = flat(SKILLS[0])
    assert "a reader of a finished run opens it immutable and leaves no `-wal` or `-shm` files" in text
    assert (
        "A prune also removes a `-wal`, `-shm` or `.classifying` file whose database is gone and an HTML report whose run has "
        "neither a database nor a raw report, once they are 24 hours old" in text
    )


def test_architecture_says_a_run_in_progress_is_spared():
    text = flat(REPO / "docs" / "ARCHITECTURE.md")
    assert "unfinished run is kept for 24 hours after its last change" in text
    assert "`cats-results.<run_id>.running` marker" in text


def test_architecture_says_the_last_read_counts_too():
    text = flat(REPO / "docs" / "ARCHITECTURE.md")
    assert "an unfinished run is kept for 24 hours after its last change or its last read" in text
