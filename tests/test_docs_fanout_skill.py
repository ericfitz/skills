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
        "docs_fanout.py plan",
        "docs_fanout.py merge",
        "--root",
        "${CLAUDE_PLUGIN_ROOT}/references/docs-batch-reader.md",
        "general-purpose",
        "**No-subagent fallback:**",
        "no Task tool",
        "25-document",
        "mkdir -p",
        "<run_dir>/docs.json",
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
