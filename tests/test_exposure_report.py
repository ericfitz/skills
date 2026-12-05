"""The exposure HTML report: banner, links, evidence, inertness of hostile text, and the CLI."""

import base64
import copy
import hashlib
import importlib
import json
import re
import sys
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import Mock

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))
EXAMPLE = SCRIPTS.parent / "references" / "contracts" / "examples" / "exposure.example.json"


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


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.stack = [self.root]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs)
        self.stack[-1].children.append(element)
        if tag not in {"meta", "link", "br", "hr", "input", "img", "wbr"}:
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

    def sections(self):
        return self.root.all("section")


@pytest.fixture
def data():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def render(doc, title=None):
    try:
        module = importlib.import_module("reportlib.exposure")
    except ModuleNotFoundError:
        pytest.fail("render_exposure is not implemented")
    return module.render_exposure(doc, title)


def test_candidate_banner(data):
    data["journey_source"] = "candidate"
    text = Document(render(data)).section("summary").text
    assert "unconfirmed candidates" in text
    assert "treat every link as provisional" in text
    assert "confirmed by a person" not in text


def test_confirmed_banner(data):
    text = Document(render(data)).section("summary").text
    assert "Journeys were confirmed by a person (docs/journeys.md)" in text
    assert "unconfirmed candidates" not in text


def test_unknown_journey_source_is_rejected(data):
    data["journey_source"] = "guessed"
    with pytest.raises(ValueError, match="journey_source"):
        render(data)


@pytest.mark.parametrize("field", ["status", "review"])
def test_unknown_link_enum_is_rejected(data, field):
    data["links"][0][field] = "bogus"
    with pytest.raises(ValueError, match=field):
        render(data)


def test_unknown_outcome_and_criticality_are_rejected(data):
    data["links"][0]["evidence"][0]["outcome"] = "bogus"
    with pytest.raises(ValueError, match="outcome"):
        render(data)
    data["links"][0]["evidence"][0]["outcome"] = "path"
    data["journeys"][0]["business_criticality"] = "bogus"
    with pytest.raises(ValueError, match="business_criticality"):
        render(data)


def test_not_reached_is_stated_as_not_proof(data):
    text = Document(render(data)).section("summary").text
    assert "no path found" in text.lower()
    assert "not proof" in text.lower()
    assert "not exposed" not in text.lower()
    assert "an end could not be found in the code graph" in text


def test_unresolved_links_are_listed_as_possibly_exposed(data):
    text = Document(render(data)).section("summary").text
    assert "possibly exposed" in text
    assert "J2" in text and "service:postgres-primary" in text
    assert "entry_point" in text
    assert "The journey's entry point did not resolve to a graph node." in text
    assert "2 not_reached links" in text


def test_every_link_is_rendered_with_its_status_and_review(data):
    document = Document(render(data))
    j1 = document.section("journey-1")
    texts = {tr.all("td")[0].text: [c.text for c in tr.all("td")] for tr in j1.all("tbody")[0].all("tr")}
    assert "Reachable" in texts["service:postgres-primary"][1]
    assert "Not reviewed" in texts["service:postgres-primary"][2]
    assert "Not reached" in texts["package:pgx-v5-5.5.0"][1] and "no path found" in texts["package:pgx-v5-5.5.0"][1]
    assert "Uncorroborated" in texts["package:pgx-v5-5.5.0"][2]
    assert "Corroborated" in texts["package:puddle-v2-2.2.1"][2]
    assert "Uncorroborated" not in texts["package:puddle-v2-2.2.1"][2]
    j2 = document.section("journey-2")
    row = [c.text for c in j2.all("tbody")[0].all("tr")[0].all("td")]
    assert "Unresolved" in row[1] and "Not reviewed" in row[2]


def test_path_evidence_sits_in_a_details_element(data):
    document = Document(render(data))
    j1 = document.section("journey-1")
    details = j1.all("details")
    assert len(details) == 3
    first = details[0].text
    for needle in (
        "internal/db/pool.go:41",
        "internal_db_pool_go_newpool",
        "CreateOrder() --calls--> Store.Save() --calls--> NewPool()",
        "EXTRACTED",
    ):
        assert needle in first
    second = details[1].text
    assert "CreateOrder() --uses--> Store (interface) --implements--> PgStore.Save()" in second
    assert (
        "app wiring in internal/orders/store.go:12 hands the pool to the store through an interface, so a route from CreateOrder() exists that the call graph does not follow."
        in second
    )
    unresolved = document.section("journey-2").all("details")[0].text
    assert "entry_point" in unresolved and "The journey's entry point did not resolve" in unresolved


def test_statistics_are_rendered_without_excluding_anything(data):
    data["statistics"]["sites"]["skipped_non_code"] = 7
    text = Document(render(data)).section("summary").text
    assert "7 skipped as non-code" in text
    metrics = {
        m.all("span")[0].text: m.all("strong")[0].text
        for m in Document(render(data)).section("summary").all("div")
        if m.attrs.get("class") == "metric"
    }
    assert metrics["Reachable links"] == "1"
    assert metrics["Not reached links"] == "2"
    assert metrics["Unresolved links"] == "1"
    assert metrics["Total links"] == "4"
    assert metrics["Journeys resolved"] == "1"
    assert metrics["Journeys unresolved"] == "1"


@pytest.mark.parametrize(
    ("count", "phrase"),
    [(0, "0 not_reached links"), (1, "1 not_reached link"), (2, "2 not_reached links"), (11, "11 not_reached links")],
)
def test_not_reached_count_is_pluralized(data, count, phrase):
    template = next(link for link in data["links"] if link["status"] == "not_reached")
    data["links"] = [link for link in data["links"] if link["status"] != "not_reached"]
    for i in range(count):
        link = copy.deepcopy(template)
        link["dependency_id"] = f"service:extra-{i}"
        data["links"].append(link)
    text = Document(render(data)).section("summary").text
    assert phrase in text
    assert re.search(r"\b1 not_reached links\b", text) is None


def test_journeys_are_ordered_by_criticality_then_id(data):
    base = data["journeys"][0]
    extra = []
    for jid, crit in (("J9", "low"), ("J5", "high"), ("J3", "critical"), ("J10", "critical")):
        journey = copy.deepcopy(base)
        journey.update(id=jid, business_criticality=crit, name=f"name-{jid}")
        extra.append(journey)
    data["journeys"] = data["journeys"] + extra
    document = Document(render(data))
    headings = [s.all("h2")[0].text for s in document.sections() if s.attrs["id"].startswith("journey-")]
    ids = [h.split()[0] for h in headings]
    assert ids == ["J1", "J10", "J3", "J2", "J5", "J9"]


def test_unresolved_journeys_are_listed_with_their_reason(data):
    section = Document(render(data)).section("unresolved-journeys")
    assert "J2" in section.text and "No graph node matched the handler for this route." in section.text


def test_a_link_for_an_unlisted_journey_is_not_dropped(data):
    link = copy.deepcopy(data["links"][0])
    link["journey_id"] = "J99"
    data["links"].append(link)
    document = Document(render(data))
    assert "J99" in document.section("other-links").text


def test_assumptions_are_listed(data):
    text = Document(render(data)).section("assumptions").text
    assert "reported not_reached" in text
    assert "Journey J1 (Create an order) does not reach: package:pgx-v5-5.5.0." in text
    assert "package:puddle-v2-2.2.1" not in text  # corroborated, so it leaves the assumptions


def test_render_is_deterministic(data):
    assert render(data) == render(copy.deepcopy(data))


def test_page_uses_the_shared_shell(data):
    from reportlib.assets import SCRIPT, STYLE

    html = render(data)
    assert html.startswith("<!doctype html>")
    assert STYLE in html and SCRIPT in html
    meta = unescape(re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', html).group(1))
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    assert f"style-src 'sha256-{digest}'" in meta
    assert meta.startswith("default-src 'none'")
    assert "Skip to report" in html


def test_default_title_names_the_target(data):
    h1 = Document(render(data)).root.all("h1")[0].text
    assert h1 == "Journey exposure: repo"
    assert Document(render(data, "Custom")).root.all("h1")[0].text == "Custom"


def _hostile(data):
    """Mutate EVERY free-text contract field; return the marker-to-evil map."""
    marks = {}

    def evil(name):
        value = f"<script>alert('{name}')</script></pre><img src=x onerror=\"{name}\">'\"&amp;"
        marks[name] = value
        return value

    data["contract_version"] = evil("contract_version")
    data["target"] = evil("target")
    data["ref"] = {"name": evil("ref_name"), "commit": evil("ref_commit")}
    data["engine"]["version"] = evil("engine_version")
    data["engine"]["relations"] = [evil("relation_a"), evil("relation_b")]
    for journey in data["journeys"]:
        old = journey["id"]
        journey["id"] = evil(f"journey_id_{old}")
        for link in data["links"]:
            if link["journey_id"] == old:
                link["journey_id"] = journey["id"]
        journey["name"] = evil(f"journey_name_{old}")
        journey["entry_point"] = evil(f"entry_point_{old}")
        node = journey["resolved_node"]
        if node:
            node["id"] = evil(f"node_id_{old}")
            node["label"] = evil(f"node_label_{old}")
            node["location"] = evil(f"node_location_{old}")
        else:
            journey["unresolved_reason"] = evil(f"journey_reason_{old}")
    for n, link in enumerate(data["links"]):
        link["dependency_id"] = evil(f"dependency_{n}")
        if link["review_note"] is not None:
            link["review_note"] = evil(f"review_note_{n}")
        if link["unresolved"]:
            link["unresolved"]["reason"] = evil(f"link_reason_{n}")
        for m, item in enumerate(link["evidence"]):
            item["site"] = evil(f"site_{n}_{m}")
            if item["node_id"] is not None:
                item["node_id"] = evil(f"evidence_node_{n}_{m}")
            if item["path"]:
                item["path"]["text"] = evil(f"path_text_{n}_{m}")
                item["path"]["confidence"] = evil(f"path_confidence_{n}_{m}")
            if item["structural_hint"] is not None:
                item["structural_hint"] = evil(f"hint_{n}_{m}")
    for n, a in enumerate(data["assumptions"]):
        a["claim"] = evil(f"claim_{n}")
        a["why_unconfirmed"] = evil(f"why_{n}")
    return marks


def test_hostile_strings_are_inert_in_every_free_text_field(data):
    marks = _hostile(data)
    html = render(data, "<script>alert('title')</script>")
    document = Document(html)
    assert len(document.root.all("script")) == 1  # the shell's own
    assert document.root.all("img") == []
    assert html.count("<script>") == 1
    assert "<img" not in html and "</pre><" not in html.replace("</pre></div>", "")
    page_text = document.root.text
    for name, value in marks.items():
        assert value in page_text, f"{name} was not rendered (or not rendered as text)"
    # no attribute value anywhere carries contract text
    for element in document.root.all():
        for key, attr in element.attrs.items():
            if element.tag == "meta":
                continue
            assert "alert(" not in (attr or ""), f"{element.tag}[{key}] carries contract text"
    # the full set of free-text fields is covered
    expected = {"contract_version", "target", "ref_name", "ref_commit", "engine_version", "relation_a", "relation_b"}
    assert expected <= set(marks)
    for prefix in (
        "journey_id_", "journey_name_", "entry_point_", "node_id_", "node_label_", "node_location_", "journey_reason_",
        "dependency_", "review_note_", "link_reason_", "site_", "evidence_node_", "path_text_", "path_confidence_",
        "hint_", "claim_", "why_",
    ):  # fmt: skip
        assert any(name.startswith(prefix) for name in marks), prefix


# CLI


@pytest.fixture
def cli():
    try:
        return importlib.import_module("exposure_report")
    except ModuleNotFoundError:
        pytest.fail("exposure_report CLI is not implemented")


@pytest.fixture
def contract_file(data, tmp_path):
    path = tmp_path / "run" / "exposure.json"
    path.parent.mkdir()
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def test_default_output_is_beside_the_contract(cli, contract_file, capsys):
    assert cli.main([str(contract_file), "--title", "T one"]) == 0
    default = contract_file.parent / "exposure.html"
    assert "T one" in default.read_text(encoding="utf-8")
    assert str(default.resolve()) in capsys.readouterr().out


def test_the_worked_example_renders(cli, tmp_path, capsys):
    out = tmp_path / "example.html"
    assert cli.main([str(EXAMPLE), "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


def failure(capsys):
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1
    return json.loads(err[0])["error"]


def test_invalid_contract_exits_2_and_writes_nothing(cli, data, contract_file, tmp_path, capsys):
    del data["statistics"]
    contract_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract_file)]) == 2
    assert "statistics" in failure(capsys)
    assert not (contract_file.parent / "exposure.html").exists()


def test_schema_invalid_input_preserves_the_previous_output(cli, data, contract_file, tmp_path, capsys):
    output = tmp_path / "keep.html"
    output.write_bytes(b"previous report")
    data["links"][0]["status"] = "bogus"
    contract_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract_file), "--out", str(output)]) == 2
    assert "status" in failure(capsys)
    assert output.read_bytes() == b"previous report"


def _last_error(text):
    """The last non-empty stderr line must be a JSON object with an "error" key; return that object."""
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines, "stderr is empty"
    parsed = json.loads(lines[-1])
    assert isinstance(parsed, dict) and "error" in parsed, lines[-1]
    return parsed


def test_unreadable_and_non_json_inputs_exit_2(cli, contract_file, tmp_path, capsys):
    assert cli.main([str(tmp_path / "missing.json")]) == 2
    _last_error(capsys.readouterr().err)
    contract_file.write_text("{", encoding="utf-8")
    assert cli.main([str(contract_file)]) == 2
    failure(capsys)
    assert not (contract_file.parent / "exposure.html").exists()


def test_usage_error_is_one_json_object_exit_2(cli, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
    assert failure(capsys).startswith("usage:")


def test_non_html_suffix_exits_2(cli, contract_file, tmp_path, capsys):
    assert cli.main([str(contract_file), "--out", str(tmp_path / "r.txt")]) == 2
    assert "suffix" in failure(capsys)
    assert not (tmp_path / "r.txt").exists()


def test_output_colliding_with_the_input_is_refused(cli, contract_file, capsys):
    html_input = contract_file.with_name("exposure-copy.html")
    html_input.write_bytes(contract_file.read_bytes())
    before = html_input.read_bytes()
    assert cli.main([str(html_input), "--out", str(html_input)]) == 2
    assert "collides" in failure(capsys)
    assert html_input.read_bytes() == before


def test_output_under_the_scan_root_is_refused(cli, data, tmp_path, capsys):
    root = tmp_path / "scanned"
    root.mkdir()
    data["target"] = str(root)
    contract = tmp_path / "exposure.json"
    contract.write_text(json.dumps(data), encoding="utf-8")
    (root / "sub").mkdir()
    for out in (root / "report.html", root / "sub" / "r.html"):
        assert cli.main([str(contract), "--out", str(out)]) == 2
        assert "scan root" in failure(capsys)
    assert [p.name for p in root.rglob("*")] == ["sub"]
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    assert cli.main([str(contract), "--out", str(link / "r.html")]) == 2
    failure(capsys)
    assert [p.name for p in root.rglob("*")] == ["sub"]
    assert cli.main([str(contract)]) == 0  # beside the contract, outside the root


def test_default_output_inside_the_scan_root_is_refused(cli, data, tmp_path, capsys):
    root = tmp_path / "scanned"
    root.mkdir()
    data["target"] = str(root)
    contract = root / "exposure.json"
    contract.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract)]) == 2
    assert "scan root" in failure(capsys)
    assert not (root / "exposure.html").exists()


def test_write_is_atomic_and_leaves_no_temporary_file(cli, contract_file):
    assert cli.main([str(contract_file)]) == 0
    assert sorted(p.name for p in contract_file.parent.iterdir()) == ["exposure.html", "exposure.json"]
    assert cli.main([str(contract_file)]) == 0
    assert sorted(p.name for p in contract_file.parent.iterdir()) == ["exposure.html", "exposure.json"]


def test_open_is_only_requested_after_a_successful_write(cli, contract_file, tmp_path, monkeypatch):
    output = tmp_path / "o.html"

    def opener(uri):
        assert output.is_file()
        assert uri == output.resolve().as_uri()
        return True

    mock = Mock(side_effect=opener)
    monkeypatch.setattr(cli.webbrowser, "open", mock)
    assert cli.main([str(contract_file), "--out", str(output)]) == 0
    mock.assert_not_called()
    assert cli.main([str(contract_file), "--out", str(output), "--open"]) == 0
    mock.assert_called_once()
    mock.reset_mock()
    assert cli.main([str(contract_file), "--out", str(tmp_path / "bad.txt"), "--open"]) == 2
    mock.assert_not_called()


def test_report_rejects_a_relative_target(cli, data, contract_file, capsys):
    data["target"] = "repo"
    contract_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract_file)]) == 2
    assert "target must be an absolute path" in failure(capsys)
    assert not (contract_file.parent / "exposure.html").exists()


def test_contract_that_fails_the_cross_field_check_is_refused(cli, data, contract_file, capsys):
    data["statistics"]["links"]["total"] += 1  # schema-valid; the summary cards would disagree with the links
    contract_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract_file)]) == 2
    message = failure(capsys)
    assert "fails the exposure contract check" in message and "statistics.links" in message
    assert not (contract_file.parent / "exposure.html").exists()


def test_unhashable_enum_value_is_a_value_error(data):
    data["links"][0]["status"] = ["reachable"]
    with pytest.raises(ValueError, match="unrecognized status"):
        render(data)


def test_report_accepts_a_url_target_and_still_writes_beside_the_contract(cli, data, contract_file, capsys):
    data["target"] = "https://example.com/org/repo"
    contract_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract_file)]) == 0
    assert (contract_file.parent / "exposure.html").is_file()


def test_report_refuses_a_case_variant_scan_root(cli, data, tmp_path, capsys):
    root = tmp_path / "scanned"
    root.mkdir()
    flipped = Path(str(root).swapcase())
    if flipped == root or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    data["target"] = str(root)
    contract = tmp_path / "exposure.json"
    contract.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main([str(contract), "--out", str(flipped / "r.html")]) == 2
    assert "scan root" in failure(capsys)
    assert list(root.iterdir()) == []


def _set_path(doc, path, value):
    for step in path[:-1]:
        doc = doc[step]
    doc[path[-1]] = value


@pytest.mark.parametrize(
    ("path", "field"),
    [
        (("journey_source",), "journey_source"),
        (("links", 0, "review"), "review"),
        (("links", 0, "evidence", 0, "outcome"), "outcome"),
        (("journeys", 0, "business_criticality"), "business_criticality"),
    ],
)
@pytest.mark.parametrize("hostile", ["bogus", ["x"], {"a": 1}, None, 7])
def test_hostile_enum_values_are_value_errors_in_every_enum_field(data, path, field, hostile):
    assert data["links"][0]["evidence"], "the example must carry evidence for this check"
    _set_path(data, path, hostile)
    with pytest.raises(ValueError, match=f"unrecognized {field}"):
        render(data)
