"""A docs/journeys.md written by the integration-test-plan gate rules is accepted by discover's readers."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import contractrefs
from exposurelib.journeys import JourneyInputError, load_journeys

EXAMPLE = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts" / "examples"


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
        "use_cases": ["Place an order"],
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


def _write(root, block):
    (root / "docs").mkdir(parents=True)
    text = "# Journeys\n\n## Trimmed journeys\n\n- J3: duplicate\n\n```json\n" + json.dumps(block) + "\n```\n"
    (root / "docs" / "journeys.md").write_text(text, encoding="utf-8")


def test_gate_written_doc_is_accepted(tmp_path):
    block = gate_block()
    assert contractrefs.journey_errors(block) == []
    _write(tmp_path, block)
    kind, journeys = load_journeys(tmp_path, None)
    assert kind == "confirmed"
    assert [j["id"] for j in journeys] == ["J1", "J2"]


def test_left_trimmed_id_still_in_a_cluster_is_rejected(tmp_path):
    block = copy.deepcopy(gate_block())
    block["clusters"][0]["journey_ids"].append("J3")
    assert any("J3" in e for e in contractrefs.journey_errors(block))
    _write(tmp_path, block)
    with pytest.raises(JourneyInputError):
        load_journeys(tmp_path, None)


def test_restored_journey_keeping_trim_reason_is_rejected(tmp_path):
    block = copy.deepcopy(gate_block())
    block["candidates"][1]["trim_reason"] = "was trimmed"
    _write(tmp_path, block)
    with pytest.raises(JourneyInputError):
        load_journeys(tmp_path, None)
