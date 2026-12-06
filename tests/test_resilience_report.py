"""The resilience HTML report: content, banner, inertness of hostile text, and the CLI."""

import copy
import hashlib
import importlib
import inspect
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import Mock

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import resilience_fixtures as fixtures
import runfiles
from reportlib.inputs import Artifact
from resilience_run import world
from resiliencelib.modes import load_modes
from resiliencelib.render import CHECKED_LINE, UNCHECKED_LINE
from stderr_json import last_error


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


@pytest.fixture
def data(tmp_path):
    return fixtures.contract(fixtures.build_fixture(tmp_path / "repo"))


def make_artifact(doc, name="resilience.json", path=Path("/synthetic/resilience.json")):
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    return Artifact(name, path, hashlib.sha256(text.encode()).hexdigest(), "application/json", text, doc)


def render(doc, title=None):
    try:
        module = importlib.import_module("resiliencelib.render")
    except ModuleNotFoundError:
        pytest.fail("render_resilience is not implemented")
    return module.render_resilience(make_artifact(doc), load_modes(), title)


def metrics(document):
    return {
        m.all("span")[0].text: m.all("strong")[0].text
        for m in document.section("summary").all("div")
        if m.attrs.get("class") == "metric"
    }


def test_summary_counts_exclude_proposed(data):
    document = Document(render(data))
    assert metrics(document) == {"Covered": "2", "Partial": "3", "Gap": "3", "Not assessable": "0"}
    assert "replica_lag" not in document.section("summary").text
    assert "replica_lag" not in document.section("dependencies").text
    assert "replica_lag" not in document.section("remediation").text
    assert "replica_lag" in document.section("proposed").text
    assert "not counted" in document.section("proposed").text.lower()


def test_package_exclusion_is_stated(data):
    assert "4 packages excluded" in Document(render(data)).section("summary").text


def test_banner_states_coverage_limits(data):
    text = Document(render(data)).section("summary").text
    for needle in ("rust", "not-run", "compose-healthcheck", "prometheus-rule", "terraform"):
        assert needle in text
    assert "an alarm in any other format was not seen" in text.lower()
    assert "4 findings with low confidence" in text


def test_banner_does_not_call_a_health_check_format_an_alarm_format(data):
    items = [li.text for li in Document(render(data)).section("summary").all("li")]
    alarms = next(t for t in items if t.startswith("Alarm formats scanned"))
    checks = next(t for t in items if t.startswith("Health-check formats scanned"))
    assert "compose-healthcheck" not in alarms
    assert "prometheus-rule" in alarms
    assert "compose-healthcheck" in checks


def test_banner_with_no_alarm_format_does_not_claim_a_scan_found_none(data):
    data["coverage"]["alarm_formats"] = []
    text = Document(render(data)).section("summary").text
    assert "no alarm format it understands" in text
    assert "No alarm definition in a scanned format" not in text


def test_a_failed_run_prints_one_json_error_on_stderr(cli, capsys):
    assert cli.main(["--run", runfiles.EXAMPLE_RUN_ID]) == 2
    err = capsys.readouterr().err
    assert list(json.loads(err)) == ["error"]
    assert err.count("\n") == 1


def test_a_bad_flag_prints_one_json_error_on_stderr(cli, capsys):
    with pytest.raises(SystemExit) as raised:
        cli.main(["--run", runfiles.EXAMPLE_RUN_ID, "--bogus"])
    assert raised.value.code == 2
    assert list(json.loads(capsys.readouterr().err)) == ["error"]


@pytest.mark.parametrize(
    ("count", "phrase"),
    [
        (0, "0 build-lifecycle dependencies excluded"),
        (1, "1 build-lifecycle dependency excluded"),
        (2, "2 build-lifecycle dependencies excluded"),
        (11, "11 build-lifecycle dependencies excluded"),
        (21, "21 build-lifecycle dependencies excluded"),
        (101, "101 build-lifecycle dependencies excluded"),
    ],
)
def test_build_exclusion_is_pluralized(data, count, phrase):
    data["coverage"]["excluded"]["build"] = count
    assert phrase in Document(render(data)).section("summary").text


def test_banner_states_a_sweep_of_zero_files(data):
    data["coverage"]["sweep"]["swept"][0]["files"] = []
    text = Document(render(data)).section("summary").text
    assert "network:postgres-5432 swept zero files" in text


def test_failed_category_is_in_the_banner(data):
    data["coverage"]["categories"]["service"] = {"status": "failed", "confidence": None}
    text = Document(render(data)).section("summary").text
    assert "service: failed" in text
    assert "not a finding that nothing needs fixing" in text.lower()


def test_banner_states_not_assessable_and_truncated_sweep(data):
    data["findings"][4]["status"] = "not_assessable"
    data["findings"][4]["remediation"] = []
    data["coverage"]["sweep"]["swept"][0]["truncated"] = True
    document = Document(render(data))
    text = document.section("summary").text
    assert metrics(document)["Not assessable"] == "1"
    assert "1 finding not assessable" in text
    assert "network:postgres-5432" in text and "truncated" in text.lower()


def test_evidence_is_expandable_and_tagged(data):
    section = Document(render(data)).section("dependencies")
    summaries = [s.text for d in section.all("details") for s in d.all("summary")]
    assert any("docker-compose.yml:19" in s and "scan" in s for s in summaries)
    assert any("internal/db/pool.go:50" in s and "llm" in s for s in summaries)
    # every handling entry of every non-proposed finding is inside a details element
    expected = sum(len(f["handling"]) for f in data["findings"] if not f["proposed"])
    assert len(section.all("details")) == expected


def test_journeys_are_presented_as_a_lower_bound(data):
    data["findings"][0]["journeys"] = ["J1"]
    html = " ".join(render(data).split())
    assert (
        "Journeys proven to reach it (a lower bound; unresolved or not-reached links may also be exposed): J1" in html
    )


def test_journeys_lower_bound_is_stated_in_schema_and_skill():
    root = Path(__file__).resolve().parents[1] / "discover"
    schema = json.loads((root / "references" / "contracts" / "resilience.schema.json").read_text(encoding="utf-8"))
    text = json.dumps(schema)
    assert "Journeys proven to reach this dependency (a lower bound: unresolved or not-reached links may also" in text
    skill = " ".join((root / "skills" / "resilience" / "SKILL.md").read_text(encoding="utf-8").split())
    assert (
        "proven to reach the dependency (a lower bound: unresolved or not-reached links may also be exposed)" in skill
    )


def test_remediation_is_grouped_by_path(data):
    section = Document(render(data)).section("remediation")
    headings = [h.text for h in section.all("h3")]
    paths = sorted({r["where"]["path"] for f in data["findings"] if not f["proposed"] for r in f["remediation"]})
    assert headings == paths
    text = section.text
    assert "new file" in text.lower()
    assert "reconnect.go" in text
    for kind in ("metric", "alarm", "behavior", "log"):
        assert kind in text
    assert "request counters are registered with promauto in the db package" in text
    assert "internal/db/pool.go:20" in text


def test_vocabulary_table_comes_from_the_table_file(data):
    section = Document(render(data)).section("vocabulary")
    rows = section.all("tbody")[0].all("tr")
    assert len(rows) == 11
    assert {r.all("td")[0].text for r in rows} == {m["mode"] for m in load_modes()}


def test_hostile_strings_are_inert(data):
    evil = "<script>alert(1)</script></pre><img src=x>"
    data["findings"][1]["remediation"][0]["action"] = evil
    data["findings"][1]["requirement"]["description"] = evil
    data["findings"][1]["remediation"][0]["expected_signal"]["conventions"][0]["description"] = evil
    data["findings"][1]["remediation"][0]["expected_signal"]["conventions"][0]["evidence"] = evil
    data["findings"][0]["handling"][0]["evidence"] = evil
    data["findings"][0]["handling"][0]["description"] = evil
    data["findings"][2]["id"] = evil
    data["findings"][2]["category"] = evil
    first_of_group = next(f for f in data["findings"] if not f["proposed"])
    first_of_group["dependency_name"] = evil
    data["findings"][8]["proposed_reason"] = evil
    data["assumptions"][0]["claim"] = evil
    html = render(data, evil)
    document = Document(html)
    assert len(document.root.all("script")) == 1  # the shell's own
    assert document.root.all("img") == []
    assert html.count("<script>") == 1 and evil not in html
    assert json.dumps(evil)[1:-1] in document.section("contract").all("pre")[0].text


def test_render_is_deterministic(data):
    assert render(data) == render(copy.deepcopy(data))


def test_raw_contract_and_run_id_are_embedded_and_no_file_digest(data):
    artifact = make_artifact(data)
    assert data["run_id"]
    module = importlib.import_module("resiliencelib.render")
    html = module.render_resilience(artifact, load_modes())
    document = Document(html)
    section = document.section("contract")
    assert data["run_id"] in section.text
    assert artifact.sha256 not in html
    assert section.all("pre")[0].text == artifact.text
    assert data["run_id"] in document.root.all("footer")[0].text


def test_a_contract_without_a_run_id_prints_none(data):
    del data["run_id"]
    html = render(data)
    assert "Run <code>" not in html and "(run " not in html


def test_default_title_names_the_target(data):
    document = Document(render(data))
    assert document.root.all("h1")[0].text.startswith("Resilience gap analysis")
    assert document.root.all("h1")[0].text.endswith("repo")
    assert Document(render(data, "Custom")).root.all("h1")[0].text == "Custom"


# CLI


@pytest.fixture
def cli():
    try:
        return importlib.import_module("resilience_report")
    except ModuleNotFoundError:
        pytest.fail("resilience_report CLI is not implemented")


@pytest.fixture
def run(tmp_path):
    """A run holding sealed inputs and a sealed, passing contract."""
    w = world(tmp_path)
    w.claim(w.contract())
    done = w.check()
    assert done.returncode == 0, done.stderr
    return w


def page(w):
    return w.run.directory / f"resilience.{w.run_id}.html"


def main(cli, w, *extra):
    return cli.main(["--run", w.run_id, *extra])


def test_the_report_goes_to_the_run_with_the_title(cli, run, capsys):
    assert main(cli, run, "--title", "T one") == 0
    assert "T one" in page(run).read_text(encoding="utf-8")
    assert str(page(run)) in capsys.readouterr().out


def test_open_is_only_requested_after_a_successful_write(cli, run, monkeypatch):
    def opener(uri):
        assert page(run).is_file()
        assert uri == page(run).as_uri()
        return True

    mock = Mock(side_effect=opener)
    monkeypatch.setattr(cli.webbrowser, "open", mock)
    assert main(cli, run) == 0
    mock.assert_not_called()
    assert main(cli, run, "--open") == 0
    mock.assert_called_once()
    mock.reset_mock()
    run.replace("resilience.json", {"coverage": {}})
    assert main(cli, run, "--open") == 2
    mock.assert_not_called()


def test_schema_invalid_contract_exits_2_and_preserves_the_report(cli, run, capsys):
    assert main(cli, run) == 0
    before = page(run).read_bytes()
    data = json.loads(run.sealed("resilience.json").read_text(encoding="utf-8"))
    del data["coverage"]
    run.replace("resilience.json", data)
    assert main(cli, run) == 2
    assert "coverage" in capsys.readouterr().err
    assert page(run).read_bytes() == before


@pytest.mark.parametrize("damage", [b"{", b"\xff\xfe\x00", b"[]"])
def test_a_damaged_contract_exits_2_and_writes_no_report(cli, run, capsys, damage):
    path = run.sealed("resilience.json")
    path.chmod(0o600)
    path.write_bytes(damage)
    assert main(cli, run) == 2
    last_error(capsys.readouterr().err, only=True)
    assert not page(run).exists()


def test_report_says_it_was_not_checked_by_default(data):
    assert UNCHECKED_LINE in Document(render(data)).root.text


def test_banner_counts_scored_findings_and_names_proposed_ones_apart(data):
    proposed = next(f for f in data["findings"] if f["proposed"])
    scored_low = sum(f["confidence"] == "low" for f in data["findings"] if not f["proposed"])
    proposed["confidence"] = "low"
    banner = Document(render(data)).section("summary").text
    found = re.search(r"(\d+) findings? with low confidence \(plus 1 in proposed modes\)", banner)
    assert found and int(found.group(1)) == scored_low


def test_remediation_item_has_no_unescaped_parameter():
    module = importlib.import_module("resiliencelib.render")
    assert list(inspect.signature(module._remediation_item).parameters) == ["f", "r"]


# Checked runs


def test_the_report_states_it_passed_the_checker(cli, run):
    assert main(cli, run) == 0
    assert CHECKED_LINE in Document(page(run).read_text(encoding="utf-8")).root.text


def test_the_report_refuses_a_synthesis_other_than_the_one_analyzed(cli, run, capsys):
    synthesis = json.loads(run.sealed("synthesis.json").read_text(encoding="utf-8"))
    path = run.sealed("synthesis.json")
    path.chmod(0o600)
    path.write_text(json.dumps(synthesis, indent=2), encoding="utf-8")
    assert main(cli, run) == 2
    assert "inputs.synthesis_sha256" in json.loads(capsys.readouterr().err)["error"]
    assert not page(run).exists()


def _stale_index(run):
    scan = json.loads(run.sealed("depscan.json").read_text(encoding="utf-8"))
    del scan["findings"]["alarm_defs"]
    run.replace("depscan.json", scan)


def _scan_root_gone(run):
    shutil.rmtree(run.root)


@pytest.mark.parametrize(
    ("break_input", "expected"),
    [(_stale_index, "predates the resilience scans"), (_scan_root_gone, "no longer exists")],
)
def test_refused_checked_input_keeps_the_previous_report_and_writes_nothing(break_input, expected, cli, run, capsys):
    assert main(cli, run) == 0
    before = page(run).read_bytes()
    listing = sorted(p.name for p in run.run.directory.iterdir())
    break_input(run)
    assert main(cli, run) == 2
    assert expected in json.loads(capsys.readouterr().err)["error"]
    assert page(run).read_bytes() == before
    assert sorted(p.name for p in run.run.directory.iterdir()) == listing


@pytest.mark.parametrize("key", ["synthesis.json", "depscan.json"])
@pytest.mark.parametrize("damage", ["missing", "not_json", "not_utf8"])
def test_unreadable_checker_inputs_exit_2_and_keep_the_previous_report(key, damage, cli, run, capsys):
    assert main(cli, run) == 0
    before = page(run).read_bytes()
    target = run.sealed(key)
    target.chmod(0o600)
    if damage == "missing":
        target.unlink()
    elif damage == "not_json":
        target.write_text("{not json", encoding="utf-8")
    else:
        target.write_bytes(b"\xff\xfe\x00")
    assert main(cli, run) == 2
    assert run.run_id in json.loads(capsys.readouterr().err)["error"]
    assert page(run).read_bytes() == before


def test_malformed_checker_input_names_the_candidates(cli, run, capsys):
    synthesis = json.loads(run.sealed("synthesis.json").read_text(encoding="utf-8"))
    synthesis["inventory"]["categories"]["service"]["dependencies"] = [1]
    run.replace("synthesis.json", synthesis)
    assert main(cli, run) == 2
    assert "contract, synthesis or depscan index" in json.loads(capsys.readouterr().err)["error"]
