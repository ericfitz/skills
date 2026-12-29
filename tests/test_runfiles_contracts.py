"""Contracts accept an optional run_id; the run report recognizes id-bearing file names (#156)."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import runfiles
from run_report_fixtures import FULL
from runreport import inputs
from runreport.inputs import InputSpec, load_bundle
from schema_check import validate

DIRS = [REPO / p / "references" / "contracts" for p in ("discover", "test-integration", "report")]

# schema stem -> example stem (discovery has no example of its own: its examples are the category documents)
RUN_ID_SCHEMAS = [
    "stack",
    "docs",
    "topology",
    "personas",
    "journeys",
    "access-matrix",
    "discovery",
    "synthesis",
    "resilience",
    "conventions",
    "critique",
    "state",
    "scenario",
    "chaos-plan",
    "summaries",
    "call-graph",
]
NO_EXAMPLE = {"discovery"}


def _schema_path(stem):
    (path,) = [d / f"{stem}.schema.json" for d in DIRS if (d / f"{stem}.schema.json").exists()]
    return path


def _example_path(stem):
    (path,) = [
        d / "examples" / f"{stem}.example.json" for d in DIRS if (d / "examples" / f"{stem}.example.json").exists()
    ]
    return path


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


EXAMPLED = [s for s in RUN_ID_SCHEMAS if s not in NO_EXAMPLE]


def test_sixteen_schemas_declare_an_optional_run_id():
    assert len(RUN_ID_SCHEMAS) == 16
    for stem in RUN_ID_SCHEMAS:
        schema = _load(_schema_path(stem))
        assert schema["properties"]["run_id"] == {"type": "string"}, stem
        assert "run_id" not in schema.get("required", []), stem


def test_no_other_schema_gains_it():
    with_run_id = {_schema_path(s) for s in RUN_ID_SCHEMAS}
    others = [p for d in DIRS for p in d.glob("*.schema.json") if p not in with_run_id]
    assert others
    for path in others:
        assert "run_id" not in _load(path).get("properties", {}), path.name


@pytest.mark.parametrize("stem", EXAMPLED)
def test_every_example_carries_the_one_example_id(stem):
    assert _load(_example_path(stem))["run_id"] == runfiles.EXAMPLE_RUN_ID


@pytest.mark.parametrize("stem", EXAMPLED)
def test_a_document_without_run_id_still_validates(stem):
    schema = _load(_schema_path(stem))
    base = _schema_path(stem).parent
    document = copy.deepcopy(_load(_example_path(stem)))
    assert validate(document, schema, base_dir=base) == []
    document.pop("run_id", None)
    assert validate(document, schema, base_dir=base) == []


@pytest.mark.parametrize("name", sorted(inputs.FILE_NAMES))
def test_kind_is_recognized_with_a_run_id_in_the_name(tmp_path, monkeypatch, name):
    # the content-key fallback would recover the kind from the document; switch it off so only the name decides
    monkeypatch.setattr(inputs, "_by_keys", lambda data: None)
    source = FULL / name
    if not source.exists():
        pytest.skip(f"no fixture for {name}")
    stem, _, ext = name.rpartition(".")
    bare = tmp_path / "bare" / name
    named = tmp_path / "named" / f"{stem}.{runfiles.EXAMPLE_RUN_ID}.{ext}"
    for target in (bare, named):
        target.parent.mkdir()
        target.write_bytes(source.read_bytes())
    kinds = [list(load_bundle([InputSpec(p)]).inputs) for p in (bare, named)]
    assert kinds[0] == kinds[1] == [inputs.FILE_NAMES[name]]


def test_a_malformed_id_in_a_name_is_not_stripped(tmp_path):
    odd = tmp_path / "synthesis.2026.json"
    odd.write_bytes((FULL / "stack.json").read_bytes())
    # the name is not a synthesis name, so the document's own keys decide: it is the stack it contains
    assert list(load_bundle([InputSpec(odd)]).inputs) == ["stack"]
