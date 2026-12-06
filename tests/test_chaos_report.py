"""The chaos-plan HTML report: content, banner, inertness of hostile text, and the CLI."""

import copy
import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from stderr_json import last_error
from chaos_fixtures import (
    PLAN_SCHEMA,
    exposure_doc,
    exposure_with,
    finding,
    irreversible_table,
    plan_example,
    resilience_doc,
    saturated_plan,
    synthesis_doc,
)
from chaoslib.generate import JOURNEY_BASELINE_SKIPPED_NOTE, build_plan
from chaoslib.inputs import read_exposure, read_resilience, read_synthesis
from chaoslib.cli import ChaosError
from chaoslib.markup import e, page, plural
from chaoslib.methods import load_methods
from chaoslib.render import render_plan
from chaoslib.schema import load_schema

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "test-integration" / "scripts" / "chaos_report.py"
RENDER_SOURCE = REPO / "test-integration" / "scripts" / "chaoslib" / "render.py"
SVC = "service:postgres-primary"
NO_EXPOSURE_REASON = "No exposure contract was supplied; scenarios are ordered by status alone."
VOID = {"meta", "link", "br", "hr", "input", "img", "wbr"}


class Element:
    def __init__(self, tag="", attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    @property
    def text(self):
        return "".join(item.text if isinstance(item, Element) else item for item in self.children)

    def all(self, tag=None):
        result = []
        for child in self.children:
            if isinstance(child, Element):
                if tag is None or child.tag == tag:
                    result.append(child)
                result.extend(child.all(tag))
        return result

    def with_class(self, name):
        return [el for el in self.all() if name in el.attrs.get("class", "").split()]


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.stack = [self.root]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs)
        self.stack[-1].children.append(element)
        if tag not in VOID:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Element(tag, attrs))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)

    def section(self, key):
        return next(s for s in self.root.all("section") if s.attrs.get("id") == key)

    @property
    def banner(self):
        return self.root.with_class("notice")[0].text


@pytest.fixture
def plan():
    """The example plan with its service scenarios first (the renderer does not depend on the priority order)."""
    doc = plan_example()
    doc["scenarios"].sort(key=lambda sc: sc["category"] != "service")  # stable partition
    for rank, sc in enumerate(doc["scenarios"], start=1):
        sc["priority"]["rank"] = rank
    return doc


def doc_of(plan_doc, title=None):
    return Document(render_plan(plan_doc, title))


def generated(findings=None, *, exposure="example", table=None, accept=()):
    resilience = resilience_doc()
    if findings is not None:
        resilience["findings"] = findings
    exp = exposure_doc() if exposure == "example" else exposure
    return build_plan(
        read_resilience(resilience),
        read_synthesis(synthesis_doc()),
        None if exp is None else read_exposure(exp),
        None,
        table if table is not None else load_methods(),
        list(accept),
    )


def tiles(document):
    result = {}
    for tile in document.root.with_class("tile"):
        result[tile.with_class("label")[0].text] = tile.with_class("value")[0].text
    return result


def test_summary_counts(plan):
    document = doc_of(plan)
    assert tiles(document) == {"Gap": "3", "Partial": "3", "Not assessable": "0", "Covered": "2"}
    assert "8 scenarios" in document.section("summary").text


def test_scenarios_are_in_priority_order(plan):
    ids = [el.text for el in doc_of(plan).section("scenarios").with_class("sid")]
    assert ids == [s["id"] for s in plan["scenarios"]]
    assert len(ids) == 8


def test_evidence_is_inside_details(plan):
    section = doc_of(plan).section("scenarios")
    assert any("docker-compose.yml:12" in d.text for d in section.all("details"))


def test_banner_without_exposure():
    banner = doc_of(generated(exposure=None)).banner
    assert NO_EXPOSURE_REASON in banner
    assert "This plan was generated from static analysis. Nothing was executed." in banner


def test_banner_for_available_ordering_has_no_unavailable_item(plan):
    assert "ordering is unavailable" not in doc_of(plan).banner


def test_banner_names_not_run_categories(plan):
    banner = doc_of(plan).banner
    assert "config: not-run" in banner
    assert "not a statement that nothing needs testing" in banner


def test_banner_names_failed_categories(plan):
    plan["coverage"]["categories"]["network"]["status"] = "failed"
    assert "network: failed" in doc_of(plan).banner


def test_banner_counts_limited_and_no_method_scenarios(plan):
    plan["scenarios"][0]["limited"] = True
    plan["scenarios"][0]["status"] = "not_assessable"
    plan["scenarios"][1]["no_injection_method"] = True
    plan["scenarios"][1]["injection_methods"] = []
    plan["scenarios"][2]["no_injection_method"] = True
    plan["scenarios"][2]["injection_methods"] = []
    banner = doc_of(plan).banner
    assert "1 limited scenario (not assessable)" in banner
    assert "2 scenarios with no injection method" in banner


def test_banner_for_candidate_journeys(plan):
    plan["inputs"]["journey_source"] = "candidate"
    assert "unconfirmed candidates" in doc_of(plan).banner
    plan["inputs"]["journey_source"] = "confirmed"
    assert "unconfirmed candidates" not in doc_of(plan).banner


def test_banner_for_not_analyzed_dependencies(plan):
    banner = doc_of(plan).banner
    assert "4 scenarios for dependencies outside the exposure analysis" in banner
    assert "possibly exposed to every journey" in banner
    for sc in plan["scenarios"][1:]:
        sc["exposure_basis"] = "links"
    plan["scenarios"][0]["exposure_basis"] = "not_analyzed"
    assert "1 scenario for dependencies outside the exposure analysis" in doc_of(plan).banner
    plan["scenarios"][0]["exposure_basis"] = "links"
    assert "outside the exposure analysis" not in doc_of(plan).banner


def test_banner_says_unproven_exposure_is_never_safe(plan):
    banner = doc_of(plan).banner
    assert "never as safe" in banner
    assert "4 journey links not proven reachable" in banner


def test_banner_counts_unresolved_targets_skipped_and_assumptions(plan):
    banner = doc_of(plan).banner
    assert "1 distinct unresolved target (in 4 scenarios)" in banner
    assert "1 proposed finding skipped" in banner
    assert "6 assumptions recorded" in banner


def test_irreversible_method_is_marked():
    doc = generated([finding(SVC, "authentication_failed", "gap")], table=irreversible_table())
    document = doc_of(doc)
    assert "NOT reversible" in document.section("scenarios").text
    assert "whose injection methods are all irreversible" in document.banner


def test_unresolved_target_shows_its_reason(plan):
    text = doc_of(plan).section("scenarios").text
    assert "Unresolved: not in the synthesis inventory; its category may not have been discovered" in text


def test_protocol_section_lists_six_steps_in_order(plan):
    section = doc_of(plan).section("protocol")
    items = section.all("li")
    assert [li.all("strong")[0].text for li in items] == [step["title"] for step in plan["run_protocol"]]
    assert len(items) == 6
    assert "test environment" in section.text
    assert "explicit confirmation" in section.text
    assert len(section.with_class("must")) == 2


def test_skipped_proposed_are_listed(plan):
    document = doc_of(plan)
    assert "replica_lag" in document.section("proposed").text
    for key in ("summary", "scenarios", "protocol", "assumptions"):
        assert "replica_lag" not in document.section(key).text
    assert (
        "no scenario" in document.section("proposed").text.lower()
        or "none produced" in document.section("proposed").text
    )


def test_assumptions_are_listed(plan):
    text = doc_of(plan).section("assumptions").text
    assert plan["assumptions"][1]["claim"] in text
    assert plan["assumptions"][1]["why_unconfirmed"] in text
    assert "network:postgres-5432/high_latency" in text


def test_filled_result_is_rendered(plan):
    plan["scenarios"][0]["result"] = {
        "outcome": "not_observed",
        "observed_signals": [{"signal": 0, "observed": False, "note": "no log line seen"}],
    }
    text = doc_of(plan).section("scenarios").text
    assert "Outcome: not observed" in text
    assert "no log line seen" in text


def test_unfilled_result_renders_no_result_block(plan):
    assert "Outcome:" not in doc_of(plan).section("scenarios").text


def test_profile_absent_says_the_agent_asks():
    doc = generated()
    doc["environment_profile"] = {"supplied": False, "name": None, "cloud": None, "addressing": [], "do_not_touch": []}
    assert "the executing agent asks for it" in doc_of(doc).section("summary").text


def test_profile_present_shows_do_not_touch(plan):
    text = doc_of(plan).section("summary").text
    assert "shared billing database" in text
    assert "shared with production reporting" in text


def test_no_findings_plan_renders_and_says_so():
    doc = generated([])
    document = doc_of(doc)
    assert "0 scenarios" in document.section("summary").text
    assert "0 scenarios" in document.section("scenarios").text
    assert "config: not-run" in document.banner


def test_no_journey_ordering_is_labelled_in_the_scenario_summary():
    document = doc_of(generated(exposure=None))
    assert "no journey ordering" in document.section("scenarios").all("summary")[0].text


@pytest.mark.parametrize(
    "count, phrase",
    [
        (0, "0 scenarios"),
        (1, "1 scenario"),
        (2, "2 scenarios"),
        (11, "11 scenarios"),
        (21, "21 scenarios"),
        (101, "101 scenarios"),
    ],
)
def test_plural_helper(count, phrase):
    assert plural(count, "scenario") == phrase


def test_irregular_plurals():
    for one, many in (("dependency", "dependencies"), ("category", "categories"), ("journey", "journeys")):
        assert plural(1, one, many) == f"1 {one}"
        assert plural(2, one, many) == f"2 {many}"
        assert plural(0, one, many) == f"0 {many}"


def test_page_escapes_title_intro_keys_and_headings():
    hostile = "<script>alert(1)</script>\"'"
    html = page(title=hostile, intro=[hostile], sections=[(hostile, hostile, "<p>ok</p>")], style="b{}")
    document = Document(html)
    assert "<script" not in html
    assert document.root.all("script") == []
    assert document.section(hostile).attrs["id"] == hostile  # escaped in the attribute, read back as text
    assert [el.tag for el in document.root.all("section")[0].all()] == ["h2", "p"]
    assert hostile in document.root.all("h2")[0].text
    assert hostile in document.root.all("title")[0].text
    assert hostile in document.root.all("nav")[0].text


def test_scenario_summary_shows_flags(plan):
    plan["scenarios"][0].update(limited=True, status="not_assessable", no_injection_method=True, injection_methods=[])
    plan["scenarios"][1].update(all_methods_irreversible=True, proposed=True)
    summaries = [s.text for s in doc_of(plan).section("scenarios").all("summary")]
    for flag in ("limited", "no injection method", "unresolved target"):
        assert flag in summaries[0]
    for flag in ("all methods irreversible", "proposed mode"):
        assert flag in summaries[1]
    assert "outside exposure analysis" in summaries[4]
    assert "limited" not in summaries[2]


def test_resolved_target_without_evidence_says_so(plan):
    target = plan["scenarios"][0]["targets"][0]
    target["evidence"] = None
    assert "no file:line evidence in the discovery contract" in doc_of(plan).section("scenarios").text


def test_unresolved_target_without_evidence_does_not_claim_the_contract_gave_none(plan):
    unresolved = [t for t in plan["scenarios"][0]["targets"] if t["unresolved"]]
    assert unresolved and unresolved[0]["evidence"] is None
    assert "no file:line evidence" not in doc_of(plan).section("scenarios").text


def test_escape_helper_handles_quotes_markup_and_carriage_return():
    assert e('<a href="x">\'&\r') == "&lt;a href=&quot;x&quot;&gt;&#x27;&amp;&#13;"
    assert e(5) == "5"
    assert e(None) == "None"


def test_render_source_has_no_replace_call():
    assert ".replace(" not in RENDER_SOURCE.read_text(encoding="utf-8")


def test_page_has_one_style_no_script_and_a_pinned_csp(plan):
    document = doc_of(plan)
    assert document.root.all("script") == []
    csp = next(m for m in document.root.all("meta") if "http-equiv" in m.attrs).attrs["content"]
    assert csp.startswith("default-src 'none'; style-src 'sha256-")
    assert csp.endswith("base-uri 'none'; form-action 'none'")


def test_default_title_is_the_target_segment(plan):
    plan["target"] = "/work/shop"
    assert doc_of(plan).root.all("title")[0].text == "Chaos test plan: shop"
    assert doc_of(plan, "Custom").root.all("title")[0].text == "Custom"


# ---- hostile text -------------------------------------------------------------------------------------------


def _schema():
    return json.loads(PLAN_SCHEMA.read_text(encoding="utf-8"))


def _is_string(node):
    kinds = node.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return "string" in kinds


def schema_string_paths(node, path="$"):
    """Schema paths of every string-typed node (enum or not), as (path, is_enum) pairs."""
    found = set()
    if _is_string(node):
        found.add((path, "enum" in node))
    for name, sub in node.get("properties", {}).items():
        found |= schema_string_paths(sub, f"{path}.{name}")
    if "items" in node:
        found |= schema_string_paths(node["items"], f"{path}[]")
    return found


def mutate(value, node, path, visit, *, enums):
    """Replace every string leaf (non-enum, or all when enums) via visit(path, old)."""
    if isinstance(value, str):
        if "enum" in node and not enums:
            return value
        return visit(path, value)
    if isinstance(value, dict):
        # the plan's run_id (#156) names the run, not content; the page does not render it
        return {
            k: v
            if (path, k) == ("$", "run_id")
            else mutate(v, node["properties"][k], f"{path}.{k}", visit, enums=enums)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [mutate(v, node["items"], f"{path}[]", visit, enums=enums) for v in value]
    return value


def marker(n):
    return f"<script>alert('{n}')</script></pre><img src=x onerror=\"{n}\">'\"&amp;"


def test_hostile_strings_are_inert_in_every_free_text_field():
    seen = {}

    def visit(path, old):
        seen[len(seen)] = path
        return marker(len(seen) - 1)

    plan = mutate(saturated_plan(), _schema(), "$", visit, enums=False)
    html = render_plan(plan, "<script>alert('title')</script>")
    document = Document(html)
    assert document.root.all("script") == []
    assert document.root.all("img") == []
    assert "<script" not in html
    text = document.root.text
    missing = [seen[n] for n in seen if marker(n) not in text]
    assert missing == []
    visited = set(seen.values())
    assert {
        "$.scenarios[].restore_state.method",
        "$.scenarios[].restore_state.return_to_baseline",
        "$.scenarios[].journey_baseline.note",
        "$.scenarios[].finding.id",
    } <= visited
    for element in document.root.all():
        if element.tag == "meta":
            continue
        assert not any("alert(" in value for value in element.attrs.values() if value), element.tag
    assert "<script>alert('title')</script>" in document.root.all("title")[0].text


def test_the_walker_covers_every_free_text_field():
    paths = set()

    def visit(path, old):
        paths.add(path)
        return old

    mutate(saturated_plan(), _schema(), "$", visit, enums=False)
    expected = {path for path, is_enum in schema_string_paths(_schema()) if not is_enum} - {"$.run_id"}
    assert paths == expected
    assert len(paths) >= 40


def test_saturated_plan_fills_every_nullable_and_empty_array():
    plan = saturated_plan()
    assert plan["ref"] and plan["journey_ordering"]["reason"] and plan["inputs"]["exposure_contract_version"]
    for sc in plan["scenarios"]:
        assert sc["result"] and sc["result"]["observed_signals"][0]["note"]
        assert sc["restore_state"]["method"] and sc["restore_state"]["return_to_baseline"]
        assert sc["journey_baseline"]["note"]
        for target in sc["targets"]:
            assert target["name"] and target["reason"] and target["evidence"] and target["descriptor"]
        assert sc["exposed_journeys"] and sc["injection_methods"]
        for signal in sc["expected_signals"]:
            assert signal["evidence"] and signal["conventions"]
    assert plan["inputs"]["accepted_proposed"]
    assert all(d["reason"] for d in plan["environment_profile"]["do_not_touch"])
    assert all(s["reason"] for s in plan["skipped_proposed"])
    assert all(a["scenario_ids"] for a in plan["assumptions"])


def _enum_paths():
    return sorted(path for path, is_enum in schema_string_paths(_schema()) if is_enum)


def test_hostile_enum_values_are_rejected_not_rendered():
    """Each enum-typed string leaf, mutated alone, makes render_plan raise; nothing hostile is rendered."""
    enum_paths = set(_enum_paths())
    base = saturated_plan()
    visited = []
    mutate(base, _schema(), "$", lambda p, old: visited.append(p) or old, enums=True)
    positions = [i for i, p in enumerate(visited) if p in enum_paths]
    assert len(positions) >= 15
    assert enum_paths - {"$.inputs.journey_source"} <= {visited[i] for i in positions}
    for position in positions:
        counter = []

        def visit(path, old, position=position, counter=counter):
            counter.append(path)
            return marker(0) if len(counter) - 1 == position else old

        mutated = mutate(copy.deepcopy(base), _schema(), "$", visit, enums=True)
        with pytest.raises(ValueError, match="schema"):
            render_plan(mutated)


def evil(n):
    return f'"><x-evil a=b onclick=evil{n}>#{n}'


def test_hostile_free_text_never_reaches_an_attribute_or_creates_an_element():
    seen = []

    def visit(path, old):
        seen.append(path)
        return evil(len(seen) - 1)

    plan = mutate(saturated_plan(), _schema(), "$", visit, enums=False)
    document = Document(render_plan(plan, evil(999)))
    assert len(seen) >= 40
    text = document.root.text
    assert [p for n, p in enumerate(seen) if evil(n) not in text] == []
    assert document.root.all("x-evil") == []
    for element in document.root.all():
        assert not any("evil" in value for value in element.attrs.values() if value), element.tag


@pytest.mark.parametrize(
    "mutate_plan",
    [
        lambda p: p["scenarios"][0].update(status="bogus"),
        lambda p: p["scenarios"][0]["priority"].update(criticality="urgent"),
        lambda p: p["scenarios"][0]["exposed_journeys"][0].update(link_status="maybe"),
        lambda p: p["scenarios"][0]["expected_signals"][0].update(source="guess"),
        lambda p: p["scenarios"][0]["expected_signals"][0].update(kind="vibe"),
        lambda p: p["scenarios"][0]["pass_criterion"].update(basis="hope"),
        lambda p: p["scenarios"][0].update(exposure_basis="assumed"),
        lambda p: p["scenarios"][0]["targets"][0].update(role="boss"),
        lambda p: p["scenarios"][0]["finding"].update(confidence="medium"),
        lambda p: p["coverage"]["categories"]["config"].update(status="skipped"),
        lambda p: p["inputs"].update(journey_source="rumor"),
        lambda p: p["run_protocol"][0].update(id="anything"),
        lambda p: p["journeys"][0].update(business_criticality="vital"),
    ],
)
def test_unknown_enum_values_raise(plan, mutate_plan):
    mutate_plan(plan)
    with pytest.raises(ValueError, match="schema"):
        render_plan(plan)


def test_unknown_result_outcome_raises(plan):
    plan["scenarios"][0]["result"] = {"outcome": "shrug", "observed_signals": []}
    with pytest.raises(ValueError, match="schema"):
        render_plan(plan)


def test_non_object_plan_raises():
    with pytest.raises(ValueError):
        render_plan([])  # ty: ignore[invalid-argument-type]


# ---- CLI ----------------------------------------------------------------------------------------------------


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def error_of(proc):
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert proc.stdout == ""
    assert "Traceback" not in proc.stderr
    body = last_error(proc.stderr, only=True)
    assert list(body) == ["error"] and isinstance(body["error"], str)
    return body["error"]


def write_plan(tmp_path, plan_doc=None, name="plan.json"):
    path = tmp_path / name
    path.write_text(json.dumps(plan_doc if plan_doc is not None else plan_example()), encoding="utf-8")
    return path


def test_cli_writes_the_report(tmp_path):
    path = write_plan(tmp_path)
    proc = run(path, "--out", tmp_path / "r.html")
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    assert proc.stdout.startswith("Report saved: ")
    assert (tmp_path / "r.html").read_text(encoding="utf-8").startswith("<!doctype html>")


def test_cli_default_output_is_beside_the_plan(tmp_path):
    path = write_plan(tmp_path)
    assert run(path).returncode == 0
    assert (tmp_path / "chaos-plan.html").is_file()


def test_cli_accepts_htm_and_a_title(tmp_path):
    path = write_plan(tmp_path)
    out = tmp_path / "r.htm"
    assert run(path, "--out", out, "--title", "My plan").returncode == 0
    assert "<title>My plan</title>" in out.read_text(encoding="utf-8")


def test_cli_refuses_existing_without_force(tmp_path):
    path = write_plan(tmp_path)
    out = tmp_path / "r.html"
    out.write_text("keep", encoding="utf-8")
    assert "--force" in error_of(run(path, "--out", out))
    assert out.read_text(encoding="utf-8") == "keep"
    assert run(path, "--out", out, "--force").returncode == 0
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert list(tmp_path.glob(".*.tmp")) == []


def test_cli_second_run_is_byte_identical(tmp_path):
    path = write_plan(tmp_path)
    run(path, "--out", tmp_path / "a.html")
    run(path, "--out", tmp_path / "b.html")
    assert (tmp_path / "a.html").read_bytes() == (tmp_path / "b.html").read_bytes()


def test_cli_refuses_out_inside_target(tmp_path):
    target = tmp_path / "repo"
    target.mkdir()
    doc = plan_example()
    doc["target"] = str(target)
    path = write_plan(tmp_path, doc)
    assert "inside the target" in error_of(run(path, "--out", target / "r.html"))
    assert not (target / "r.html").exists()


def test_cli_refuses_out_over_the_plan(tmp_path):
    path = write_plan(tmp_path)
    assert "html" in error_of(run(path, "--out", tmp_path / "plan.json"))


def test_cli_refuses_out_over_the_plan_itself(tmp_path):
    path = write_plan(tmp_path, name="plan.html")
    assert "overwrite input" in error_of(run(path, "--out", path))
    assert json.loads(path.read_text(encoding="utf-8"))["target"]


def test_cli_maps_a_render_failure_to_a_chaos_error(tmp_path, monkeypatch):
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_report

    def boom(plan_doc, title=None):
        raise ValueError("boom")

    monkeypatch.setattr(chaos_report, "render_plan", boom)
    with pytest.raises(ChaosError, match="boom"):
        chaos_report.main([str(write_plan(tmp_path)), "--out", str(tmp_path / "r.html")])
    assert not (tmp_path / "r.html").exists()


def test_cli_refuses_a_bad_suffix(tmp_path):
    path = write_plan(tmp_path)
    assert ".html" in error_of(run(path, "--out", tmp_path / "r.txt"))


def test_cli_refuses_an_invalid_plan(tmp_path):
    doc = plan_example()
    doc["scenarios"][0]["pass_criterion"]["basis"] = "target"
    path = write_plan(tmp_path, doc)
    assert "basis" in error_of(run(path, "--out", tmp_path / "r.html"))
    assert not (tmp_path / "r.html").exists()


def test_cli_refuses_a_plan_with_an_unknown_enum(tmp_path):
    doc = plan_example()
    doc["scenarios"][0]["status"] = "bogus"
    path = write_plan(tmp_path, doc)
    error_of(run(path, "--out", tmp_path / "r.html"))
    assert not (tmp_path / "r.html").exists()


def test_cli_error_lists_five_problems_and_counts_the_rest(tmp_path):
    doc = plan_example()
    for sc in doc["scenarios"]:
        sc["priority"]["rank"] = 99
    path = write_plan(tmp_path, doc)
    message = error_of(run(path, "--out", tmp_path / "r.html"))
    shown, _, rest = message.partition("the plan failed its check: ")[2].rpartition(" (+")
    assert shown.count("; ") == 4
    assert rest.endswith(" more)") and int(rest.split()[0]) >= 1


def test_cli_rejects_an_empty_title(tmp_path):
    path = write_plan(tmp_path)
    assert "title" in error_of(run(path, "--title", "  "))


def test_cli_unknown_flag_is_a_json_error(tmp_path):
    error_of(run(write_plan(tmp_path), "--nope"))


def test_cli_missing_argument_is_a_json_error():
    error_of(run())


@pytest.mark.parametrize("content", [None, b"", b"{", b"[]", b"[" * 100000 + b"]" * 100000, b"{}"])
def test_cli_hostile_plan_is_one_json_error(tmp_path, content):
    path = tmp_path / "plan.json"
    if content is not None:
        path.write_bytes(content)
    error_of(run(path, "--out", tmp_path / "r.html"))
    assert not (tmp_path / "r.html").exists()


@pytest.mark.parametrize("content", [b"\xff\xfe", b'{"a": NaN}', b"1" * 5000, b'"text"'])
def test_cli_more_hostile_plans_are_one_json_error(tmp_path, content):
    path = tmp_path / "plan.json"
    path.write_bytes(content)
    error_of(run(path, "--out", tmp_path / "r.html"))


def test_cli_directory_as_plan_is_one_json_error(tmp_path):
    error_of(run(tmp_path, "--out", tmp_path / "r.html"))


# ---- meaning of the values shown ----------------------------------------------------------------------------


def rows(document):
    """scenario id -> its <details> element, in page order."""
    section = document.section("scenarios")
    return {d.with_class("sid")[0].text: d for d in section.all("details")}


def row_text(row, cls):
    return [el.text for el in row.with_class(cls)]


def test_tiles_count_status_with_unequal_numbers_in_spec_order(plan):
    for sc, status in zip(
        plan["scenarios"], ["gap"] * 4 + ["partial"] * 2 + ["not_assessable", "covered"], strict=False
    ):
        sc["status"] = status
    document = doc_of(plan)
    labels = [t.with_class("label")[0].text for t in document.root.with_class("tile")]
    assert labels == ["Gap", "Partial", "Not assessable", "Covered"]
    assert tiles(document) == {"Gap": "4", "Partial": "2", "Not assessable": "1", "Covered": "1"}


def test_tiles_count_accepted_proposed_scenarios_and_say_so(plan):
    plan["scenarios"][0]["proposed"] = True
    document = doc_of(plan)
    assert sum(int(v) for v in tiles(document).values()) == 8
    caption = document.section("summary").with_class("tile-caption")[0].text
    assert "including accepted proposed modes" in caption and "not scenarios" in caption


def test_sections_are_in_the_fixed_order(plan):
    ids = [s.attrs["id"] for s in doc_of(plan).root.all("section")]
    assert ids == ["summary", "scenarios", "protocol", "proposed", "assumptions"]


def test_scenario_summary_shows_the_right_rank_and_status_label(plan):
    statuses = ["gap", "partial", "covered", "not_assessable"]
    for index, status in enumerate(statuses):
        plan["scenarios"][index]["status"] = status
        plan["scenarios"][index]["priority"]["rank"] = 10 + index
    found = rows(doc_of(plan))
    ids = [s["id"] for s in plan["scenarios"]]
    expected = [
        ("#10", "Gap", "bad"),
        ("#11", "Partial", "warn"),
        ("#12", "Covered", "ok"),
        ("#13", "Not assessable", "muted"),
    ]
    for sid, (rank, label, css) in zip(ids, expected, strict=False):
        row = found[sid]
        assert row_text(row, "rank") == [rank]
        assert row_text(row, "status") == [label]
        assert css in row.with_class("status")[0].attrs["class"].split()


def test_the_finding_line_shows_its_own_status_and_confidence(plan):
    plan["scenarios"][0]["status"] = "gap"
    plan["scenarios"][0]["finding"].update(status="covered", confidence="low")
    row = rows(doc_of(plan))[plan["scenarios"][0]["id"]]
    assert row_text(row, "finding") == [f"{plan['scenarios'][0]['finding']['id']}: Covered, confidence low"]


def test_pass_criterion_basis_labels_are_not_swapped(plan):
    plan["scenarios"][0]["pass_criterion"]["basis"] = "target"
    plan["scenarios"][1]["pass_criterion"]["basis"] = "current"
    found = rows(doc_of(plan))
    first, second = (found[plan["scenarios"][i]["id"]] for i in (0, 1))
    assert row_text(first, "basis")[0].startswith("Basis target: every expected signal must be observed.")
    assert row_text(second, "basis")[0].startswith("Basis current: record what is observed; remediation signals are")


def link(journey_id, status):
    return {"journey_id": journey_id, "business_criticality": "high", "link_status": status}


def test_link_status_labels_and_the_unproven_banner_count_are_exact(plan):
    scenarios = plan["scenarios"]
    scenarios[0]["exposed_journeys"] = [link("J1", "reachable")] * 4
    scenarios[1]["exposed_journeys"] = [link("J1", "not_reached")] * 2
    scenarios[2]["exposed_journeys"] = [link("J2", "unresolved")]
    for sc in scenarios[3:]:
        sc["exposed_journeys"] = []
    document = doc_of(plan)
    found = rows(document)
    assert set(row_text(found[scenarios[0]["id"]], "journey")) == {"J1 Create an order: high, link reachable"}
    assert set(row_text(found[scenarios[1]["id"]], "journey")) == {
        "J1 Create an order: high, link not reached (treated as possibly exposed)"
    }
    assert row_text(found[scenarios[2]["id"]], "journey") == [
        "J2 Cancel an order: high, link unresolved (treated as possibly exposed)"
    ]
    assert "3 journey links not proven reachable (not_reached or unresolved), in 2 scenarios" in document.banner


def test_not_analyzed_scenario_carries_the_possibly_exposed_note(plan):
    found = rows(doc_of(plan))
    notes = [row_text(row, "not-analyzed") for row in found.values()]
    assert sum(1 for n in notes if n) == 4
    assert all("treated as possibly exposed to every journey" in n[0] for n in notes if n)


def test_result_block_pins_outcome_signal_index_and_observed_flag(plan):
    scenarios = plan["scenarios"]
    for i, sc in enumerate(scenarios[:3]):
        template = sc["expected_signals"][0] if sc["expected_signals"] else scenarios[0]["expected_signals"][0]
        sc["expected_signals"] = [dict(template, description=f"SIG-A-{i}"), dict(template, description=f"SIG-B-{i}")]
    scenarios[0]["result"] = {"outcome": "pass", "observed_signals": [{"signal": 1, "observed": True, "note": "n1"}]}
    scenarios[1]["result"] = {"outcome": "fail", "observed_signals": [{"signal": 0, "observed": False, "note": None}]}
    scenarios[2]["result"] = {
        "outcome": "not_observed",
        "observed_signals": [
            {"signal": 1, "observed": False, "note": "gone"},
            {"signal": 0, "observed": True, "note": None},
        ],
    }
    found = rows(doc_of(plan))
    passed, failed, unseen = (found[scenarios[i]["id"]] for i in range(3))
    assert row_text(passed, "outcome") == ["Outcome: pass"] and "ok" in passed.with_class("outcome")[0].attrs["class"]
    assert row_text(failed, "outcome") == ["Outcome: fail"] and "bad" in failed.with_class("outcome")[0].attrs["class"]
    assert row_text(unseen, "outcome") == ["Outcome: not observed"]
    assert "warn" in unseen.with_class("outcome")[0].attrs["class"]
    assert row_text(passed, "obs") == ["SIG-B-0: observed. Note: n1"]
    assert row_text(failed, "obs") == ["SIG-A-1: not observed."]
    assert row_text(unseen, "obs") == ["SIG-B-2: not observed. Note: gone", "SIG-A-2: observed."]


def test_protocol_marks_exactly_the_environment_and_irreversible_steps(plan):
    items = doc_of(plan).section("protocol").all("li")
    must = {li.all("strong")[0].text for li in items if "must" in li.attrs["class"].split()}
    plain = {li.all("strong")[0].text for li in items if "must" not in li.attrs["class"].split()}
    titles = {step["id"]: step["title"] for step in plan["run_protocol"]}
    assert must == {titles["identify_environment"], titles["confirm_irreversible"]}
    assert plain == {titles[k] for k in ("baseline", "one_fault_at_a_time", "observe_and_judge", "restore_and_verify")}


def test_protocol_leads_with_the_prominent_user_assertion(plan):
    section = doc_of(plan).section("protocol")
    lead = section.with_class("must-assert")
    assert len(lead) == 1
    paragraph = lead[0]
    assert paragraph.tag == "p" and [c.tag for c in paragraph.children if not isinstance(c, str)] == ["strong"]
    assert paragraph.all("strong")[0].text == (
        "Before any injection the user must state explicitly that the environment is a test environment, "
        "and any irreversible action needs the user's explicit confirmation."
    )
    first = next(c for c in section.children if isinstance(c, Element) and c.tag != "h2")
    assert first is paragraph


def test_the_banner_points_to_the_run_protocol(plan):
    document = doc_of(plan)
    pointer = document.root.with_class("protocol-pointer")[0]
    link_element = pointer.all("a")[0]
    assert link_element.attrs["href"] == "#protocol" and link_element.text == "run protocol"
    assert "test environment" in pointer.text
    assert document.section("protocol")


def test_coverage_shows_every_category_status(plan):
    plan["coverage"]["categories"]["platform"]["status"] = "not-applicable"
    plan["coverage"]["categories"]["security"]["status"] = "failed"
    document = doc_of(plan)
    assert [li.text for li in document.section("summary").with_class("category")] == [
        "config: not-run",
        "network: discovered",
        "platform: not-applicable",
        "security: failed",
        "service: discovered",
    ]


def test_unresolved_targets_are_counted_distinct(plan):
    assert "1 distinct unresolved target (in 4 scenarios)" in doc_of(plan).banner
    second = next(t for t in plan["scenarios"][1]["targets"] if t["unresolved"])
    second["id"] = "config:other"
    assert "2 distinct unresolved targets (in 4 scenarios)" in doc_of(plan).banner


def test_unresolved_text_is_marked_bad(plan):
    row = rows(doc_of(plan))[plan["scenarios"][0]["id"]]
    unresolved = [el for el in row.all("div") if el.text.startswith("Unresolved:")]
    assert unresolved and "bad" in unresolved[0].attrs["class"].split()


# ---- the shared output guard: the plan holding results must never be replaced --------------------------------


def case_insensitive(tmp_path):
    (tmp_path / "CaseProbe").write_text("x", encoding="utf-8")
    return (tmp_path / "caseprobe").exists()


def snapshot(path):
    return path.read_bytes()


@pytest.mark.parametrize("force", [False, True])
def test_cli_refuses_a_case_flipped_output_over_the_plan(tmp_path, force):
    if not case_insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem")
    path = write_plan(tmp_path, name="p.html")
    before = snapshot(path)
    args = [path, "--out", tmp_path / "P.html"] + (["--force"] if force else [])
    assert "overwrite input" in error_of(run(*args))
    assert snapshot(path) == before


@pytest.mark.parametrize("force", [False, True])
def test_cli_refuses_a_symlink_to_the_plan(tmp_path, force):
    path = write_plan(tmp_path, name="p.html")
    (tmp_path / "link.html").symlink_to(path)
    before = snapshot(path)
    args = [path, "--out", tmp_path / "link.html"] + (["--force"] if force else [])
    assert "overwrite input" in error_of(run(*args))
    assert snapshot(path) == before
    assert (tmp_path / "link.html").is_symlink()


@pytest.mark.parametrize("force", [False, True])
def test_cli_refuses_a_hard_link_to_the_plan(tmp_path, force):
    path = write_plan(tmp_path, name="p.html")
    (tmp_path / "hard.html").hardlink_to(path)
    before = snapshot(path)
    args = [path, "--out", tmp_path / "hard.html"] + (["--force"] if force else [])
    assert "overwrite input" in error_of(run(*args))
    assert snapshot(path) == before


def test_destination_guard_uses_the_filesystem_not_strings(tmp_path):
    from chaoslib.cli import destination

    (tmp_path / "in.json").write_text("{}", encoding="utf-8")
    (tmp_path / "alias.json").hardlink_to(tmp_path / "in.json")
    with pytest.raises(ChaosError, match="overwrite input"):
        destination(
            tmp_path / "alias.json", suffixes=(".json",), target=str(tmp_path / "repo"), inputs=[tmp_path / "in.json"]
        )
    fresh = destination(
        tmp_path / "new.json", suffixes=(".json",), target=str(tmp_path / "repo"), inputs=[tmp_path / "in.json"]
    )
    assert fresh == (tmp_path / "new.json").resolve()


def _filled(plan_doc):
    plan_doc["scenarios"][0]["result"] = {"outcome": "fail", "observed_signals": []}
    return plan_doc


def test_nothing_was_executed_is_not_shown_beside_recorded_results(plan):
    plain = doc_of(plan)
    assert "Nothing was executed." in plain.banner
    assert "Nothing was executed against any environment." in plain.root.text
    filled = doc_of(_filled(plan))
    assert filled.root.with_class("result")  # the result block is rendered
    assert "Nothing was executed" not in filled.root.text
    assert "The generator executed nothing; the results shown were recorded by the executing agent" in filled.banner


def test_a_skipped_journey_baseline_shows_its_note(plan):
    skipped = next(sc for sc in plan["scenarios"] if sc["journey_baseline"]["skipped"])
    kept = next(sc for sc in plan["scenarios"] if not sc["journey_baseline"]["skipped"])
    found = rows(doc_of(plan))
    assert JOURNEY_BASELINE_SKIPPED_NOTE in found[skipped["id"]].text
    assert JOURNEY_BASELINE_SKIPPED_NOTE not in found[kept["id"]].text


def test_restore_state_is_shown_or_said_to_be_unrecorded(plan):
    first, second = plan["scenarios"][0], plan["scenarios"][1]
    first["restore_state"] = {"method": "stop_service", "return_to_baseline": "<b>scale</b> back to 3"}
    found = rows(doc_of(plan))
    text = found[first["id"]].text
    assert "Restore state" in text and "stop_service" in text and "<b>scale</b> back to 3" in text
    assert "<b>" not in render_plan(plan)
    assert "Restore state" in found[second["id"]].text and "not recorded" in found[second["id"]].text


def test_a_restore_record_without_a_result_warns_that_a_fault_may_be_active(plan):
    warning = "a restore record but no result: a fault may still be active; restore and verify before anything else."
    assert warning not in doc_of(plan).banner
    plan["scenarios"][0]["restore_state"] = {"method": "stop_service", "return_to_baseline": "x"}
    assert f"1 scenario has {warning}" in doc_of(plan).banner
    plan["scenarios"][1]["restore_state"] = {"method": "stop_service", "return_to_baseline": "x"}
    assert f"2 scenarios have {warning}" in doc_of(plan).banner
    plan["scenarios"][0]["result"] = {"outcome": "fail", "observed_signals": []}
    assert f"1 scenario has {warning}" in doc_of(plan).banner


def test_a_restore_record_counts_as_execution_for_the_generated_note(plan):
    assert "Nothing was executed" in doc_of(plan).root.text
    plan["scenarios"][0]["restore_state"] = {"method": "stop_service", "return_to_baseline": "x"}
    assert "Nothing was executed" not in doc_of(plan).root.text


def _plan_from_before_the_change(tmp_path):
    plan = plan_example()
    for scenario in plan["scenarios"]:
        del scenario["journey_baseline"], scenario["restore_state"]
        scenario["findings"] = [scenario.pop("finding")]
    old = tmp_path / "old.json"
    old.write_text(json.dumps(plan), encoding="utf-8")
    return old


def test_a_plan_from_before_the_contract_change_is_refused_by_the_report(tmp_path):
    proc = run(_plan_from_before_the_change(tmp_path), "--out", tmp_path / "old.html")
    assert (
        proc.returncode == 2
        and list(last_error(proc.stderr, only=True)) == ["error"]
        and "Traceback" not in proc.stderr
    )
    assert not (tmp_path / "old.html").exists()


def test_zero_journeys_with_ordering_available_is_not_labelled_as_unavailable():
    document = doc_of(generated(exposure=exposure_with([], [])))
    label = document.section("scenarios").all("summary")[0].text
    assert "no journeys in the exposure contract" in label and "no journey ordering" not in label


def test_zero_scenarios_with_every_category_discovered_says_there_were_no_findings():
    doc = generated([])
    for entry in doc["coverage"]["categories"].values():
        entry["status"] = "discovered"
    text = doc_of(doc).section("scenarios").text
    assert "limits banner" not in text
    assert "the resilience contract has no finding in a discovered category" in text


def test_zero_scenarios_with_a_skipped_proposed_finding_points_at_the_banner():
    doc = generated([finding(SVC, "replica_lag", "gap", proposed=True)])
    for entry in doc["coverage"]["categories"].values():
        entry["status"] = "discovered"
    assert doc["skipped_proposed"] and not doc["scenarios"]
    assert "see the limits banner" in doc_of(doc).section("scenarios").text


def test_cli_a_lone_surrogate_is_a_named_error_not_an_internal_one(tmp_path):
    doc = plan_example()
    doc["scenarios"][0]["dependency_name"] = "bad \ud800 text"  # valid JSON once escaped, not encodable
    path = write_plan(tmp_path, doc)
    message = error_of(run(path, "--out", tmp_path / "r.html"))
    assert "internal error" not in message and "UTF-8" in message
    assert not (tmp_path / "r.html").exists() and not list(tmp_path.glob(".*.tmp"))


def test_cli_bounds_a_hostile_enum_value_in_its_error(tmp_path):
    doc = plan_example()
    doc["scenarios"][0]["status"] = "z" * 2_000_000
    path = write_plan(tmp_path, doc)
    proc = run(path, "--out", tmp_path / "r.html")
    assert len(proc.stderr) < 10_000
    error_of(proc)


def test_the_report_states_the_ordering_rule(plan):
    rule = load_schema()["properties"]["scenarios"]["description"]
    assert " ".join(rule.split()) in " ".join(doc_of(plan).section("scenarios").text.split())


def test_the_ordering_rule_is_stated_even_with_no_scenarios():
    rule = load_schema()["properties"]["scenarios"]["description"]
    text = doc_of(generated([])).section("scenarios").text
    assert " ".join(rule.split()) in " ".join(text.split())


def test_a_restore_only_plan_does_not_claim_results_were_recorded(plan):
    plan["scenarios"][0]["restore_state"] = {"method": "stop_service", "return_to_baseline": "x"}
    banner = doc_of(plan).banner
    assert "the results shown were recorded" not in banner
    assert "the restore records shown were recorded by the executing agent" in banner
    assert "no results are recorded yet" in banner


def test_the_pending_restore_warning_says_how_to_reset_when_nothing_was_injected(plan):
    plan["scenarios"][0]["restore_state"] = {"method": "stop_service", "return_to_baseline": "x"}
    assert "If the fault was never injected, nothing needs restoring: set restore_state back to null" in (
        doc_of(plan).banner
    )


def test_a_not_analyzed_scenario_with_a_skipped_baseline_explains_why_no_journeys_are_listed(plan):
    found = rows(doc_of(plan))
    for sc in plan["scenarios"]:
        text = found[sc["id"]].text
        mentioned = "ranks as possibly exposed to every journey" in text
        assert mentioned == (sc["exposure_basis"] == "not_analyzed" and sc["journey_baseline"]["skipped"])
    assert any(sc["exposure_basis"] == "not_analyzed" and sc["journey_baseline"]["skipped"] for sc in plan["scenarios"])
