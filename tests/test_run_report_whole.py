"""Whole-page guarantees of the rendered report: offline, linked, inert, partial-run safe and deterministic."""

import hashlib
import json
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import runfiles
import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, SUMMARIES, Document, copy_full, new_run, render_edited, where, write_config
from runfiles_fixtures import install

from runreport import render as render_module
from runreport.model import anchor

PINNED_FULL_SHA256 = "6472f25ec4ae64dcd9598261056dce40f6e1e4ac266ccaefceda97b28435c8a1"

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


def render_in(tmp_path, names=None, summaries=None, openapi="openapi.json", title=None):
    """Render through main() a run of tmp_path/project holding the fixtures; returns (page text, run)."""
    target = tmp_path / "project"
    target.mkdir(parents=True)
    run = new_run(target)
    wanted = [p.name for p in sorted(FULL.iterdir()) if p.name not in ("openapi.json", "openapi.yaml")]
    wanted = wanted if names is None else list(names)
    copy_full(run, [*wanted, *([openapi] if openapi else [])], openapi=openapi)
    if summaries:
        install(run, "summaries.json", summaries)
    argv = [str(target), "--run", run.run_id]
    if title:
        argv += ["--title", title]
    assert cli.main(argv) == 0
    return runfiles.sealed_path(run, "run-report.html").read_text(encoding="utf-8"), run


def render(tmp_path, names=None, summaries=None, openapi="openapi.json", title=None) -> str:
    return render_in(tmp_path, names, summaries, openapi, title)[0]


def copy_file(directory, name):
    target = directory / name
    target.write_bytes((FULL / name).read_bytes())
    return target


def failures(text):
    return [e for e in Document(text).root.all() if "render-failure" in e.classes]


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
        target = tmp_path / source.stem
        target.mkdir()
        run = new_run(target)
        document = json.loads(source.read_text(encoding="utf-8"))
        if name == "chaos-plan.json":
            runfiles.write_project_json(run, name, document)
        else:
            runfiles.write_json(run, name, document)
        assert cli.main([str(target), "--run", run.run_id]) == 0, source
        page = runfiles.sealed_path(run, "run-report.html").read_text(encoding="utf-8")
        assert failures(page) == [], source


def _spec_figure(text):
    return re.search(r'fig-n">([^<]+)</div><div class="fig-l">Operations covered', text).group(1)


def test_openapi_spec_is_never_embedded(tmp_path):
    marker = "SPEC-MARKER-7f3a91"
    spec = json.loads((FULL / "openapi.json").read_text())
    spec["info"]["description"] = marker
    spec.setdefault("components", {}).setdefault("schemas", {})["Marked"] = {"type": "string", "description": marker}
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target), ["stack.json"])
    (target / "custom-openapi.json").write_text(json.dumps(spec), encoding="utf-8")
    write_config(target, openapi_spec="custom-openapi.json")
    assert cli.main([str(target), "--run", run.run_id]) == 0
    assert marker not in runfiles.sealed_path(run, "run-report.html").read_text(encoding="utf-8")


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
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target))
    journeys = json.loads(where(run, "journeys.json").read_text())
    journeys["candidates"][0]["name"] = HOSTILE[0]
    journeys["candidates"][0]["evidence"] = [HOSTILE[1]]
    where(run, "journeys.json").write_text(json.dumps(journeys), encoding="utf-8")
    personas = json.loads(where(run, "personas.json").read_text())
    personas["personas"][0]["description"] = HOSTILE[2]
    where(run, "personas.json").write_text(json.dumps(personas), encoding="utf-8")
    arazzo = where(run, "shop.arazzo.yaml")
    arazzo.write_text(arazzo.read_text().replace("workflowId: health-probe", f"workflowId: '{HOSTILE[1]}'"))
    summaries = json.loads((FULL / "summaries.json").read_text())
    summaries["findings"][0]["body"] = HOSTILE[0] + HOSTILE[2]
    install(run, "summaries.json", summaries)
    assert cli.main([str(target), "--run", run.run_id]) == 0
    page = Document(runfiles.sealed_path(run, "run-report.html").read_text(encoding="utf-8"))
    assert len(page.root.all("script")) == 1 and not page.root.all("img")
    assert not any((e.attrs.get("href") or "").startswith("javascript:") for e in page.root.all())
    visible = [e.text for e in page.root.all() if e.tag not in {"script", "style"}]
    for needle in (*HOSTILE, HOSTILE[0] + HOSTILE[2]):
        assert any(needle in text for text in visible), needle


def _unvalidated_exposure(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target, records=()))  # no plugin record: nothing is validated against its schema
    exposure = json.loads(where(run, "exposure.json").read_text())
    exposure["links"] = [{}]
    where(run, "exposure.json").write_text(json.dumps(exposure), encoding="utf-8")
    return [str(target), "--run", run.run_id], runfiles.sealed_path(run, "run-report.html")


def test_malformed_unvalidated_input_degrades_one_section(tmp_path, monkeypatch):
    argv, out = _unvalidated_exposure(tmp_path)
    # The section renderers tolerate every single-field type error in exposure.json, so the input renders.
    assert cli.main(argv) == 0
    assert failures(out.read_text(encoding="utf-8")) == []
    # A renderer that does raise on such data is contained to its own section, end to end through main().

    def boom(ctx):
        raise KeyError("journey_id")

    sections = [(k, h, boom if k == "exposure" else f) for k, h, f in render_module.SECTIONS]
    monkeypatch.setattr(render_module, "SECTIONS", sections)
    assert cli.main(argv) == 0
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


def _fixed_ids(monkeypatch, tmp_path):
    """Every run gets the example id, so the rendered inputs table is the same bytes each time."""
    monkeypatch.setattr(runfiles, "_now", lambda: datetime(2026, 12, 6, 14, 15, 3, tzinfo=UTC))
    monkeypatch.setattr(runfiles.secrets, "token_hex", lambda n: "3fa9c1")
    other = tmp_path / "other-tmp"  # a second root, so the second run may reuse the id
    other.mkdir()
    return lambda: monkeypatch.setattr(tempfile, "tempdir", str(other))


def test_the_full_fixture_renders_to_the_pinned_bytes(tmp_path, monkeypatch):
    use_second_root = _fixed_ids(monkeypatch, tmp_path)
    first, run = render_in(tmp_path / "a", summaries=FULL / "summaries.json")
    assert run.run_id == runfiles.EXAMPLE_RUN_ID
    use_second_root()
    second = render(tmp_path / "b", summaries=FULL / "summaries.json")
    assert first == second
    digest = hashlib.sha256(first.encode("utf-8")).hexdigest()
    assert digest == PINNED_FULL_SHA256, digest


def _contract(run, name):
    path = where(run, name)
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


def _without_one_personas_cells(files):
    matrix = files["access-matrix.json"]
    quiet = matrix["cells"][0]["persona_id"]
    matrix["cells"] = [c for c in matrix["cells"] if c["persona_id"] != quiet]
    assert matrix["cells"]


def _render_matrix_without_cells(tmp_path):
    """The rendered page and the edited documents of a run whose first persona has no access-matrix cells."""
    documents = {}

    def edit(files):
        _without_one_personas_cells(files)
        documents.update(files)

    return Document(render_edited(tmp_path, edit, ["access-matrix.json", "personas.json"])), documents


def test_a_matrix_persona_with_no_cells_points_at_the_bare_cells_list(tmp_path):
    page, _ = _render_matrix_without_cells(tmp_path)
    (table,) = [t for t in page.root.all("table") if "matrix" in t.classes]
    controls = [d for d in table.all("details") if "raw" in d.classes]
    bare = [
        d for d in controls if next(p for p in d.all("p") if "raw-src" in p.classes).text.split(" · ")[1] == "/cells"
    ]
    assert len(bare) == 1  # the persona with no cells; every other control names its cell indexes
    assert json.loads(next(iter(bare[0].all("pre"))).text)["cells"] == []


def _without_records_shown_elsewhere(synthesis, has_control):
    """The whole-synthesis control's expected content; each record it leaves out must have a control of its own."""
    left = json.loads(json.dumps(synthesis))
    left.pop("package_graph", None)
    lists = [(left, "components", ""), (left["graph"], "edges", "/graph")]
    lists += [(entry, "conditions", f"/health/{i}") for i, entry in enumerate(left["health"])]
    lists += [(c, "dependencies", f"/inventory/categories/{n}") for n, c in left["inventory"]["categories"].items()]
    for holder, key, at in lists:
        for i in range(len(holder.pop(key, []))):
            assert has_control(f"{at}/{key}/{i}"), f"{at}/{key}/{i}"
    return left


def _check_raw_controls(page, document_of):
    """Check that every raw control shows what its pointer resolves to; returns (checked, derived, bare) counts;
    ``bare`` counts matrix controls whose pointer is ``/cells`` (a persona with no cells)."""
    pointer_form = re.compile(r"^(/([^/~]|~[01])*)*$")
    # The renderer marks the access matrix with `<table class="matrix">`; its controls are the ones inside it.
    matrix_tables = [t for t in page.root.all("table") if "matrix" in t.classes]
    assert len(matrix_tables) == 1
    matrix_controls = {id(d) for t in matrix_tables for d in t.all("details") if "raw" in d.classes}
    assert matrix_controls
    seen_matrix = checked = derived = bare = 0
    pointers = {
        next(p for p in d.all("p") if "raw-src" in p.classes).text
        for d in page.root.all("details")
        if "raw" in d.classes
    }
    pointers = {tuple(source.split(" · ")[:2]) for source in pointers}
    for control in (d for d in page.root.all("details") if "raw" in d.classes):
        source = next(p for p in control.all("p") if "raw-src" in p.classes).text
        parts = source.split(" · ")
        contract, pointer = parts[0], parts[1]
        note = parts[2] if len(parts) > 2 else None
        shown = json.loads(next(iter(control.all("pre"))).text)
        if contract == "summaries (accepted findings)":
            derived += 1
            continue
        document = document_of(contract)
        if id(control) in matrix_controls:
            assert contract.startswith("access-matrix") and MATRIX_POINTERS.fullmatch(pointer), source
            seen_matrix += 1
            if pointer == "/cells":
                bare += 1
                # a persona with no cells: the row shows none and the contract holds none for it
                assert shown["cells"] == [], source
                assert not [c for c in document["cells"] if c["persona_id"] == shown["persona_id"]], source
            else:
                for k, p in enumerate(pointer.split(", ")):
                    assert _resolve(document, p) == shown["cells"][k], source
        else:
            assert pointer_form.match(pointer), source
            value = _resolve(document, pointer)
            if note and note.startswith("dependencies omitted"):
                value = {k: v for k, v in value.items() if k != "dependencies"}
            elif note and note.startswith("components, dependencies, graph edges"):
                value = _without_records_shown_elsewhere(value, lambda at, c=contract: (c, at) in pointers)
            assert value == shown, source
        checked += 1
    assert seen_matrix == len(matrix_controls)
    return checked, derived, bare


def test_every_raw_control_points_at_its_record(tmp_path):
    text, run = render_in(tmp_path, summaries=FULL / "summaries.json")
    checked, derived, bare = _check_raw_controls(Document(text), lambda name: _contract(run, name))
    assert derived == 2
    assert bare == 0
    assert checked >= 90


def test_every_raw_control_points_at_its_record_when_a_persona_has_no_cells(tmp_path):
    page, documents = _render_matrix_without_cells(tmp_path)
    checked, derived, bare = _check_raw_controls(page, documents.__getitem__)
    assert derived == 0
    assert bare == 1
    assert checked >= 1
