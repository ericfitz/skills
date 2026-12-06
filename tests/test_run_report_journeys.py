"""Personas and access, the journey route map and cards, and gaps and disagreements."""

import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import FULL, PLUGINS, Document, copy_full, new_run, render, where

from runreport.layout import LABEL_MAX_PX, layered, track_path
from runreport.model import build_model
from runreport.render import render_report
from runreport.runinputs import load_run_bundle
from runreport.summaries import load_summaries

JSON_NAMES = [
    "journeys.json",
    "personas.json",
    "access-matrix.json",
    "scenarios.json",
    "docs.json",
    "exposure.json",
    "synthesis.exposure.json",
    "chaos-plan.json",
    "shop.arazzo.yaml",
]


def render_edited(tmp_path, edit, names=JSON_NAMES, summaries=None, validate=True):
    """Render fixtures after `edit(files)` changes the parsed JSON of the copied files in place."""
    target = tmp_path / "project"
    target.mkdir(parents=True)
    run = copy_full(new_run(target, records=PLUGINS if validate else ()), names)
    files = {n: json.loads(where(run, n).read_text()) for n in names if n.endswith(".json")}
    edit(files)
    for name, data in files.items():
        where(run, name).write_text(json.dumps(data), encoding="utf-8")
    model = build_model(load_run_bundle(run))
    return render_report(model, load_summaries(summaries, model))


def section(html, title):
    return Document(html).section(title)


def link_targets(element):
    return [a.attrs["href"] for a in element.all("a") if "href" in a.attrs]


def test_layered_layout_columns_and_rows():
    assert layered(["a", "b", "c"], [("b", "a"), ("c", "a")]) == {"a": (0, 0), "b": (1, 0), "c": (1, 1)}


def test_layered_ignores_cycle_closing_edge_and_unknown_names():
    placed = layered(["a", "b"], [("a", "b"), ("b", "a"), ("a", "zzz"), ("a", "a")])
    assert placed == {"a": (1, 0), "b": (0, 0)}


def test_route_map_survives_a_cycle(tmp_path):
    def edit(files):
        candidates = {c["id"]: c for c in files["journeys.json"]["candidates"]}
        candidates["J1"]["depends_on"] = ["J2", "J1"]

    html = render_edited(tmp_path, edit)
    svg = section(html, "Journeys").all("svg")[0]
    stations = [c for c in svg.all("circle") if "station" in c.classes]
    assert len(stations) == 3
    assert len(layered(["J1", "J2"], [("J1", "J2"), ("J2", "J1")])) == 2


def test_track_path_shapes():
    assert track_path((190, 40), (0, 40), True, col=190) == "M 0 40 C 95 40 95 40 190 40"
    assert track_path((95, 40), (95, 40), False, col=190) == "M 95 40 C 135 -10 55 -10 95 40"
    assert track_path((95, 40), (285, 40), False, col=190) == "M 285 40 C 285 0 95 0 95 40"
    assert track_path((190, 40), (0, 40), True, col=190) != track_path((190, 40), (0, 40), False, col=190)
    # Same column: out to the right of the lower station, up the gap, back in above the upper station's labels.
    assert track_path((95, 40), (95, 208), False, col=190) == (
        "M 95 208 C 148 208 201 208 201 200 L 201 48 C 201 40 148 40 95 40"
    )
    # A bowed forward or back track never coincides with the plain one.
    assert track_path((190, 40), (0, 40), True, col=190, bow=True) != track_path((190, 40), (0, 40), True, col=190)


def test_a_bowed_back_edge_across_columns_is_rejected():
    with pytest.raises(ValueError, match="bow"):
        track_path((95, 40), (285, 40), False, col=190, bow=True)


def _sample(d, steps=40):
    """Points along an 'M x y' path of C (cubic) and L (line) segments."""
    tokens = d.split()
    assert tokens[0] == "M"
    (x0, y0), i = (float(tokens[1]), float(tokens[2])), 3
    points = [(x0, y0)]
    while i < len(tokens):
        command = tokens[i]
        count = {"C": 6, "L": 2}[command]
        nums = [float(n) for n in tokens[i + 1 : i + 1 + count]]
        i += 1 + count
        if command == "L":
            nums = [x0, y0, nums[0], nums[1], nums[0], nums[1]]  # a line is a cubic with its controls on it
        x1, y1, x2, y2, x3, y3 = nums
        for k in range(1, steps + 1):
            t, u = k / steps, 1 - k / steps
            points.append(
                (
                    u**3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t**3 * x3,
                    u**3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t**3 * y3,
                )
            )
        x0, y0 = x3, y3
    return points


@pytest.mark.parametrize("col", [190, 200])
@pytest.mark.parametrize("rows", [2, 3, 5])
@pytest.mark.parametrize("needed_is_lower", [True, False])
@pytest.mark.parametrize("bow", [False, True])
def test_same_column_back_edge_clears_the_station_labels(col, rows, needed_is_lower, bow):
    x, top, pitch = 95, 40, 84
    ys = [top + i * pitch for i in range(rows)]
    upper, lower = (x, ys[0]), (x, ys[-1])
    source, needed = (upper, lower) if needed_is_lower else (lower, upper)
    d = track_path(source, needed, False, col=col, bow=bow)
    half_label = LABEL_MAX_PX / 2
    points = _sample(d)
    for y in ys:  # every station between the ends, both ends included; the label band runs below the station
        in_band = [px for px, py in points if y + 14 <= py <= y + 52]
        if y != ys[-1]:  # the track never reaches below its lower station, so that label band is not crossed
            assert in_band, "the track must pass the band"
        assert all(px - x >= half_label for px in in_band)
    assert max(px for px, _ in points) - x <= col  # it stays within the gap, not past the next column
    assert points[0] == (needed[0], needed[1]) and points[-1] == (source[0], source[1])


def test_route_map_stations_and_tracks(tmp_path):
    svg = section(render(tmp_path), "Journeys").all("svg")[0]
    assert svg.attrs["role"] == "group" and svg.attrs["aria-label"]
    stations = [c for c in svg.all("circle") if "station" in c.classes]
    assert len(stations) == 3
    links = [a for a in svg.all("a") if a.all("circle")]
    assert [a.attrs["href"] for a in links] == ["#journey-J1", "#journey-J2", "#journey-J4"]
    assert [a.attrs["aria-label"] for a in links] == [
        "J1 Create an order",
        "J2 Cancel an order",
        "J4 Settle shipped orders",
    ]
    for a in links:
        assert len(a.all("title")) == 1
        assert {next(iter(t.classes)) for t in a.all("text")} == {"id", "name"}
    tracks = [p for p in svg.all("path") if "track" in p.classes]
    assert len(tracks) == 2
    assert [t.classes & {"c0", "c1"} for t in tracks] == [{"c0"}, {"c1"}]
    assert not [t for t in tracks if "back" in t.classes]


@pytest.mark.parametrize("bad_name", [7, None, ["x"]])
def test_station_with_a_non_string_name_is_labeled_by_its_id(tmp_path, bad_name):
    def edit(files):
        next(c for c in files["journeys.json"]["candidates"] if c["id"] == "J2")["name"] = bad_name

    svg = section(render_edited(tmp_path, edit, validate=False), "Journeys").all("svg")[0]
    station = next(a for a in svg.all("a") if a.attrs.get("href") == "#journey-J2")
    assert station.attrs["aria-label"] == "J2"
    assert [t.text for t in station.all("title")] == ["J2"]
    assert [t.text for t in station.all("text")] == ["J2"] and not [
        t for t in station.all("text") if "name" in t.classes
    ]
    other = next(a for a in svg.all("a") if a.attrs.get("href") == "#journey-J1")
    assert [t for t in other.all("text") if "name" in t.classes]


def test_cycle_closing_tracks_are_dashed_and_bowed(tmp_path):
    def edit(files):
        next(c for c in files["journeys.json"]["candidates"] if c["id"] == "J1")["depends_on"] = ["J2"]

    body = section(render_edited(tmp_path / "a", edit), "Journeys")
    svg = body.all("svg")[0]
    tracks = [p for p in svg.all("path") if "track" in p.classes]
    assert len(tracks) == 3
    back = [t for t in tracks if "back" in t.classes]
    assert len(back) == 1
    centers = {a.attrs["aria-label"].split()[0]: c for a in svg.all("a") for c in a.all("circle")}
    point = {k: (int(c.attrs["cx"]), int(c.attrs["cy"])) for k, c in centers.items()}
    # The layout keeps J1 -> J2 (J1 comes first); J2 depending on J1 is the edge that closes the cycle.
    assert back[0].attrs["d"] == track_path(point["J2"], point["J1"], False, col=190)
    assert "closes a cycle" in body.all("div")[0].text
    plain = section(render(tmp_path / "b"), "Journeys")
    assert "closes a cycle" not in plain.text


def test_long_ids_and_names_are_clipped_with_the_full_text_kept(tmp_path):
    long_id, long_name = "J4-" + "x" * 40, "N" * 60

    def edit(files):
        data = files["journeys.json"]
        for c in data["candidates"]:
            if c["id"] == "J4":
                c["id"], c["name"] = long_id, long_name
        data["clusters"][1]["journey_ids"] = [long_id]

    svg = section(render_edited(tmp_path, edit, names=["journeys.json"]), "Journeys").all("svg")[0]
    link = next(a for a in svg.all("a") if long_id in a.attrs["aria-label"])
    ident = next(t for t in link.all("text") if "id" in t.classes)
    name = next(t for t in link.all("text") if "name" in t.classes)
    assert len(ident.text) == 22 and ident.text.endswith("\u2026")
    assert len(name.text) == 24 and name.text.endswith("\u2026")
    assert long_id in link.all("title")[0].text and long_name in link.all("title")[0].text
    assert long_id in link.attrs["aria-label"] and long_name in link.attrs["aria-label"]


def test_zero_kept_journeys_render_without_a_map(tmp_path):
    def none(files):
        files["journeys.json"]["candidates"] = []
        files["journeys.json"]["clusters"] = []

    def trimmed(files):
        for c in files["journeys.json"]["candidates"]:
            c["status"], c["trim_reason"] = "trimmed", "Cut for the test"

    for name, edit in (("a", none), ("b", trimmed)):
        page = Document(render_edited(tmp_path / name, edit, names=["journeys.json"]))
        body = page.section("Journeys")
        assert not body.all("svg") and "No journeys were kept" in body.text
        assert not [x for x in page.root.all() if "render-failure" in x.classes]
    rows = [r for r in body.all("tr") if r.attrs.get("id", "").startswith("journey-")]
    assert len(rows) == 4


def test_journey_cards_grouped_by_cluster_with_cross_links(tmp_path):
    page = Document(render(tmp_path))
    body = page.section("Journeys")
    assert page.by_id("cluster-C1") is not None and page.by_id("cluster-C2") is not None
    j2 = page.by_id("journey-J2")
    targets = link_targets(j2)
    assert "#persona-P1" in targets and "#cluster-C1" in targets
    assert "#scenario-S1" in targets
    assert "#workflow-J2-cancel-order" in targets and "#workflow-J2-cancel-failure" in targets
    assert "2 operations" in j2.text
    assert "#dependency-service.3a.postgres-primary" in link_targets(page.by_id("journey-J1"))
    assert [h.text for h in body.all("h3") if "id" in h.attrs] == ["Order lifecycle", "Settlement"]


def test_trimmed_candidates_listed_with_reason(tmp_path):
    page = Document(render(tmp_path))
    row = page.by_id("journey-J3")
    assert row.tag == "tr" and "Near-duplicate of J2" in row.text
    assert not [a for a in page.root.all("article") if a.attrs.get("id") == "journey-J3"]


def test_unclustered_kept_journey_and_no_clusters_key(tmp_path):
    def drop_one(files):
        files["journeys.json"]["clusters"][0]["journey_ids"] = ["J1"]

    page = Document(render_edited(tmp_path / "a", drop_one, names=["journeys.json"]))
    body = page.section("Journeys")
    headings = [h.text for h in body.all("h3")]
    assert "Unclustered" in headings
    assert page.by_id("journey-J2").tag == "article"

    def drop_clusters(files):
        del files["journeys.json"]["clusters"]

    page = Document(render_edited(tmp_path / "b", drop_clusters, names=["journeys.json"]))
    body = page.section("Journeys")
    assert "Unclustered" in [h.text for h in body.all("h3")]
    assert len([a for a in body.all("article") if "card" in a.classes]) == 3


def test_persona_cards_link_journeys_and_matrix_row(tmp_path):
    page = Document(render(tmp_path))
    card = page.by_id("persona-P1")
    targets = link_targets(card)
    assert "#journey-J1" in targets and "#journey-J2" in targets and "#matrix-P1" in targets
    assert "Customer" in card.text and "human" in card.text and "Cancel an order they placed" in card.text
    assert page.by_id("matrix-P1").tag == "tr"


def test_accepted_summaries_replace_narrative_and_attach_to_persona(tmp_path):
    summaries = json.loads((FULL / "summaries.json").read_text())
    summaries["personas"] = {"P1": {"text": "The shopper.", "cites": ["journey:J1"]}}
    path = tmp_path / "s.json"
    path.write_text(json.dumps(summaries), encoding="utf-8")
    page = Document(render(tmp_path / "out", summaries=path))
    blurb = next(p for p in page.by_id("persona-P1").all("p") if p.attrs.get("data-source") == "summary")
    assert "The shopper." in blurb.text and "#journey-J1" in link_targets(blurb)
    sources = {
        j: [p.attrs["data-source"] for p in page.by_id(f"journey-{j}").all("p") if "blurb" in p.classes]
        for j in ("J1", "J2")
    }
    assert sources == {"J1": ["summary"], "J2": ["summary"]}
    j4 = [p for p in page.by_id("journey-J4").all("p") if "blurb" in p.classes]
    assert "Runs nightly" in j4[0].text


def test_matrix_cells_and_conflict_flag(tmp_path):
    page = Document(render(tmp_path))
    row = page.by_id("matrix-P1")
    cells = row.all("td")
    assert len(cells) == 4
    assert "access-conditional" in cells[1].classes and "conflict" in cells[1].text
    assert "Only the customer who placed the order" in cells[1].text
    assert "access-allowed" in cells[0].classes and "conflict" not in cells[0].text


def test_unknown_cell_with_conflict_never_says_allowed(tmp_path):
    def edit(files):
        cell = next(
            c for c in files["access-matrix.json"]["cells"] if (c["persona_id"], c["journey_id"]) == ("P2", "J2")
        )
        cell["access"] = "unknown"
        cell["doc_code_conflict"] = {"docs_say": "allowed", "code_says": "allowed", "note": "inconsistent"}

    td = Document(render_edited(tmp_path, edit)).by_id("matrix-P2").all("td")[1]
    assert "access-unknown" in td.classes and "conflict" in td.text and "allowed" not in td.text


def test_out_of_enum_access_value_is_colored_as_other(tmp_path):
    # Without a schema (not validated) an out-of-enum value reaches the page; it must use the neutral class.
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target, records=()), JSON_NAMES)
    path = where(run, "access-matrix.json")
    data = json.loads(path.read_text())
    cell = next(c for c in data["cells"] if (c["persona_id"], c["journey_id"]) == ("P2", "J2"))
    cell["access"] = "partial"
    path.write_text(json.dumps(data), encoding="utf-8")
    model = build_model(load_run_bundle(run))
    html = render_report(model, load_summaries(None, model))
    td = Document(html).by_id("matrix-P2").all("td")[1]
    assert "access-other" in td.classes and "access-partial" not in td.classes


def test_matrix_missing_cell_and_missing_personas(tmp_path):
    def drop_cell(files):
        cells = files["access-matrix.json"]["cells"]
        cells[:] = [c for c in cells if (c["persona_id"], c["journey_id"]) != ("P1", "J1")]

    td = Document(render_edited(tmp_path / "a", drop_cell)).by_id("matrix-P1").all("td")[0]
    assert "no cell recorded" in td.text and "allowed" not in td.text and "access-unknown" in td.classes

    names = [n for n in JSON_NAMES if n != "personas.json"]
    # journeys.json carries no embedded personas, so the rows fall back to the persona ids in the cells.
    page = Document(render_edited(tmp_path / "b", lambda files: None, names=names))
    rows = [r.all("th")[0].text for r in page.section("Personas and access").all("tr") if r.attrs.get("id")]
    assert rows == ["P1", "P2", "P3", "P4"]


def test_findings_then_templated_conflicts(tmp_path):
    body = section(render(tmp_path, summaries=FULL / "summaries.json"), "Gaps and disagreements")
    findings = [a for a in body.all("article") if "finding" in a.classes]
    assert len(findings) == 2 and {"finding-drift", "finding-gap"} == {
        c for a in findings for c in a.classes if c.startswith("finding-")
    }
    conflicts = [a for a in body.all("article") if "conflict" in a.classes]
    assert len(conflicts) == 2
    assert "#requirement-R1" in link_targets(conflicts[0])
    assert "#persona-P1" in link_targets(conflicts[1]) and "#journey-J2" in link_targets(conflicts[1])


def test_unknown_finding_kind_is_other(tmp_path):
    summaries = json.loads((FULL / "summaries.json").read_text())
    summaries["findings"][0]["kind"] = "surprise"
    path = tmp_path / "s.json"
    path.write_text(json.dumps(summaries), encoding="utf-8")
    body = section(render(tmp_path / "out", summaries=path), "Gaps and disagreements")
    assert "finding-other" in {c for a in body.all("article") for c in a.classes}


def test_gaps_say_not_run_when_nothing_that_records_a_gap_was_supplied(tmp_path):
    body = section(render(tmp_path, names=["stack.json"]), "Gaps and disagreements")
    assert "No gaps were recorded" not in body.text
    for name in ("scenarios.json", "access-matrix.json", "summaries.json"):
        assert "Not run" in body.text and name in body.text


def test_no_gaps_recorded_when_a_recording_input_was_supplied(tmp_path):
    def edit(files):
        files["scenarios.json"]["doc_code_conflicts"] = []

    html = render_edited(tmp_path, edit, names=["journeys.json", "scenarios.json", "docs.json"])
    body = section(html, "Gaps and disagreements")
    assert "No gaps were recorded" in body.text and "Not run" not in body.text


def test_sections_say_not_run_without_inputs(tmp_path):
    page = Document(render(tmp_path, names=["stack.json"]))
    assert "Not run" in page.section("Personas and access").text
    assert "Not run" in page.section("Journeys").text


def test_no_duplicate_dom_ids(tmp_path):
    ids = Document(render(tmp_path, summaries=FULL / "summaries.json")).ids()
    assert len(ids) == len(set(ids))


def test_every_card_and_row_has_a_closed_raw_control(tmp_path):
    page = Document(render(tmp_path, summaries=FULL / "summaries.json"))

    def closed_raw(element):
        raws = [d for d in element.all("details") if "raw" in d.classes]
        return bool(raws) and all("open" not in d.attrs for d in raws)

    assert closed_raw(page.by_id("persona-P1"))
    assert closed_raw(page.by_id("journey-J1"))
    assert closed_raw(page.by_id("journey-J3"))
    body = page.section("Gaps and disagreements")
    for article in body.all("article"):
        assert closed_raw(article)


def test_hostile_values_are_escaped(tmp_path):
    hostile = "<script>alert(1)</script>"

    def edit(files):
        files["personas.json"]["personas"][0]["name"] = hostile
        files["journeys.json"]["candidates"][0]["name"] = hostile

    html = render_edited(tmp_path, edit)
    assert html.count(hostile) == 0 and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_narrative_used_without_summaries(tmp_path):
    page = Document(render(tmp_path))
    blurb = next(p for p in page.by_id("journey-J2").all("p") if "blurb" in p.classes)
    assert blurb.attrs["data-source"] == "narrative" and "cancels an order they placed" in blurb.text


def test_every_matrix_row_has_a_closed_raw_control_with_cell_evidence(tmp_path):
    page = Document(render(tmp_path))
    for pid in ("P1", "P2", "P3", "P4"):
        row = page.by_id(f"matrix-{pid}")
        raws = [d for d in row.all("details") if "raw" in d.classes]
        assert len(raws) == 1 and "open" not in raws[0].attrs
        assert "access-matrix.json" in raws[0].text
        src = next(p for p in raws[0].all("p") if "raw-src" in p.classes).text
        assert re.fullmatch(r"access-matrix\.json · /cells/\d+(, /cells/\d+)*", src)
    assert "internal/authz/policy.go:34" in page.by_id("matrix-P1").text
    cells = page.by_id("matrix-P1").all("td")[:3]
    assert all("Raw data" not in td.text for td in cells)
