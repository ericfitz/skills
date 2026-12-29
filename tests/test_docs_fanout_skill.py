"""The discover:docs fan-out prose names the real CLI, the reader reference and the fallback."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema_check import validate

ROOT = Path(__file__).resolve().parent.parent
DISCOVER = ROOT / "discover"
SKILL = (DISCOVER / "skills" / "docs" / "SKILL.md").read_text(encoding="utf-8")
READER = (DISCOVER / "references" / "docs-batch-reader.md").read_text(encoding="utf-8")
SOURCES = (DISCOVER / "references" / "doc-sources.md").read_text(encoding="utf-8")
CONTRACTS = DISCOVER / "references" / "contracts"


def test_skill_names_the_fanout_cli_and_dispatch():
    for needle in (
        "--budget",
        "150",
        "docs_fanout.py plan --run <run_id>",
        "docs_fanout.py merge --run <run_id>",
        "${CLAUDE_PLUGIN_ROOT}/references/docs-batch-reader.md",
        "general-purpose",
        "**No-subagent fallback:**",
        "no Task tool",
        "25-document",
        "runfiles.py scratch [path] --run <run_id> --skill discover:docs",
        "runfiles.py draft [path] --run <run_id> docs.json",
        "validate.py docs --run <run_id>",  # the fallback's draft is checked before it is sealed
        "Never build a retrieval mechanism",
        "Never read source code",
    ):
        assert needle in SKILL, needle
    assert "test-integration" not in SKILL


def test_fallback_follows_the_dispatch_step():
    assert SKILL.index("general-purpose") < SKILL.index("**No-subagent fallback:**")
    assert SKILL.index("docs_fanout.py merge") < SKILL.index("**No-subagent fallback:**")


def test_batch_reader_reference():
    lowered = READER.lower()
    for needle in ("plan_id", "batch_id", "extract", "never return document text", "source code"):
        assert needle in lowered, needle


def test_doc_sources_budget():
    assert "150" in SOURCES
    assert "Deep-read at most 25 documents" not in SOURCES


def test_docs_example_validates_and_cites_the_new_budget():
    schema = json.loads((CONTRACTS / "docs.schema.json").read_text(encoding="utf-8"))
    example = json.loads((CONTRACTS / "examples" / "docs.example.json").read_text(encoding="utf-8"))
    assert validate(example, schema) == []
    assert "150-document" in example["deferred"][0]["why_deferred"]


# ---- the reader reference must be enough to write a mergeable extract

sys.path.insert(0, str(DISCOVER / "scripts"))

import docs_fanout

SCHEMA = json.loads((CONTRACTS / "docs.schema.json").read_text(encoding="utf-8"))


def _section(text: str, heading: str) -> str:
    start = text.index(f"## {heading}\n") + len(heading) + 4
    end = text.find("\n## ", start)
    return text[start : end if end != -1 else len(text)]


def _ticks(text: str) -> list[str]:
    return text.replace("`", "\x00").split("\x00")[1::2]


def _inlined_enums() -> dict[str, list[str]]:
    enums = {}
    for line in _section(READER, "Allowed values").splitlines():
        if line.startswith("- `") and ":" in line:
            key, _, rest = line[3:].partition("`:")
            enums[key] = _ticks(rest)
    return enums


def _item_fields() -> dict[str, tuple[set[str], set[str]]]:
    fields = {}
    for line in _section(READER, "Item fields").splitlines():
        if not line.startswith("- `"):
            continue
        key = line[3:].split("`", 1)[0]
        required, _, optional = line.partition("required:")[2].partition("optional:")
        fields[key] = (set(_ticks(required)), set(_ticks(optional)))
    return fields


def test_reference_inlines_the_enums_the_schema_defines():
    props = SCHEMA["properties"]
    corpus = props["corpus"]["items"]["properties"]
    req = props["requirements"]["items"]["properties"]
    expected = {
        "authority": corpus["authority"]["enum"],
        "doc_type": corpus["doc_type"]["enum"],
        "modality": req["modality"]["enum"],
        "confidence": req["confidence"]["enum"],
        "read": list(docs_fanout.READ_VALUES),
        "status": docs_fanout.extract_schema(SCHEMA)["properties"]["status"]["enum"],
    }
    inlined = _inlined_enums()
    for key, values in expected.items():
        assert inlined.get(key) == values, key


def test_reference_item_fields_match_the_schema():
    props = SCHEMA["properties"]
    fields = _item_fields()
    for key in ("requirements", "journey_evidence", "glossary"):
        item = props[key]["items"]
        required = set(item["required"]) - {"id"}
        optional = set(item["properties"]) - set(item["required"]) - {"id"}
        assert fields[key] == (required, optional), key
    ref = props["requirements"]["items"]["properties"]["source_refs"]["items"]
    assert fields["source_refs"][0] == set(ref["required"])


def _top_level_fields() -> list[str]:
    section = _section(READER, "The extract")
    return [line[3:].split("`", 1)[0] for line in section.splitlines() if line.startswith("- `")]


def test_reference_lists_all_nine_required_fields_as_required_even_when_empty():
    required = docs_fanout.extract_schema(SCHEMA)["required"]
    assert sorted(_top_level_fields()) == sorted(required)
    assert "even when empty" in _section(READER, "The extract")


def _batch():
    return {"documents": [{"corpus_id": "D1"}, {"corpus_id": "D2"}]}


def _minimal_extract() -> dict:
    ex = {}
    for field in _top_level_fields():
        ex[field] = []
    ex.update(plan_id="p", batch_id="B01", status="ok")
    ex["documents"] = [
        {"corpus_id": "D1", "read": "full", "authority": _inlined_enums()["authority"][0]},
        {"corpus_id": "D2", "read": "failed", "failure_reason": "unreachable"},
    ]
    return ex


def test_minimal_extract_built_from_the_reference_passes_check_extract():
    reason, entries = docs_fanout.check_extract(_minimal_extract(), _batch(), SCHEMA)
    assert reason is None
    assert set(entries) == {"D1", "D2"}


def test_populated_extract_built_from_the_reference_passes_check_extract():
    enums, fields = _inlined_enums(), _item_fields()
    ref = {key: f"v-{key}" for key in fields["source_refs"][0]}
    ref["corpus_id"] = "D1"
    ex = _minimal_extract()
    values = {
        "statement": "s",
        "modality": enums["modality"][0],
        "confidence": enums["confidence"][0],
        "narrative": "n",
        "term": "t",
        "definition": "d",
        "source_refs": [ref],
    }
    for key in ("requirements", "journey_evidence", "glossary"):
        ex[key] = [{name: values[name] for name in fields[key][0]}]
    ex["documents"][0]["doc_type"] = enums["doc_type"][0]
    ex["domain_invariants"] = ["always"]
    ex["open_questions"] = ["why"]
    reason, _ = docs_fanout.check_extract(ex, _batch(), SCHEMA)
    assert reason is None


def test_skill_handles_bad_reader_replies_and_exit_two():
    assert "not the one-line form" in SKILL
    assert "exit 2" in SKILL.lower()
    flat = " ".join(SKILL.split())
    for gone in ("--root", "--out", "--work-dir", "--ranked", "<scan_root>"):
        assert gone not in flat, gone
