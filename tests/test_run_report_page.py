"""The report page shell, raw-data controls, Overview figures and the Not covered section."""

import base64
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import FULL, SUMMARIES, Document, render

from runreport import render as render_module
from runreport.assets import SCRIPT, STYLE
from runreport.frame import figures
from runreport.html import RawData
from runreport.inputs import Bundle, LoadedInput
from runreport.model import build_model
from runreport.render import Context, software_name
from runreport.summaries import Prose


def _pin(text):
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def _context(tmp_path, summaries=None, **kwargs):
    """A Context over the rendered fixture set, built the way render() builds it."""
    from run_report_fixtures import copy_full, pairs

    from runreport.inputs import InputSpec, load_bundle
    from runreport.summaries import load_summaries

    copy_full(tmp_path)
    bundle = load_bundle([InputSpec(p, s) for p, s in pairs(tmp_path)], tmp_path / "openapi.json")
    model = build_model(bundle)
    return Context(model, load_summaries(summaries, model), RawData(), [])


def test_shell_has_band_nav_and_ordered_sections(tmp_path):
    page = Document(render(tmp_path))
    assert page.by_id("overview").tag == "header"
    nav = next(n for n in page.root.all("nav") if n.attrs.get("aria-label") == "Sections")
    keys = [key for key, _, _ in render_module.SECTIONS]
    assert [a.attrs["href"] for a in nav.all("a")] == ["#overview"] + [f"#{k}" for k in keys]
    assert [s.attrs["id"] for s in page.root.all("section")] == keys
    assert len(page.root.all("h1")) == 1 and len(page.root.all("head")[0].all("title")) == 1


def test_csp_pins_the_inline_style_and_script(tmp_path):
    html = render(tmp_path)
    meta = next(m for m in Document(html).root.all("meta") if m.attrs.get("http-equiv") == "Content-Security-Policy")
    policy = meta.attrs["content"]
    assert "default-src 'none'" in policy and "img-src 'none'" in policy
    assert f"style-src '{_pin(STYLE)}'" in policy and f"script-src '{_pin(SCRIPT)}'" in policy
    assert f"<style>{STYLE}</style>" in html and f"<script>{SCRIPT}</script>" in html


def test_no_style_attributes_and_no_external_references(tmp_path):
    page = Document(render(tmp_path))
    elements = page.root.all()
    assert not [e.tag for e in elements if "style" in e.attrs and e.tag != "style"]
    assert not page.root.all("link") and not page.root.all("img")
    assert not [e for e in elements if str(e.attrs.get("src", e.attrs.get("href", ""))).startswith("http")]


def _figures(tmp_path, **kwargs):
    page = Document(render(tmp_path, **kwargs))
    figs = next(e for e in page.root.all() if "figs" in e.classes)
    return [
        (
            next(c for c in item.all() if "fig-l" in c.classes).text,
            next(c for c in item.all() if "fig-n" in c.classes).text,
        )
        for item in figs.children
    ]


def test_figures_for_the_full_set(tmp_path):
    assert _figures(tmp_path) == [
        ("Journeys", "3"),
        ("Personas", "4"),
        ("Clusters", "2"),
        ("Dependencies", "6"),
        ("Scenarios", "3"),
        ("Arazzo workflows", "4"),
        ("Operations covered", "3/5"),
    ]


def test_figures_without_spec_and_without_inputs(tmp_path):
    assert dict(_figures(tmp_path / "a", openapi=None))["Operations covered"] == "spec not supplied"
    only = dict(_figures(tmp_path / "b", names=["journeys.md"]))
    assert (
        only["Scenarios"] == "not run" and only["Dependencies"] == "not run" and only["Arazzo workflows"] == "not run"
    )
    assert only["Journeys"] != "not run"


def test_headline_from_summaries_else_template(tmp_path):
    with_summaries = Document(render(tmp_path / "a", summaries=FULL / "summaries.json"))
    assert with_summaries.root.all("h1")[0].text == "Order placement is covered; settlement is not."
    lede = next(e for e in with_summaries.root.all("p") if "lede" in e.classes)
    assert lede.attrs["data-source"] == "summary"
    plain = Document(render(tmp_path / "b"))
    assert plain.root.all("h1")[0].text.startswith("Run report for")
    assert next(e for e in plain.root.all("p") if "lede" in e.classes).attrs["data-source"] == "template"


def test_raw_control_is_closed_and_names_its_source():
    html = RawData().control({"id": "J1", "evidence": ["a.go:1"]}, "journeys.json", "/candidates/0")
    assert html.startswith('<details class="raw">') and " open" not in html
    assert "journeys.json" in html and "/candidates/0" in html and "<li>a.go:1</li>" in html
    hostile = RawData().control({"id": "<script>x</script>", "evidence": [{"site": "<b>"}]}, "c.json", "/a&b")
    assert "<script>" not in hostile and "&lt;b&gt;" in hostile and "/a&amp;b" in hostile


def test_summary_paragraph_marks_its_source(tmp_path):
    with_summaries = _context(tmp_path / "a", FULL / "summaries.json")
    html = with_summaries.summary("journeys", "T")
    assert 'data-source="summary"' in html and 'href="#journey-J1"' in html and ">T<" not in html
    assert 'data-source="template"' in _context(tmp_path / "b").summary("stack", "T")


def test_link_falls_back_to_text_for_unknown_ids(tmp_path):
    ctx = _context(tmp_path)
    assert 'href="#journey-J1"' in ctx.link("journey", "J1")
    unknown = ctx.link("journey", "J99")
    assert "href" not in unknown and "J99" in unknown
    assert "J1" in ctx.record("journey", "J1") and ctx.record("journey", "J99") == ""


def _not_covered(html):
    return Document(html).section("Not covered and not run")


def test_not_covered_lists_absent_unrecognized_and_unvalidated(tmp_path):
    (tmp_path / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "notes.txt").write_text("scratch", encoding="utf-8")
    section = _not_covered(render(tmp_path, names=["journeys.md", "notes.txt"]))
    text = section.text
    assert "Stack" in text and "notes.txt" in text and "not validated" in text


def test_not_covered_lists_uncovered_operations_or_surface_coverage(tmp_path):
    assert "listReports" in _not_covered(render(tmp_path / "a")).text
    without = _not_covered(render(tmp_path / "b", names=["journeys.json"], openapi=None)).text
    assert "3 of 5 public HTTP routes" in without


def test_replaced_summaries_are_in_the_footer(tmp_path):
    page = Document(render(tmp_path, summaries=SUMMARIES / "bad-cite.json"))
    listing = page.by_id("replaced-summaries")
    assert listing is not None and "journey:J99" in listing.text
    assert [li.tag for li in listing.children if hasattr(li, "tag")] == ["li"] * len(listing.all("li"))
    assert "secret-safe" in page.root.all("footer")[0].text


def test_malformed_and_absent_summaries_are_stated(tmp_path):
    assert "Summaries were not generated" in _not_covered(render(tmp_path / "a")).text
    malformed = _not_covered(render(tmp_path / "b", summaries=SUMMARIES / "malformed.json")).text
    assert "Summaries were not used" in malformed and "$" in malformed


def test_a_failing_section_does_not_fail_the_report(tmp_path, monkeypatch):
    def boom(ctx):
        raise KeyError("x")

    monkeypatch.setattr(render_module, "SECTIONS", [*render_module.SECTIONS, ("boom", "Boom", boom)])
    page = Document(render(tmp_path))
    failure = next(e for e in page.root.all("p") if "render-failure" in e.classes)
    assert "KeyError" in failure.text
    assert "boom" in _not_covered(render(tmp_path / "again")).text


def _bundle(**data):
    inputs = {k: LoadedInput(k, f"{k}.json", Path(f"{k}.json"), "0" * 64, v, False) for k, v in data.items()}
    return Bundle(inputs)


def _docs(*titles):
    return {"corpus": [{"doc_type": "readme", "title": t} for t in titles]}


def test_title_inference():
    assert software_name(_bundle(docs=_docs("orders service"))) == "orders service"
    assert (
        software_name(_bundle(docs=_docs("orders"), stack={"metadata": {"software_name": "  Checkout  "}}))
        == "Checkout"
    )
    assert software_name(_bundle(topology={"project_name": "Topo"})) == "Topo"
    assert software_name(_bundle(docs=_docs("orders", "other"), stack={"repo_name": "r"})) == "r"
    assert software_name(_bundle(docs=_docs("Overview"), stack={"repo_name": "checkout-repo"})) == "checkout-repo"
    assert software_name(_bundle(docs=_docs("  "), stack={"inventory": {"root": "/saved/x/repo-dir/"}})) == "repo-dir"
    assert software_name(_bundle(stack={"inventory": {"root": "C:\\saved\\win-repo\\"}})) == "win-repo"
    for root in ("/", "C:\\", None, "  "):
        assert software_name(_bundle(stack={"inventory": {"root": root}})) == "Unknown software"
    assert software_name(_bundle()) == "Unknown software"


def test_default_and_explicit_title_and_determinism(tmp_path):
    html = render(tmp_path / "a")
    assert Document(html).root.all("title")[0].text == "Run report: orders service"
    assert html == render(tmp_path / "b")
    assert Document(render(tmp_path / "c", title="Mine")).root.all("title")[0].text == "Mine"


def test_uncovered_operations_collapse_when_long(tmp_path):
    from run_report_fixtures import copy_full, pairs

    from runreport.inputs import InputSpec, load_bundle
    from runreport.render import render_report

    plain = Document(render(tmp_path / "plain")).by_id("uncovered-operations")
    assert "2 of 5 operations are reached by no workflow." in plain.text
    assert not plain.all("details") and len(plain.all("li")) == 2

    copy_full(tmp_path / "long")
    spec = json.loads((FULL / "openapi.json").read_text(encoding="utf-8"))
    for n in range(12):
        spec["paths"][f"/extra/{n}"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    spec_path = tmp_path / "long" / "big-openapi.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    bundle = load_bundle([InputSpec(p, s) for p, s in pairs(tmp_path / "long")], spec_path)
    model = build_model(bundle)
    page = Document(render_report(model, Prose("absent"), None))
    block = page.by_id("uncovered-operations")
    assert "14 of 17 operations are reached by no workflow." in block.text
    drawers = block.all("details")
    assert len(drawers) == 1 and "open" not in drawers[0].attrs
    assert next(iter(drawers[0].all("summary"))).text == "All 14 operations no workflow reaches"
    assert len(drawers[0].all("li")) == 14


def test_templated_lede_names_only_supplied_counts(tmp_path):
    from runreport.frame import headline_and_lede

    from run_report_fixtures import copy_full, pairs
    from runreport.inputs import InputSpec, load_bundle

    copy_full(tmp_path, ["journeys.md"])
    bundle = load_bundle([InputSpec(p, s) for p, s in pairs(tmp_path, ["journeys.md"])], None)
    ctx = Context(build_model(bundle), Prose("absent"), RawData(), [])
    assert headline_and_lede(ctx)[1] == "This run produced 3 journeys, 4 personas, 2 clusters."


def test_inline_script_reveals_link_targets():
    for needle in ('"hashchange"', "getElementById", '"DETAILS"', "scrollIntoView"):
        assert needle in SCRIPT


def test_inline_script_reveals_on_a_repeat_click_of_the_same_link():
    # A repeat click on the same hash fires no hashchange; a click listener must reveal the target.
    assert '"click"' in SCRIPT and 'a[href^="#"]' in SCRIPT


def test_figures_function_is_ordered(tmp_path):
    assert next(label for label, _ in figures(_context(tmp_path))) == "Journeys"


def test_prose_default_is_absent():
    assert Prose("absent").sections == {}


@pytest.mark.parametrize("name", ["style", "script"])
def test_inline_assets_carry_no_network_reference(name):
    text = STYLE if name == "style" else SCRIPT
    assert "http" not in text and "@import" not in text and "url(" not in text


def test_open_drawer_pins_a_visible_close_control_inside_itself():
    wide = STYLE[STYLE.index("@media(min-width:900px){details.raw[open]") :]
    wide = wide[: wide.index("footer{")]
    assert "details.raw[open]>summary{position:fixed" in wide
    assert 'details.raw[open]>summary::after{content:"Close"' in wide
    # The pinned summary stays focusable: it is never hidden or taken out of the tab order.
    summary_rule = wide[wide.index("details.raw[open]>summary{") :].split("}")[0]
    assert "display:none" not in summary_rule and "visibility:hidden" not in summary_rule
    # The control sits over the drawer's own column, so it cannot be covered by it.
    assert "width:min(560px,45vw)" in summary_rule and "right:0" in summary_rule


def test_drawer_close_control_is_the_summary_element(tmp_path):
    html = RawData().control({"id": "J1"}, "journeys.json", "/candidates/0")
    assert html.index("<summary>") < html.index('class="raw-body"')


def test_every_access_value_has_a_color():
    schema = json.loads((REPO / "discover/references/contracts/access-matrix.schema.json").read_text())
    values = schema["properties"]["cells"]["items"]["properties"]["access"]["enum"]
    colors = {}
    for value in [*values, "other"]:
        match = re.search(rf"\.access-{value} \.access-value[^{{]*\{{[^}}]*?color:([^;}}]+)", STYLE)
        assert match, value
        colors[value] = match.group(1)
    assert len({colors["allowed"], colors["conditional"], colors["denied"]}) == 3
