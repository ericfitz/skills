"""Stack, dependencies, exposure, test-plan and Arazzo sections."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import Document, copy_full, pairs, render

from runreport.inputs import InputSpec, load_bundle
from runreport.layout import LABEL_MAX_PX
from runreport.model import anchor, build_model
from runreport.render import SECTIONS, render_report
from runreport.summaries import SECTION_KEYS, load_summaries

NAMES = [
    "stack.json",
    "topology.json",
    "docs.json",
    "journeys.json",
    "synthesis.exposure.json",
    "exposure.json",
    "resilience.json",
    "scenarios.json",
    "chaos-plan.json",
    "shop.arazzo.yaml",
]


def render_edited(tmp_path, edit, names=NAMES, openapi="openapi.json"):
    copy_full(tmp_path, names)
    files = {n: json.loads((tmp_path / n).read_text()) for n in names if n.endswith(".json")}
    edit(files)
    for name, data in files.items():
        (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")
    if openapi:
        copy_full(tmp_path, [openapi])
    bundle = load_bundle(
        [InputSpec(p, None) for p, _ in pairs(tmp_path, names)], tmp_path / openapi if openapi else None
    )
    model = build_model(bundle)
    return render_report(model, load_summaries(None, model))


def within(element, identifier):
    return any(child.attrs.get("id") == identifier for child in [element, *element.all()])


def rows_of(element):
    return list(element.all("tr"))


def test_all_nine_sections_registered_in_order():
    assert [k for k, _, _ in SECTIONS] == list(SECTION_KEYS[1:])


def test_stack_and_topology_values_from_the_fixture(tmp_path):
    text = Document(render(tmp_path)).section("Stack and topology").text
    for value in ("go", "87.5", "go build ./...", "go1.22", "api", "HTTP service", "db", "migrations"):
        assert value in text
    assert "environment variables" in text and "service-with-dependencies" in text and "stripe" in text


def test_null_and_absent_fields_read_differently(tmp_path):
    def edit(files):
        files["docs.json"]["requirements"][0].pop("actors")
        files["docs.json"]["requirements"][0]["acceptance_criteria"] = []
        files["docs.json"]["requirements"][1]["actors"] = []
        files["stack.json"].pop("runtimes")

    body = Document(render_edited(tmp_path, edit)).section("Stack and topology")
    r1, r2 = (next(tr for tr in body.all("tr") if tr.attrs.get("id") == anchor("requirement", r)) for r in ("R1", "R2"))
    assert "not supplied" in r1.text and "none recorded" in r2.text
    assert "no value recorded" in r2.text and "no value recorded" not in r1.text
    assert "Runtimes: not supplied" in body.text


def test_null_never_reads_as_json_in_the_page(tmp_path):
    page = Document(render(tmp_path))
    assert "null (recorded)" not in page.root.text
    assert not [td for td in page.root.all("td") if td.text.strip() == "None"]
    health = [tr for tr in page.root.all("tr") if "upstream_health" in tr.text]
    assert health and any("no declaration found" in tr.text for tr in health)


def test_anchored_rows_in_closed_details_can_be_revealed(tmp_path):
    page = Document(render(tmp_path))

    def drawers_above(target):
        found, stack = [], [(page.root, [])]
        while stack:
            node, above = stack.pop()
            if node is target:
                found = above
                break
            for child in node.children:
                if hasattr(child, "children"):
                    stack.append((child, [*above, node] if node.tag == "details" else above))
        return found

    anchored = [e for e in page.root.all() if e.attrs.get("id", "").startswith("dependency-")]
    wrapped = [drawers_above(e) for e in anchored]
    assert any(wrapped)
    for drawers in wrapped:
        assert all("raw" not in d.classes and "open" not in d.attrs for d in drawers)
    for raw in (d for d in page.root.all("details") if "raw" in d.classes):
        assert not [e for e in raw.all() if "id" in e.attrs]


def test_requirement_rows_are_anchored_inside_stack_section(tmp_path):
    page = Document(render(tmp_path))
    row = page.by_id(anchor("requirement", "R1"))
    assert row is not None and within(page.by_id("stack"), anchor("requirement", "R1"))
    assert "must" in row.text and "normative" in row.text and "cancel an order" in row.text


def test_unavailable_deferred_and_open_questions_listed(tmp_path):
    text = Document(render(tmp_path)).section("Stack and topology").text
    assert "Confluence space ORDERS" in text and "docs/api/orders.md" in text and "exactly 24 hours" in text


def test_blocks_say_not_run_independently(tmp_path):
    body = Document(render_edited(tmp_path, lambda f: None, names=["stack.json"], openapi=None)).section(
        "Stack and topology"
    )
    assert body.text.count("Not run") == 2 and "stack.json" not in body.text.split("Not run")[1][:40]


def test_dependency_rows_are_anchored_and_details_closed(tmp_path):
    page = Document(render(tmp_path))
    body = page.section("Dependencies and health")
    ids = [i for i in page.ids() if i.startswith("dependency-")]
    assert len(ids) == 7 and "dependency-component.3a.api" in ids
    assert all(within(body, i) for i in ids)
    assert all("open" not in d.attrs for d in body.all("details"))
    assert len([d for d in body.all("details") if "raw" not in d.classes]) >= 4


def test_graph_omits_packages_and_states_their_count(tmp_path):
    body = Document(render(tmp_path)).section("Dependencies and health")
    svg = body.all("svg")[0]
    assert "package:" not in svg.text and "service:postgres-primary" in svg.text
    assert "4 packages" in body.text
    edges = next(d for d in body.all("details") if "All edges" in d.text)
    assert len(rows_of(edges)) == 1 + 8


def test_health_conditions_and_cycles_listed(tmp_path):
    body = Document(render(tmp_path)).section("Dependencies and health")
    assert "package:a-1.0.0 → package:b-2.0.0" in body.text
    assert "upstream_health" in body.text and "timeout: 5s" in body.text
    health = next(tr for tr in body.all("tr") if len(tr.all("td")) == 6 and "timeout: 5s" in tr.all("td")[3].text)
    assert "internal/db/pool.go:44" not in "".join(td.text for td in health.all("td")[:-1])
    raw = next(d for d in health.all("details") if "raw" in d.classes)
    assert "internal/db/pool.go:44" in [li.text for li in raw.all("li")]
    hrefs = [a.attrs["href"] for a in body.all("a")]
    assert "#dependency-network.3a.postgres-5432" in hrefs


def test_large_inventory_renders_every_row(tmp_path):
    def edit(files):
        deps = files["synthesis.exposure.json"]["inventory"]["categories"]["package"]["dependencies"]
        template = deps[0]
        deps.extend({**template, "id": f"package:bulk-{n}", "name": f"bulk-{n}"} for n in range(3000))

    page = Document(render_edited(tmp_path, edit))
    assert len([i for i in page.ids() if i.startswith("dependency-package.3a.bulk-")]) == 3000
    assert "could not be rendered" not in page.root.text
    assert "3004 packages" in page.section("Dependencies and health").text


def test_exposure_wording_never_reads_as_safe(tmp_path):
    body = Document(render(tmp_path)).section("Exposure and resilience")
    j4 = next(h for h in body.all("h4") if "J4" in h.text)
    table = next(s for s in _following(body, j4) if s.tag == "div" and "scroll" in s.classes)
    assert "not reached (not proof of absence)" in table.text
    assert "safe" not in body.text.lower()
    assert "reachable" in body.text and "unresolved" in body.text
    assert "links: total 3" in body.text


def _following(parent, element):
    siblings = parent.all()
    return siblings[siblings.index(element) + 1 :]


def test_resilience_findings_grouped_by_status(tmp_path):
    body = Document(render(tmp_path)).section("Exposure and resilience")
    headings = [h.text for h in body.all("h4") if "(" in h.text]
    assert [h.split(" (")[0] for h in headings] == ["gap", "partial", "covered"]
    assert any("network:postgres-5432/unreachable" in tr.text for tr in body.all("tr"))


def test_scenarios_grouped_by_journey_with_cross_cutting(tmp_path):
    page = Document(render(tmp_path))
    body = page.section("Test plans")
    headings = list(body.all("h4"))
    texts = [h.text for h in headings]
    assert any(t.startswith("J2") for t in texts) and "Cross-cutting" in texts
    assert "Real: api, postgres" in body.text and "Stubbed: stripe" in body.text
    s1 = page.by_id(anchor("scenario", "S1"))
    assert "#requirement-R1" in [a.attrs["href"] for a in s1.all("a")]
    j2 = next(h for h in headings if h.text.startswith("J2"))
    assert "#journey-J2" in [a.attrs["href"] for a in j2.all("a")]
    after = _following(body, next(h for h in headings if h.text == "Cross-cutting"))
    assert any(tr.attrs.get("id") == "scenario-S2" for tr in after)
    assert page.by_id("scenario-S2") is not None


def test_coverage_gaps_sorted_by_priority(tmp_path):
    body = Document(render(tmp_path)).section("Test plans")
    ids = [tr.all("td")[0].text for tr in body.all("tr") if tr.all("td") and tr.all("td")[0].text in {"R2", "J4"}]
    assert ids == ["R2", "J4"]
    gap = next(tr for tr in body.all("tr") if tr.all("td") and tr.all("td")[0].text == "R2")
    assert gap.all("a")[0].attrs["href"] == "#requirement-R2"


def test_chaos_rows_link_dependency_and_journeys(tmp_path):
    page = Document(render(tmp_path))
    chaos = json.loads((REPO / "tests/fixtures/run_report/full/chaos-plan.json").read_text())["scenarios"]
    first = chaos[0]
    row = page.by_id(anchor("chaos", first["id"]))
    assert row.tag == "tr" and first["failure_mode"] in row.text
    assert str(first["priority"]["rank"]) in row.text and first["priority"]["criticality"] in row.text
    with_journeys = next(s for s in chaos if s["exposed_journeys"])
    cells = page.by_id(anchor("chaos", with_journeys["id"]))
    hrefs = [a.attrs["href"] for a in cells.all("a")]
    assert f"#journey-{with_journeys['exposed_journeys'][0]['journey_id']}" in hrefs
    assert f"#dependency-{with_journeys['dependency_id'].replace(':', '.3a.')}" in hrefs


def test_plans_blocks_degrade_independently(tmp_path):
    body = Document(
        render_edited(tmp_path / "a", lambda f: None, names=[n for n in NAMES if n != "chaos-plan.json"])
    ).section("Test plans")
    assert "Not run: chaos-plan.json" in body.text and "Cross-cutting" in body.text
    body = Document(
        render_edited(tmp_path / "b", lambda f: None, names=[n for n in NAMES if n != "scenarios.json"])
    ).section("Test plans")
    assert "Not run: scenarios.json" in body.text and "Chaos scenarios" in body.text
    assert "Not run: chaos-plan.json" not in body.text


def test_arazzo_table_kinds_links_and_unknown_steps(tmp_path):
    page = Document(render(tmp_path))
    body = page.section("Arazzo workflows")
    rows = [tr for tr in body.all("tr") if tr.attrs.get("id", "").startswith("workflow-")]
    assert len(rows) == 4
    failure = page.by_id("workflow-J2-cancel-failure")
    assert "failure path" in failure.text and "#journey-J2" in [a.attrs["href"] for a in failure.all("a")]
    assert "happy path" in page.by_id("workflow-J1").text
    assert "unlinked" in page.by_id("workflow-health-probe").text
    assert "#workflow-J1" in [a.attrs["href"] for a in page.by_id("workflow-J2-cancel-order").all("a")]
    lacks = body.text.split("Steps naming an operation the spec lacks")[1]
    assert "getHealthz" in lacks


def test_arazzo_without_spec(tmp_path):
    body = Document(render_edited(tmp_path, lambda f: None, openapi=None)).section("Arazzo workflows")
    assert "OpenAPI spec not supplied" in body.text


def test_sections_say_not_run_without_inputs(tmp_path):
    page = Document(render_edited(tmp_path, lambda f: None, names=["journeys.json"], openapi=None))
    for title in ("Dependencies and health", "Test plans", "Arazzo workflows"):
        assert "Not run" in page.section(title).text


def test_every_row_has_a_closed_raw_control(tmp_path):
    page = Document(render(tmp_path))
    for title in (
        "Stack and topology",
        "Dependencies and health",
        "Exposure and resilience",
        "Test plans",
        "Arazzo workflows",
    ):
        body = page.section(title)
        for tr in body.all("tr"):
            if tr.all("td"):
                controls = [d for d in tr.all("details") if "raw" in d.classes]
                assert len(controls) == 1 and "open" not in controls[0].attrs, (title, tr.text[:60])
        assert all("open" not in d.attrs for d in body.all("details"))


def test_no_duplicate_ids_and_all_dependency_hrefs_resolve(tmp_path):
    page = Document(render(tmp_path))
    ids = page.ids()
    assert len(ids) == len(set(ids))
    wanted = ("dependency-", "scenario-", "workflow-", "chaos-", "requirement-")
    missing = [
        a.attrs["href"]
        for a in page.root.all("a")
        if a.attrs.get("href", "").startswith(tuple("#" + w for w in wanted)) and a.attrs["href"][1:] not in set(ids)
    ]
    assert missing == []


def test_stack_raw_control_uses_whole_document_pointer(tmp_path):
    body = Document(render(tmp_path)).section("Stack and topology")
    sources = [p.text for p in body.all("p") if "raw-src" in p.classes]
    assert "stack.json · " in sources and "stack.json · /" not in sources


def test_arazzo_table_flags_duplicate_ids_and_unnamed_operations(tmp_path):
    import copy

    import yaml

    copy_full(tmp_path, [*NAMES, "openapi.json"])
    path = tmp_path / "shop.arazzo.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["workflows"].append(copy.deepcopy(doc["workflows"][0]))
    doc["workflows"][3]["steps"] += [{"stepId": "bare"}, {"stepId": "sub", "workflowId": "J1"}]
    path.write_text(yaml.safe_dump(doc))
    bundle = load_bundle([InputSpec(p, None) for p, _ in pairs(tmp_path, NAMES)], tmp_path / "openapi.json")
    model = build_model(bundle)
    page = Document(render_report(model, load_summaries(None, model)))
    section = page.section("Arazzo workflows")
    flagged = [r for r in rows_of(section) if "duplicate id" in r.text]
    assert len(flagged) == 1 and "id" not in flagged[0].attrs
    heading = next(i for i, x in enumerate(section.all()) if x.tag == "h3" and "Steps naming an operation" in x.text)
    after = section.all()[heading:]
    items = next(x for x in after if x.tag == "ul").all("li")
    assert items, "the unknown-steps list is empty"
    steps = [code.text for li in items for code in li.all("code")]
    assert "bare" in steps and "sub" not in steps
    assert any("names no operation" in li.text for li in items)


def _graph_svg(html):
    return Document(html).section("Dependencies and health").all("svg")[0]


def test_dependency_graph_draws_each_node_and_edge_once(tmp_path):
    def edit(files):
        data = files["synthesis.exposure.json"]
        data["components"].append({"id": "service:postgres-primary", "name": "PG again", "role": "x"})
        data["graph"]["edges"].append(dict(data["graph"]["edges"][0]))

    svg = _graph_svg(render_edited(tmp_path, edit))
    assert len([c for c in svg.all("circle") if "station" in c.classes]) == 3
    assert len([p for p in svg.all("path") if "track" in p.classes]) == 3


def test_dependency_graph_marks_depends_on_cycles_only(tmp_path):
    sentence = "A dashed line is a dependency that closes a cycle."
    html = render_edited(tmp_path / "a", lambda f: None)
    svg = _graph_svg(html)
    assert svg.attrs["role"] == "group"
    assert all(a.all("title") for a in svg.all("a"))
    # relates_to edges are never dependencies: no back track and no cycle sentence on the full fixture.
    assert not [p for p in svg.all("path") if "back" in p.classes]
    assert sentence not in Document(html).section("Dependencies and health").text

    def close_cycle(files):
        edges = files["synthesis.exposure.json"]["graph"]["edges"]
        edges.append(
            {"from": "service:postgres-primary", "to": "component:api", "kind": "depends_on", "lifecycle": "run"}
        )

    html = render_edited(tmp_path / "b", close_cycle)
    tracks = [p for p in _graph_svg(html).all("path") if "track" in p.classes]
    assert len([t for t in tracks if "back" in t.classes]) == 1
    assert sentence in Document(html).section("Dependencies and health").text


def test_dependency_graph_draws_each_relates_to_pair_once(tmp_path):
    sentence = "A dotted line joins two records that describe the same thing."
    html = render_edited(tmp_path, lambda f: None)
    tracks = [p for p in _graph_svg(html).all("path") if "track" in p.classes]
    relates = [t for t in tracks if "relates" in t.classes]
    # network<->service is recorded in both directions; service->api is a second pair.
    assert len(relates) == 2
    assert not [t for t in relates if "back" in t.classes]
    assert len(tracks) == 3
    assert sentence in Document(html).section("Dependencies and health").text

    def one_edge(files):
        files["synthesis.exposure.json"]["graph"]["edges"] = files["synthesis.exposure.json"]["graph"]["edges"][:1]

    html = render_edited(tmp_path / "b", one_edge)
    assert sentence not in Document(html).section("Dependencies and health").text


def test_dependency_graph_labels_are_clipped(tmp_path):
    long_id = "network:" + "n" * 40

    def edit(files):
        files["synthesis.exposure.json"]["inventory"]["categories"]["network"]["dependencies"][0]["id"] = long_id

    svg = _graph_svg(render_edited(tmp_path, edit))
    link = next(a for a in svg.all("a") if long_id in a.all("title")[0].text)
    text = link.all("text")[0].text
    assert len(text) == 26 and text.endswith("\u2026")


def _endpoints(d):
    nums = [float(n) for n in d.replace("M", " ").replace("C", " ").replace("L", " ").split()]
    return (nums[0], nums[1]), (nums[-2], nums[-1])


def test_relates_to_over_a_depends_on_pair_is_bowed_off_the_solid_track(tmp_path):
    html = render_edited(tmp_path, lambda f: None)
    tracks = [p for p in _graph_svg(html).all("path") if "track" in p.classes]
    solid = [t for t in tracks if "relates" not in t.classes]
    relates = [t for t in tracks if "relates" in t.classes]
    assert len(solid) == 1 and len(relates) == 2  # component:api depends on service:postgres-primary
    doubled = [t for t in relates if set(_endpoints(t.attrs["d"])) == set(_endpoints(solid[0].attrs["d"]))]
    assert len(doubled) == 1
    assert doubled[0].attrs["d"] != solid[0].attrs["d"]
    assert len({t.attrs["d"] for t in tracks}) == 3
    assert "A dotted line joins two records" in Document(html).section("Dependencies and health").text


def _bezier_points(d, steps=200):
    """Points along one cubic-only SVG path ('M x y C ...')."""
    nums = [float(n) for n in d.replace("M", " ").replace("C", " ").split()]
    p0, ctrl = nums[:2], nums[2:]
    points = []
    for i in range(0, len(ctrl), 6):
        p1, p2, p3 = ctrl[i : i + 2], ctrl[i + 2 : i + 4], ctrl[i + 4 : i + 6]
        for k in range(steps + 1):
            t, u = k / steps, 1 - k / steps
            points.append(
                tuple(
                    u**3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t**3 * f
                    for a, b, c, f in zip(p0, p1, p2, p3, strict=True)
                )
            )
        p0 = p3
    return points


def test_relates_to_over_a_cycle_closing_pair_bows_to_the_opposite_side_of_the_dashed_arc(tmp_path):
    def close_cycle(files):
        edges = files["synthesis.exposure.json"]["graph"]["edges"]
        edges.append(
            {"from": "service:postgres-primary", "to": "component:api", "kind": "depends_on", "lifecycle": "run"}
        )

    tracks = [p for p in _graph_svg(render_edited(tmp_path, close_cycle)).all("path") if "track" in p.classes]
    (back,) = [t for t in tracks if "back" in t.classes]
    ends = set(_endpoints(back.attrs["d"]))
    (dotted,) = [t for t in tracks if "relates" in t.classes and set(_endpoints(t.attrs["d"])) == ends]
    baseline = _endpoints(back.attrs["d"])[0][1]
    arc = _bezier_points(back.attrs["d"])
    track = _bezier_points(dotted.attrs["d"])
    middle = track[len(track) // 2][1] - baseline
    assert middle * (arc[len(arc) // 2][1] - baseline) < 0  # opposite sides of the row
    inner = track[int(len(track) * 0.3) : int(len(track) * 0.7) + 1]  # clear of the shared end stations
    clearance = min(((x - ax) ** 2 + (y - ay) ** 2) ** 0.5 for x, y in inner for ax, ay in arc)
    assert clearance >= 20, clearance


def test_every_station_label_fits_inside_the_viewbox_in_the_first_and_last_column(tmp_path):
    long_id = "network:" + "n" * 40

    def edit(files):
        files["synthesis.exposure.json"]["inventory"]["categories"]["network"]["dependencies"][0]["id"] = long_id

    svg = _graph_svg(render_edited(tmp_path, edit))
    width = float(svg.attrs["viewbox"].split()[2])
    centers = [float(c.attrs["cx"]) for c in svg.all("circle") if "station" in c.classes]
    assert len(set(centers)) >= 2  # the first and the last column both hold a station
    half = LABEL_MAX_PX / 2
    assert min(centers) - half >= 0 and max(centers) + half <= width, (min(centers), max(centers), width)


@pytest.mark.parametrize("kind", ["calls", 7, None])
def test_an_edge_with_an_unknown_kind_is_diagnosed_listed_and_not_drawn(tmp_path, kind):
    def edit(files):
        graph = files["synthesis.exposure.json"]["graph"]
        edge = {"from": "network:postgres-5432", "to": "component:api", "lifecycle": "run"}
        if kind is not None:
            edge["kind"] = kind
        graph["edges"].append(edge)

    base = render_edited(tmp_path / "a", lambda f: None)
    html = render_edited(tmp_path / "b", edit)
    count = lambda h: len([p for p in _graph_svg(h).all("path") if "track" in p.classes])  # noqa: E731
    assert count(html) == count(base)
    text = Document(html).root.text
    assert f"synthesis.exposure.json:$.graph.edges[8].kind: unknown edge kind {kind!r}; edge not drawn" in text
    assert "All edges (9)" in Document(html).section("Dependencies and health").text
    assert "unknown edge kind" not in Document(base).root.text


def _path_xs(d):
    return [float(n) for n in d.replace("M", " ").replace("C", " ").replace("L", " ").split()][0::2]


def test_every_track_fits_inside_the_viewbox_when_all_stations_share_a_column(tmp_path):
    def edit(files):
        edges = files["synthesis.exposure.json"]["graph"]["edges"]
        edges[:] = [ed for ed in edges if ed["kind"] == "relates_to"]

    svg = _graph_svg(render_edited(tmp_path, edit))
    width = float(svg.attrs["viewbox"].split()[2])
    xs = [x for p in svg.all("path") if "track" in p.classes for x in _path_xs(p.attrs["d"])]
    assert len(svg.all("path")) == 2 and max(xs) > 80 + 100  # the same-column runs leave the station column
    assert max(xs) <= width and min(xs) >= 0


def test_diagnostic_names_the_synthesis_file_the_report_reads(tmp_path):
    from run_report_fixtures import FULL

    (tmp_path / "synthesis.json").write_text((FULL / "synthesis.exposure.json").read_text())
    (tmp_path / "synthesis.exposure.json").write_text((FULL / "synthesis.exposure.json").read_text())
    bundle = load_bundle([InputSpec(tmp_path / n, None) for n in ("synthesis.json", "synthesis.exposure.json")], None)
    bundle.inputs["synthesis-exposure"].data = []  # as if that file did not hold an object
    bundle.synthesis()["graph"]["edges"][0]["kind"] = "calls"
    model = build_model(bundle)
    assert [m for m in model.diagnostics if "unknown edge kind" in m] == [
        "synthesis.json:$.graph.edges[0].kind: unknown edge kind 'calls'; edge not drawn"
    ]


def test_an_unknown_coverage_gap_axis_is_diagnosed_and_still_listed(tmp_path):
    def edit(files):
        files["scenarios.json"]["coverage_gaps"][0]["axis"] = "persona"

    html = render_edited(tmp_path, edit)
    assert "scenarios.json:$.coverage_gaps[0].axis: unknown axis 'persona'" in Document(html).root.text
    assert "persona" in Document(html).section("Test plans").text
    gap_row = next(
        tr
        for tr in Document(html).section("Test plans").all("tr")
        if len(tr.all("td")) > 1 and tr.all("td")[1].text == "persona"
    )
    id_cell = gap_row.all("td")[0]
    assert id_cell.text == "J4" and not id_cell.all("a")  # the id stays plain text: nothing to link to
