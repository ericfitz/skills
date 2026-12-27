"""A docs/journeys.md written by the integration-test-plan gate rules passes discover's journey checks."""

import copy
import json
import sys
from pathlib import Path


sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import contractrefs
from schema_check import validate

EXAMPLE = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts" / "examples"
PERSONAS_SCHEMA = EXAMPLE.parent / "personas.schema.json"


def _journey(jid, persona, depends=()):
    return {
        "id": jid,
        "name": f"Journey {jid}",
        "actor": "Customer",
        "persona_id": persona,
        "narrative": "A customer does a thing and sees the result.",
        "entry_point": f"POST /{jid}",
        "evidence": ["README.md:1"],
        "business_criticality": "high",
        "rank": 1,
        "rationale": "Documented.",
        "depends_on": list(depends),
        "status": "kept",
    }


def gate_block():
    """J1 kept, J2 restored at the gate (kept, no trim_reason), J3 left trimmed and so absent."""
    persona = {
        "id": "P1",
        "name": "Customer",
        "kind": "human",
        "description": "Buys things.",
        "use_cases": [{"summary": "Place an order", "evidence": []}],
        "evidence": [],
        "user_supplied": True,
    }
    personas = json.loads((EXAMPLE / "personas.example.json").read_text(encoding="utf-8"))
    personas["personas"] = [persona]
    personas["assumptions"] = []
    return {
        "contract_version": "1.0.0",
        "candidates": [_journey("J1", "P1"), _journey("J2", "P1", ["J1"])],
        "clusters": [
            {
                "id": "C1",
                "name": "Orders",
                "description": "Order flows.",
                "journey_ids": ["J1", "J2"],
                "rationale": "Same resource.",
                "evidence": ["README.md:1"],
            }
        ],
        "personas": personas,
        "sources_read": ["README.md"],
        "surface_coverage": "all",
    }


def test_gate_written_doc_is_accepted():
    block = gate_block()
    assert validate(block["personas"], json.loads(PERSONAS_SCHEMA.read_text(encoding="utf-8"))) == []
    assert contractrefs.journey_errors(block) == []
    assert contractrefs.kept_journey_ids(block) == ["J1", "J2"]


def test_left_trimmed_id_still_in_a_cluster_is_rejected():
    block = copy.deepcopy(gate_block())
    block["clusters"][0]["journey_ids"].append("J3")
    assert any("J3" in e for e in contractrefs.journey_errors(block))


def test_restored_journey_keeping_trim_reason_is_rejected():
    block = copy.deepcopy(gate_block())
    block["candidates"][1]["trim_reason"] = "was trimmed"
    assert any("trim_reason" in e for e in contractrefs.journey_errors(block))


def assumption_block():
    """gate_block() with P1 backed by an assumption instead of user_supplied: no evidence, no flag."""
    block = gate_block()
    del block["personas"]["personas"][0]["user_supplied"]
    block["personas"]["assumptions"] = [
        {
            "claim": "A customer places orders.",
            "why_unconfirmed": "No document or code names who places an order.",
            "persona_ids": ["P1"],
        }
    ]
    return block


def test_persona_named_only_by_an_assumption_is_accepted():
    block = assumption_block()
    schema = json.loads(PERSONAS_SCHEMA.read_text(encoding="utf-8"))
    assert validate(block["personas"], schema) == []
    assert contractrefs.journey_errors(block) == []
    assert contractrefs.kept_journey_ids(block) == ["J1", "J2"]


def test_persona_with_no_evidence_no_flag_and_no_assumption_is_rejected():
    block = assumption_block()
    block["personas"]["assumptions"] = []
    errors = contractrefs.journey_errors(block)
    assert [e for e in errors if e.startswith("$.personas.personas[0].evidence: ")] == [
        "$.personas.personas[0].evidence: persona 'P1' has no evidence, is not user_supplied and is in no assumption"
    ]


def test_assumption_naming_a_removed_persona_is_rejected():
    block = assumption_block()
    block["personas"]["assumptions"][0]["persona_ids"] = ["P1", "P9"]
    errors = contractrefs.journey_errors(block)
    assert errors == ["$.personas.assumptions[0].persona_ids[1]: unknown persona id 'P9'"]
