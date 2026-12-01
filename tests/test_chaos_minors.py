"""Regression tests for the triaged minors of issue #132 (chaos-plan deferred findings)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chaos_fixtures import exposure_with, resilience_doc
from chaoslib.check import check_plan
from chaoslib.cli import run_guarded
from chaoslib.methods import load_methods
from chaoslib.schema import validate
from test_chaos_check import _covered, _gap, base, make
from test_chaos_report import doc_of, generated, plan_example

SKILL = Path(__file__).resolve().parents[1] / "test-integration" / "skills" / "chaos-plan" / "SKILL.md"
SCHEMA = (
    Path(__file__).resolve().parents[1] / "test-integration" / "references" / "contracts" / "chaos-plan.schema.json"
)

PROPOSE = "proposes a method (including how it will be restored) and gets the user's explicit confirmation"


def test_schema_validator_names_a_sixty_character_value_in_full_and_caps_a_huge_one():
    schema = {"type": "object", "properties": {"a": {"enum": ["x"]}}, "additionalProperties": False}
    sixty = "service:postgres-primary-with-a-long-name/authentication_failed"
    assert len(sixty) > 60
    assert validate({"a": sixty}, schema) == [f"$.a: {sixty!r} not in enum ['x']"]
    assert validate({sixty: 1}, schema) == [f"$: unexpected property {sixty!r}"]
    errors = validate({"a": "y" * 2_000_000}, schema)
    assert len(errors) == 1 and 300 < len(errors[0]) < 400 and "..." in errors[0]


def test_rationale_claiming_proven_against_possible_links_is_rejected():
    plan = base()
    scenario = _covered(plan)
    assert "proven by a reachable link" in scenario["priority"]["rationale"]
    scenario["exposed_journeys"][0]["link_status"] = "not_reached"  # the reachable link the claim rests on is gone
    errors = check_plan(plan, load_methods())
    assert any(".priority.rationale" in line and "must be the generated text" in line for line in errors), errors


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda s: s["pass_criterion"].__setitem__("description", "Anything passes."), ".pass_criterion.description"),
        (lambda s: s["verify_steps"].__setitem__(0, "Skip the baseline check."), ".verify_steps"),
        (lambda s: s["verify_steps"].pop(), ".verify_steps"),
    ],
)
def test_free_text_the_generator_fixes_cannot_be_hand_edited(edit, expected):
    plan = base()
    edit(_gap(plan))
    errors = check_plan(plan, load_methods())
    assert any(expected in line and "standard" in line for line in errors), errors


@pytest.mark.parametrize("state", ["failed", "not-run"])
def test_unavailable_category_requires_its_limitation_assumption(state):
    resilience = resilience_doc()
    resilience["coverage"]["categories"]["config"]["status"] = state
    plan = make(resilience)
    assert check_plan(plan, load_methods()) == []
    plan["assumptions"] = [a for a in plan["assumptions"] if "'config'" not in a["claim"]]
    errors = check_plan(plan, load_methods())
    assert any("assumptions" in line and f"category config has coverage {state}" in line for line in errors), errors


def test_run_guarded_turns_a_unicode_encode_error_into_one_json_error():
    def main(argv):
        "\ud800".encode("utf-8")
        return 0

    import contextlib
    import io

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert run_guarded(main, []) == 2
    lines = err.getvalue().splitlines()
    assert len(lines) == 1
    message = json.loads(lines[0])["error"]
    assert "internal error" not in message and "UTF-8" in message


RESTORE_TEXT = {name: entry["restore"] for name, entry in load_methods()["classes"].items()}


@pytest.mark.parametrize("name", ["unset_config", "corrupt_config"])
def test_config_restores_never_ask_to_record_a_secret_value(name):
    restore = RESTORE_TEXT[name]
    assert "never print or record a secret value" in restore
    assert "secret value) and restart" not in restore  # the old wording recorded the value and only hid the print
    assert "where it is read from" in restore  # what is recorded: the source, not a value that may be a secret


@pytest.mark.parametrize("name", ["stop_service", "break_name_resolution", "inject_error_response"])
def test_restores_that_depend_on_prior_state_have_a_record_rule(name):
    restore = RESTORE_TEXT[name]
    assert "recorded immediately before injecting" in restore
    assert restore.endswith("if it was not recorded, stop and ask the user")


def test_report_carries_the_propose_and_confirm_wording_for_a_scenario_with_no_method():
    plan = plan_example()
    plan["scenarios"][0]["no_injection_method"] = True
    plan["scenarios"][0]["injection_methods"] = []
    document = doc_of(plan)
    assert PROPOSE in document.banner
    assert "asks the user how to produce" not in document.root.text
    scenarios = document.section("scenarios").text
    assert f"none: the executing agent {PROPOSE}" in scenarios


def test_banner_says_when_the_exposure_contract_lists_no_journeys():
    document = doc_of(generated(exposure=exposure_with([], [])))
    assert "The exposure contract lists no journeys" in document.banner
    assert "The exposure contract lists no journeys" not in doc_of(generated()).banner
    assert "The exposure contract lists no journeys" not in doc_of(generated(exposure=None)).banner


def test_schema_description_carries_the_propose_and_confirm_wording():
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    description = schema["properties"]["scenarios"]["items"]["properties"]["no_injection_method"]["description"]
    assert PROPOSE in description
    assert "asks the user how to produce" not in description
