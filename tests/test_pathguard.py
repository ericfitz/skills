# tests/test_pathguard.py
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import pathguard
from pathguard import inside


def test_plain_inside_and_outside(tmp_path):
    root = tmp_path / "repo"
    (root / "a").mkdir(parents=True)
    (root / "a" / "b.json").write_text("{}", encoding="utf-8")
    sibling = tmp_path / "repo2"
    sibling.mkdir()
    assert inside(root / "a" / "b.json", root)
    assert inside(root, root)
    assert not inside(sibling / "x.json", root)
    assert not inside(tmp_path / "x.json", root)


def test_a_leaf_that_does_not_exist_yet_is_judged_by_its_parent(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    assert inside(root / "new" / "deeper" / "out.json", root)
    assert not inside(tmp_path / "new" / "out.json", root)


def test_a_symlinked_parent_is_followed(tmp_path):
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(root / "sub", target_is_directory=True)
    assert inside(link / "x.json", root)


def test_case_variant_path_is_inside_on_a_case_insensitive_filesystem(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    flipped = Path(str(root).swapcase())
    if flipped == root or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    assert inside(flipped / "out.json", root)


def test_the_filesystem_is_asked_when_the_strings_differ(tmp_path, monkeypatch):
    # runs on case-sensitive CI: two unrelated directories that the filesystem reports as the same file
    root, other = tmp_path / "repo", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    monkeypatch.setattr(
        pathguard.os.path, "samefile", lambda a, b: {Path(a), Path(b)} == {other.resolve(), root.resolve()}
    )
    assert inside(other / "out.json", root)


def test_case_variant_nested_existing_directory_is_inside(tmp_path):
    root = tmp_path / "repo"
    (root / "sub" / "deeper").mkdir(parents=True)
    flipped = Path(str(root).swapcase())
    if flipped == root or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    for rel in ("sub", "sub/x/out.json", "sub/out.json", "sub/deeper/new/out.json"):
        assert inside(flipped / rel, root), rel


def test_the_filesystem_is_asked_about_every_ancestor_not_just_the_first(tmp_path, monkeypatch):
    # runs on case-sensitive CI: only the grandparent is reported as the root; the nearest existing ancestor is not
    root, other = tmp_path / "repo", tmp_path / "other"
    (other / "sub").mkdir(parents=True)
    root.mkdir()
    monkeypatch.setattr(pathguard.os.path, "samefile", lambda a, b: Path(a) == other.resolve())
    assert inside(other / "sub" / "out.json", root)
