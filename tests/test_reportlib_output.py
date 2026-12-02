"""The shared report output module: destination rules and the atomic write."""

import re
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def test_public_names_replace_the_private_one():
    from reportlib.output import resolve_destination, write_report  # noqa: F401

    for name in ("profile_report.py", "resilience_report.py", "exposure_report.py"):
        assert not re.search(r"(?<![a-z])_destination\b", (SCRIPTS / name).read_text(encoding="utf-8")), name


def test_resolve_destination_rules(tmp_path):
    from reportlib.output import resolve_destination

    source = tmp_path / "in.json"
    source.write_text("{}", encoding="utf-8")
    assert resolve_destination(tmp_path / "r.html", [source]) == (tmp_path / "r.html").resolve()
    for bad, needle in (
        (tmp_path / "r.txt", "suffix"),
        (tmp_path / "absent" / "r.html", "parent directory"),
        (tmp_path, "suffix"),
    ):
        with pytest.raises(ValueError, match=needle):
            resolve_destination(bad, [source])
    alias = tmp_path / "alias.html"
    alias.symlink_to(source)
    with pytest.raises(ValueError, match="collides with input"):
        resolve_destination(alias, [source])
