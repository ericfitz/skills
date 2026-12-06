"""Whole-page guarantees of the rendered report: offline, linked, inert, partial-run safe and deterministic."""

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, SCHEMAS, SUMMARIES, Document, copy_full, pairs

from runreport import render as render_module
from runreport.model import anchor

PINNED_FULL_SHA256 = "22e91cbea0905c7db501fb0aa35151818d0d809e6a4951e28736d22e96a97044"

DISCOVERY_ONLY = ["stack.json", "docs.json", "personas.json", "journeys.json", "access-matrix.json", "topology.json"]
SECTION_IDS = [
    "overview",
    "personas",
    "journeys",
    "gaps",
    "stack",
    "dependencies",
    "exposure",
    "plans",
    "arazzo",
    "not-covered",
]


def render(tmp_path, names=None, summaries=None, openapi="openapi.json", title=None) -> str:
    """Render through main() into tmp_path and return the page text; fixtures are copied into tmp_path/in."""
    source = copy_full(tmp_path / "in", names)
    argv = []
    for path, schema in pairs(source):
        argv += ["--input", str(path)] + (["--schema", str(schema)] if schema else [])
    if openapi:
        argv += ["--openapi", str(copy_file(source, openapi))]
    if summaries:
        argv += ["--summaries", str(summaries)]
    if title:
        argv += ["--title", title]
    out = tmp_path / "run-report.html"
    assert cli.main([*argv, "--out", str(out)]) == 0
    return out.read_text(encoding="utf-8")


def copy_file(directory, name):
    target = directory / name
    target.write_bytes((FULL / name).read_bytes())
    return target


def failures(text):
    return [e for e in Document(text).root.all() if "render-failure" in e.classes]


def run_argv(directory, out, extra=()):
    argv = []
    for path, schema in pairs(directory):
        argv += ["--input", str(path)] + (["--schema", str(schema)] if schema else [])
    return [*argv, *extra, "--out", str(out)]


def test_offline(tmp_path):
    page = Document(render(tmp_path, summaries=FULL / "summaries.json"))
    for tag in ("link", "img", "iframe"):
        assert not page.root.all(tag)
    for element in page.root.all():
        for attr in ("src", "href"):
            assert not re.match(r"^https?://", element.attrs.get(attr) or "", re.I)
    for tag in ("style", "script"):
        found = page.root.all(tag)
        assert len(found) == 1 and "src" not in found[0].attrs


def test_every_internal_link_has_a_target(tmp_path):
    page = Document(render(tmp_path, summaries=FULL / "summaries.json"))
    ids = page.ids()
    assert len(ids) == len(set(ids))
    for element in page.root.all("a"):
        href = element.attrs.get("href", "")
        if href.startswith("#"):
            assert href[1:] in ids, href


def test_cross_links_exist(tmp_path):
    page = Document(render(tmp_path))
    ids = set(page.ids())
    plan = json.loads((FULL / "chaos-plan.json").read_text())
    expected = [anchor("persona", f"P{n}") for n in range(1, 5)]
    expected += [anchor("journey", j) for j in ("J1", "J2", "J4")] + [anchor("cluster", c) for c in ("C1", "C2")]
    expected += [anchor("scenario", s) for s in ("S1", "S2", "S3")]
    expected += [anchor("chaos", s["id"]) for s in plan["scenarios"]]
    workflows = [w["workflowId"] for w in yaml.safe_load((FULL / "shop.arazzo.yaml").read_text())["workflows"]]
    expected += [anchor("workflow", w) for w in workflows] + [anchor("requirement", r) for r in ("R1", "R2")]
    assert len(plan["scenarios"]) == 8 and len(workflows) == 4
    assert [a for a in expected if a not in ids] == []


def test_raw_data_is_never_shown_by_default(tmp_path):
    page = Document(render(tmp_path))
    details = page.root.all("details")
    assert details and not any("open" in d.attrs for d in details)

    def walk(element, inside):
        for child in element.children:
            if hasattr(child, "tag"):
                if child.tag == "pre":
                    assert inside, "a <pre> outside details.raw"
                walk(child, inside or (child.tag == "details" and "raw" in child.classes))

    walk(page.root, False)


def test_no_section_failed_on_the_full_set(tmp_path):
    assert failures(render(tmp_path, summaries=FULL / "summaries.json")) == []


@pytest.mark.parametrize("names", [DISCOVERY_ONLY, [*DISCOVERY_ONLY, "scenarios.json"], ["journeys.md"]])
def test_partial_runs_render(tmp_path, names):
    text = render(tmp_path, names)
    page = Document(text)
    assert all(page.by_id(key) is not None for key in SECTION_IDS)
    assert failures(text) == []
    absent = page.by_id("not-covered").text
    for missing in ("Chaos plan", "Exposure", "Resilience"):
        assert missing in absent
    if "scenarios.json" not in names:
        assert "Integration scenarios" in absent
    ids = set(page.ids())
    for element in page.root.all("a"):
        href = element.attrs.get("href", "")
        assert not href.startswith("#") or href[1:] in ids, href


def test_journeys_md_precedence_is_stated(tmp_path):
    page = Document(render(tmp_path))
    assert "journeys: using journeys.md (confirmed)" in page.by_id("not-covered").text


def test_worked_examples_render(tmp_path):
    examples = [
        (REPO / "discover" / "references" / "contracts" / "examples" / f"{stem}.example.json", f"{stem}.json")
        for stem in ("stack", "docs", "personas", "access-matrix", "journeys", "topology", "synthesis")
    ]
    examples += [
        (REPO / "discover" / "references" / "contracts" / "examples" / "exposure.example.json", "exposure.json"),
        (REPO / "discover" / "references" / "contracts" / "examples" / "resilience.example.json", "resilience.json"),
        (
            REPO / "test-integration" / "references" / "contracts" / "examples" / "scenario.example.json",
            "scenarios.json",
        ),
        (
            REPO / "test-integration" / "references" / "contracts" / "examples" / "chaos-plan.example.json",
            "chaos-plan.json",
        ),
    ]
    for stem in ("config", "network", "package", "platform", "security", "service"):
        examples.append(
            (REPO / "discover" / "references" / "contracts" / "examples" / f"{stem}.example.json", f"{stem}.json")
        )
    for source, name in examples:
        directory = tmp_path / source.stem
        directory.mkdir()
        (directory / name).write_bytes(source.read_bytes())
        schema = SCHEMAS.get(name) or REPO / "discover" / "references" / "contracts" / "discovery.schema.json"
        out = tmp_path / f"{source.stem}.html"
        assert cli.main(["--input", str(directory / name), "--schema", str(schema), "--out", str(out)]) == 0, source
        assert failures(out.read_text(encoding="utf-8")) == [], source


def _spec_figure(text):
    return re.search(r'fig-n">([^<]+)</div><div class="fig-l">Operations covered', text).group(1)


def test_openapi_spec_is_never_embedded(tmp_path):
    marker = "SPEC-MARKER-7f3a91"
    spec = json.loads((FULL / "openapi.json").read_text())
    spec["info"]["description"] = marker
    spec.setdefault("components", {}).setdefault("schemas", {})["Marked"] = {"type": "string", "description": marker}
    directory = copy_full(tmp_path / "in")
    path = tmp_path / "custom-openapi.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "r.html"
    assert cli.main(run_argv(directory, out, ["--openapi", str(path)])) == 0
    assert marker not in out.read_text(encoding="utf-8")


def test_openapi_json_yaml_and_absent(tmp_path):
    figures = {}
    for name in ("openapi.json", "openapi.yaml", None):
        directory = tmp_path / str(name)
        figures[name] = _spec_figure(render(directory, openapi=name))
    assert figures["openapi.json"] == figures["openapi.yaml"] == "3/5"
    assert figures[None] == "spec not supplied"


def _summary_paragraphs(text):
    page = Document(text)
    return [p for p in page.root.all("p") if "summary" in p.classes]


def test_summaries_valid_bad_cite_malformed_absent(tmp_path):
    cases = {
        "valid": (FULL / "summaries.json", 9),
        "bad-cite": (SUMMARIES / "bad-cite.json", 8),
        "malformed": (SUMMARIES / "malformed.json", 0),
        "absent": (None, 0),
    }
    for label, (path, summarized) in cases.items():
        text = render(tmp_path / label, summaries=path)
        paragraphs = _summary_paragraphs(text)
        assert len(paragraphs) == 9, label
        assert sum(p.attrs.get("data-source") == "summary" for p in paragraphs) == summarized, label
        if label == "bad-cite":
            assert Document(text).by_id("replaced-summaries") is not None
        if label == "malformed":
            assert "Summaries were not used" in text
        if label == "absent":
            assert "not generated" in text


HOSTILE = ["</script><script>alert(1)</script>", "<img src=x onerror=1>", "javascript:alert(1)"]


def test_hostile_strings_are_inert(tmp_path):
    directory = copy_full(tmp_path / "in")
    journeys = json.loads((directory / "journeys.json").read_text())
    journeys["candidates"][0]["name"] = HOSTILE[0]
    journeys["candidates"][0]["evidence"] = [HOSTILE[1]]
    (directory / "journeys.json").write_text(json.dumps(journeys), encoding="utf-8")
    personas = json.loads((directory / "personas.json").read_text())
    personas["personas"][0]["description"] = HOSTILE[2]
    (directory / "personas.json").write_text(json.dumps(personas), encoding="utf-8")
    arazzo = (
        (directory / "shop.arazzo.yaml").read_text().replace("workflowId: health-probe", f"workflowId: '{HOSTILE[1]}'")
    )
    (directory / "shop.arazzo.yaml").write_text(arazzo, encoding="utf-8")
    summaries = json.loads((FULL / "summaries.json").read_text())
    summaries["findings"][0]["body"] = HOSTILE[0] + HOSTILE[2]
    (tmp_path / "summaries.json").write_text(json.dumps(summaries), encoding="utf-8")
    out = tmp_path / "r.html"
    argv = run_argv(directory, out, ["--summaries", str(tmp_path / "summaries.json")])
    assert cli.main(argv) == 0
    page = Document(out.read_text(encoding="utf-8"))
    assert len(page.root.all("script")) == 1 and not page.root.all("img")
    assert not any((e.attrs.get("href") or "").startswith("javascript:") for e in page.root.all())
    visible = [e.text for e in page.root.all() if e.tag not in {"script", "style"}]
    for needle in (*HOSTILE, HOSTILE[0] + HOSTILE[2]):
        assert any(needle in text for text in visible), needle


def _unvalidated_exposure(tmp_path):
    directory = copy_full(tmp_path / "in")
    exposure = json.loads((directory / "exposure.json").read_text())
    exposure["links"] = [{}]
    (directory / "exposure.json").write_text(json.dumps(exposure), encoding="utf-8")
    argv = []
    for path, schema in pairs(directory):
        argv += ["--input", str(path)]
        if schema and path.name != "exposure.json":
            argv += ["--schema", str(schema)]
    return argv


def test_malformed_unvalidated_input_degrades_one_section(tmp_path, monkeypatch):
    out = tmp_path / "r.html"
    argv = _unvalidated_exposure(tmp_path)
    # The section renderers tolerate every single-field type error in exposure.json, so the input renders.
    assert cli.main([*argv, "--out", str(out)]) == 0
    assert failures(out.read_text(encoding="utf-8")) == []
    # A renderer that does raise on such data is contained to its own section, end to end through main().

    def boom(ctx):
        raise KeyError("journey_id")

    sections = [(k, h, boom if k == "exposure" else f) for k, h, f in render_module.SECTIONS]
    monkeypatch.setattr(render_module, "SECTIONS", sections)
    assert cli.main([*argv, "--out", str(out)]) == 0
    page = Document(out.read_text(encoding="utf-8"))
    found = [e for e in page.root.all() if "render-failure" in e.classes]
    assert len(found) == 1 and "KeyError" in found[0].text
    assert found[0] in page.by_id("exposure").all()
    assert page.by_id("journeys").all("details")
    block = page.by_id("not-covered").all()
    heading = next(i for i, x in enumerate(block) if x.tag == "h3" and x.text == "Sections that could not be rendered")
    items = next(x for x in block[heading:] if x.tag == "ul")
    assert len(items.all("li")) >= 1, "the unrendered-sections list is empty"
    assert [li.text for li in items.all("li")] == ["exposure"]


def test_render_is_deterministic_and_pinned(tmp_path):
    first = render(tmp_path / "a", summaries=FULL / "summaries.json")
    second = render(tmp_path / "b", summaries=FULL / "summaries.json")
    assert first == second
    digest = hashlib.sha256(first.encode("utf-8")).hexdigest()
    assert digest == PINNED_FULL_SHA256, digest


def _contract(directory, name):
    path = directory / name
    text = path.read_text(encoding="utf-8")
    if name.endswith(".json"):
        return json.loads(text)
    if name.endswith((".yaml", ".yml")):
        return yaml.safe_load(text)
    body = text.rsplit("```json\n", 1)[1]
    return json.loads(body.split("\n```", 1)[0])


def _resolve(document, pointer):
    for token in pointer.split("/")[1:]:
        token = token.replace("~1", "/").replace("~0", "~")
        document = document[int(token)] if isinstance(document, list) else document[token]
    return document


MATRIX_POINTERS = re.compile(r"/cells/\d+(, /cells/\d+)*|/cells")


def test_a_matrix_persona_with_no_cells_points_at_the_bare_cells_list(tmp_path):
    copy_full(tmp_path, ["access-matrix.json", "personas.json"])  # personas supply the rows
    path = tmp_path / "access-matrix.json"
    matrix = json.loads(path.read_text(encoding="utf-8"))
    quiet = matrix["cells"][0]["persona_id"]
    matrix["cells"] = [c for c in matrix["cells"] if c["persona_id"] != quiet]
    assert matrix["cells"]
    path.write_text(json.dumps(matrix), encoding="utf-8")
    from runreport.inputs import InputSpec, load_bundle
    from runreport.model import build_model
    from runreport.render import render_report
    from runreport.summaries import load_summaries

    model = build_model(
        load_bundle([InputSpec(tmp_path / n, None) for n in ("access-matrix.json", "personas.json")], None)
    )
    page = Document(render_report(model, load_summaries(None, model)))
    (table,) = [t for t in page.root.all("table") if "matrix" in t.classes]
    controls = [d for d in table.all("details") if "raw" in d.classes]
    bare = [
        d for d in controls if next(p for p in d.all("p") if "raw-src" in p.classes).text.split(" · ")[1] == "/cells"
    ]
    assert len(bare) == 1  # the persona with no cells; every other control names its cell indexes
    resolved = _resolve(matrix, "/cells")  # a bare pointer loops zero times in the test above, so resolve it here
    assert isinstance(resolved, list) and resolved == matrix["cells"]
    assert json.loads(next(iter(bare[0].all("pre"))).text)["cells"] == []


def test_every_raw_control_points_at_its_record(tmp_path):
    page = Document(render(tmp_path, summaries=FULL / "summaries.json"))
    pointer_form = re.compile(r"^(/([^/~]|~[01])*)*$")
    # The renderer marks the access matrix with `<table class="matrix">`; its controls are the ones inside it.
    matrix_tables = [t for t in page.root.all("table") if "matrix" in t.classes]
    assert len(matrix_tables) == 1
    matrix_controls = {id(d) for t in matrix_tables for d in t.all("details") if "raw" in d.classes}
    assert matrix_controls
    seen_matrix = checked = derived = 0
    for control in (d for d in page.root.all("details") if "raw" in d.classes):
        source = next(p for p in control.all("p") if "raw-src" in p.classes).text
        parts = source.split(" · ")
        contract, pointer = parts[0], parts[1]
        note = parts[2] if len(parts) > 2 else None
        shown = json.loads(next(iter(control.all("pre"))).text)
        if contract == "summaries (accepted findings)":
            derived += 1
            continue
        document = _contract(tmp_path / "in", contract)
        if id(control) in matrix_controls:
            assert contract.startswith("access-matrix") and MATRIX_POINTERS.fullmatch(pointer), source
            seen_matrix += 1
            for k, p in enumerate(pointer.split(", ")):
                assert _resolve(document, p) == shown["cells"][k], source
        else:
            assert pointer_form.match(pointer), source
            value = _resolve(document, pointer)
            if note and note.startswith("dependencies omitted"):
                value = {k: v for k, v in value.items() if k != "dependencies"}
            assert value == shown, source
        checked += 1
    assert seen_matrix == len(matrix_controls)
    assert derived == 2
    assert checked >= 90
