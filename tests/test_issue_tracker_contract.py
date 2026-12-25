"""The ``environment`` plugin's issue tracker setting: its examples validate and anything else is rejected."""

import json
from pathlib import Path

import pytest
from schema_check import validate

CONTRACTS = Path(__file__).resolve().parents[1] / "environment" / "references" / "contracts"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("system", ["github", "agentbus", "jira"])
def test_each_example_validates(system):
    example = _load(CONTRACTS / "examples" / f"issue-tracker.{system}.example.json")
    assert example["system"] == system
    assert validate(example, _load(CONTRACTS / "issue-tracker.schema.json")) == []


def test_an_unknown_system_an_extra_key_or_an_empty_location_is_rejected():
    schema = _load(CONTRACTS / "issue-tracker.schema.json")
    assert validate({"version": 1, "system": "linear", "location": "X"}, schema)
    assert validate({"version": 1, "system": "jira", "location": "X", "project": "Y"}, schema)
    assert validate({"version": 1, "system": "jira", "location": ""}, schema)
