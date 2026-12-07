"""stagedwrite.write_text: a reader sees the old file or the new one, and a failure leaves nothing staged."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import stagedwrite


def test_it_writes_the_text_and_leaves_only_the_file(tmp_path):
    target = tmp_path / "out.json"
    stagedwrite.write_text(target, "one\n")
    stagedwrite.write_text(target, "two\n")  # a second run replaces it
    assert target.read_text(encoding="utf-8") == "two\n"
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_a_failed_rename_keeps_the_earlier_file_and_removes_the_staged_one(tmp_path, monkeypatch):
    target = tmp_path / "out.json"
    target.write_text("earlier\n", encoding="utf-8")

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(stagedwrite, "os", SimpleNamespace(replace=refuse))
    with pytest.raises(OSError, match="disk full"):
        stagedwrite.write_text(target, "new\n")
    assert target.read_text(encoding="utf-8") == "earlier\n"
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_a_failed_stage_leaves_nothing(tmp_path):
    with pytest.raises(OSError):
        stagedwrite.write_text(tmp_path / "missing-dir" / "out.json", "x")
    assert list(tmp_path.iterdir()) == []
