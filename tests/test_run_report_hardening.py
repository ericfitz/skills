"""Final-review fixes: unvalidated malformed input, the last-resort handler, abbreviations, raw controls."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, Document, copy_full, pairs
from runreport.inputs import InputSpec, load_bundle
from runreport.model import build_model
from runreport.render import render_report
from runreport.summaries import load_summaries


@pytest.fixture(autouse=True)
def _no_traceback_variable(monkeypatch):
    monkeypatch.delenv("RUN_REPORT_TRACEBACK", raising=False)


def _last_error(text):
    """The last non-empty stderr line must be a JSON object with an "error" key; return that object."""
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines, "stderr is empty"
    parsed = json.loads(lines[-1])
    assert isinstance(parsed, dict) and "error" in parsed, lines[-1]
    return parsed


def _render_unvalidated(tmp_path, name, edit, names=None):
    """Render with no schema handed in, after `edit(data)` mutates the parsed JSON of file `name`."""
    copy_full(tmp_path, names)
    path = tmp_path / name
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    bundle = load_bundle([InputSpec(p, None) for p, _ in pairs(tmp_path, names)], None)
    model = build_model(bundle)
    return render_report(model, load_summaries(None, model))


@pytest.mark.parametrize("bad", [{"a": 1}, ["x"], 5])
def test_unhashable_depends_on_entry_does_not_crash(tmp_path, bad):
    def edit(data):
        data["candidates"][0]["depends_on"] = [bad]

    html = _render_unvalidated(tmp_path, "journeys.json", edit, ["journeys.json"])
    assert html.lower().startswith("<!doctype html>")


@pytest.mark.parametrize("bad", [["journey"], {"a": 1}])
def test_unhashable_coverage_gap_axis_does_not_crash(tmp_path, bad):
    def edit(data):
        data["coverage_gaps"] = [{"axis": bad, "id": "J1"}]

    assert _render_unvalidated(tmp_path, "scenarios.json", edit, ["scenarios.json", "journeys.json"])


@pytest.mark.parametrize("bad", ["text", ["a"], 7])
def test_non_mapping_synthesis_inventory_does_not_crash(tmp_path, bad):
    def edit(data):
        data["inventory"] = bad

    assert _render_unvalidated(tmp_path, "synthesis.json", edit, ["synthesis.json"])


@pytest.mark.parametrize("bad", ["text", ["a"], 7])
def test_non_mapping_synthesis_categories_does_not_crash(tmp_path, bad):
    def edit(data):
        data["inventory"]["categories"] = bad

    assert _render_unvalidated(tmp_path, "synthesis.json", edit, ["synthesis.json"])


def test_unexpected_exception_exits_2_with_one_json_object(tmp_path, monkeypatch, capsys):
    copy_full(tmp_path / "in", ["stack.json"])

    def boom(*_args, **_kwargs):
        raise TypeError("unexpected")

    monkeypatch.setattr(cli, "build_model", boom)
    argv = ["--input", str(tmp_path / "in" / "stack.json"), "--out", str(tmp_path / "r.html")]
    assert cli.main(argv) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "unexpected" in json.loads(err[0])["error"]
    assert not (tmp_path / "r.html").exists()


@pytest.mark.parametrize("value", [None, "", "0", "1", "yes"])
def test_traceback_is_printed_only_when_asked(tmp_path, monkeypatch, capsys, value):
    copy_full(tmp_path / "in", ["stack.json"])
    if value is not None:
        monkeypatch.setenv("RUN_REPORT_TRACEBACK", value)

    def boom(*_args, **_kwargs):
        raise TypeError("unexpected")

    monkeypatch.setattr(cli, "build_model", boom)
    argv = ["--input", str(tmp_path / "in" / "stack.json"), "--out", str(tmp_path / "r.html")]
    assert cli.main(argv) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert "unexpected" in json.loads(err[-1])["error"]
    if value in (None, "", "0"):
        assert len(err) == 1
    else:
        text = "\n".join(err[:-1])
        assert "Traceback (most recent call last)" in text and "TypeError: unexpected" in text


def test_traceback_also_covers_expected_input_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RUN_REPORT_TRACEBACK", "1")
    assert cli.main(["--input", str(tmp_path / "x.json"), "--out", str(tmp_path / "r.html")]) == 2
    text = capsys.readouterr().err
    err = text.strip().splitlines()
    assert "Traceback" in "\n".join(err[:-1])
    assert _last_error(text)["error"]


@pytest.mark.parametrize("flag", ["--inp", "--ou", "--sum", "--check", "--op"])
def test_abbreviated_flags_exit_2(tmp_path, flag, capsys):
    copy_full(tmp_path / "in", ["stack.json"])
    assert cli.main([flag, str(tmp_path / "in" / "stack.json"), "--out", str(tmp_path / "r.html")]) == 2
    _last_error(capsys.readouterr().err)
    assert not (tmp_path / "r.html").exists()


def test_every_loaded_input_has_a_whole_document_raw_control(tmp_path):
    from run_report_fixtures import render

    page = Document(render(tmp_path, summaries=FULL / "summaries.json"))
    table = next(t for t in page.by_id("not-covered").all("table") if "SHA-256" in t.text)
    rows = [r for r in table.all("tr") if r.all("td")]
    bundle = load_bundle([InputSpec(p, s) for p, s in pairs(tmp_path)], tmp_path / "openapi.json")
    expected = {loaded.name for loaded in bundle.inputs.values() if loaded.kind != "openapi"}
    assert len(expected) >= 12
    seen = {}
    for row in rows:
        name = row.all("td")[0].text
        if name in expected:
            controls = [d for d in row.all("details") if "raw" in d.classes]
            assert len(controls) == 1, name
            assert "open" not in controls[0].attrs
            assert controls[0].all("p")[0].text.startswith(f"{name} ·")
            seen[name] = controls[0].all("pre")[0].text
    assert set(seen) == expected
    stack = json.loads((FULL / "stack.json").read_text(encoding="utf-8"))
    assert json.loads(seen["stack.json"]) == stack
    # The fields that reach no other section are one click away.
    assert "sources_read" in seen["journeys.json"] and "assumptions" in seen["synthesis.json"]
