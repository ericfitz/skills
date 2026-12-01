"""Fixtures for the chaos-plan tests: the published discover examples plus small builders."""

import copy
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"

PROFILE = {
    "name": "staging-chaos",
    "cloud": "aws",
    "addressing": [
        {"name": "account_alias", "value": "acme-test"},
        {"name": "region", "value": "us-east-1"},
    ],
    "do_not_touch": [{"resource": "shared billing database", "reason": "shared with production reporting"}],
}


def _example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def resilience_doc() -> dict:
    return _example("resilience.example.json")


def synthesis_doc() -> dict:
    return _example("synthesis.example.json")


def exposure_doc() -> dict:
    return _example("exposure.example.json")


def _handling(item) -> dict:
    if isinstance(item, dict):
        return copy.deepcopy(item)
    kind, evidence = item
    return {"kind": kind, "evidence": evidence, "source": "scan"}


def _signal(item) -> dict:
    if isinstance(item, dict):
        return copy.deepcopy(item)
    kind, description = item
    return {"kind": kind, "description": description, "conventions": []}


def finding(
    dependency_id: str,
    mode: str,
    status: str,
    *,
    category: str = "service",
    proposed: bool = False,
    handling=(),
    signals=(),
) -> dict:
    """A resilience finding in the published shape. Handling items are (kind, evidence) pairs or dicts."""
    result = {
        "id": f"{dependency_id}/{mode}",
        "dependency_id": dependency_id,
        "dependency_name": dependency_id.split(":", 1)[-1],
        "category": category,
        "failure_mode": mode,
        "proposed": proposed,
        "requirement": {"source": "baseline", "description": f"{mode} is handled", "conditions": []},
        "handling": [_handling(item) for item in handling],
        "status": status,
        "confidence": "high",
        "remediation": [
            {
                "where": {"path": "src/app.py", "line": None, "new_file": False},
                "action": f"Handle {mode}",
                "expected_signal": _signal(item),
            }
            for item in signals
        ],
    }
    if proposed:
        result["proposed_reason"] = f"{mode} applies to {dependency_id}"
    return result


def add_dependency(
    synthesis: dict,
    category: str,
    dep_id: str,
    name: str,
    evidence,
    related_ids=(),
    details: dict | None = None,
) -> dict:
    """Append a dependency to a synthesis document's inventory and return it."""
    categories = synthesis["inventory"]["categories"]
    bucket = categories.setdefault(category, {"status": "discovered", "dependencies": [], "assumptions": []})
    dep = {
        "id": dep_id,
        "name": name,
        "lifecycle": "run",
        "evidence": list(evidence),
        "related_ids": list(related_ids),
        "resilience": {
            "timeout": None,
            "retry": None,
            "fallback": None,
            "health_check": None,
            "on_path": ["request"],
        },
        "details": details if details is not None else {},
    }
    bucket["dependencies"].append(dep)
    return dep


def exposure_with(journeys, links) -> dict:
    """An exposure document with the given journeys (id, name, criticality) and links (journey, dep, status)."""
    doc = exposure_doc()
    doc["journeys"] = [
        j
        if isinstance(j, dict)
        else {
            "id": j[0],
            "name": j[1],
            "business_criticality": j[2],
            "entry_point": "GET /x",
            "resolved_node": None,
            "unresolved_reason": "none",
        }
        for j in journeys
    ]
    doc["links"] = [
        link
        if isinstance(link, dict)
        else {
            "journey_id": link[0],
            "dependency_id": link[1],
            "status": link[2],
            "review": "none",
            "review_note": None,
            "unresolved": None,
            "evidence": [],
            "covered_by": [],
        }
        for link in links
    ]
    return doc


def irreversible_table() -> dict:
    """An injection-method table whose only authentication_failed method cannot be undone."""
    return {
        "classes": {
            "stop_service": {
                "description": "Stop the service",
                "reversible": True,
                "restore": "Start it again",
            },
            "revoke_and_reissue_credential": {
                "description": "Revoke the credential at its issuer",
                "reversible": False,
                "restore": "Issue and distribute a new credential",
            },
        },
        "modes": {
            "unavailable": ["stop_service"],
            "authentication_failed": ["revoke_and_reissue_credential"],
        },
    }


PLAN_EXAMPLE = REPO / "test-integration" / "references" / "contracts" / "examples" / "chaos-plan.example.json"
PLAN_SCHEMA = REPO / "test-integration" / "references" / "contracts" / "chaos-plan.schema.json"


def _built(node: dict) -> object:
    """A minimal non-null value for a schema node (strings 'x', first enum value, one element per array)."""
    if "enum" in node:
        return next(v for v in node["enum"] if v is not None)
    kinds = node["type"] if isinstance(node["type"], list) else [node["type"]]
    kind = next(k for k in kinds if k != "null")
    if kind == "string":
        return "x"
    if kind == "integer":
        return 0
    if kind == "boolean":
        return False
    if kind == "array":
        return [_built(node["items"])]
    return {name: _built(sub) for name, sub in node["properties"].items()}


def _saturate(value: object, node: dict) -> object:
    if value is None:
        return _built(node)
    if isinstance(value, dict):
        return {k: _saturate(v, node["properties"][k]) for k, v in value.items()}
    if isinstance(value, list):
        if not value:
            return [_built(node["items"])]
        return [_saturate(v, node["items"]) for v in value]
    return value


def plan_example() -> dict:
    return json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))


def saturated_plan() -> dict:
    """The example plan with every nullable value and every empty array filled, so that every string-typed schema
    path occurs at least once. It follows the schema but need not pass check_plan; it is rendered directly."""
    schema = json.loads(PLAN_SCHEMA.read_text(encoding="utf-8"))
    return _saturate(plan_example(), schema)
