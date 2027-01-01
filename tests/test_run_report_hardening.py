"""Final-review fixes: unvalidated malformed input, the last-resort handler, abbreviations, raw controls."""

import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
import runfiles
from run_report_fixtures import FULL, Document, copy_full, new_run, put, where
from runreport.model import build_model
from runreport.render import render_report
from runreport.runinputs import load_run_bundle
from runreport.summaries import load_summaries
from stderr_json import last_error


@pytest.fixture(autouse=True)
def _no_traceback_variable(monkeypatch):
    monkeypatch.delenv("RUN_REPORT_TRACEBACK", raising=False)


def _render_unvalidated(tmp_path, name, edit, names=None):
    """Render with no schema handed in, after `edit(data)` mutates the parsed JSON of file `name`."""
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target, records=()), names)
    path = where(run, name)
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    put(run, name, json.dumps(data))
    model = build_model(load_run_bundle(run))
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


def _stack_run(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    run = copy_full(new_run(target), ["stack.json"])
    return run, [str(target), "--run", run.run_id]


def test_unexpected_exception_exits_2_with_one_json_object(tmp_path, monkeypatch, capsys):
    run, argv = _stack_run(tmp_path)

    def boom(*_args, **_kwargs):
        raise TypeError("unexpected")

    monkeypatch.setattr(cli, "build_model", boom)
    assert cli.main(argv) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "unexpected" in json.loads(err[0])["error"]
    assert not runfiles.sealed_path(run, "run-report.html").exists()


@pytest.mark.parametrize("value", [None, "", "0", "1", "yes"])
def test_traceback_is_printed_only_when_asked(tmp_path, monkeypatch, capsys, value):
    _, argv = _stack_run(tmp_path)
    if value is not None:
        monkeypatch.setenv("RUN_REPORT_TRACEBACK", value)

    def boom(*_args, **_kwargs):
        raise TypeError("unexpected")

    monkeypatch.setattr(cli, "build_model", boom)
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
    assert cli.main([str(tmp_path), "--run", "20261206T141503Z-aaaaaa"]) == 2
    text = capsys.readouterr().err
    err = text.strip().splitlines()
    assert "Traceback" in "\n".join(err[:-1])
    assert last_error(text)["error"]


@pytest.mark.parametrize("flag", ["--ope", "--tit", "--check", "--ru"])
def test_abbreviated_flags_exit_2(tmp_path, flag, capsys):
    run, argv = _stack_run(tmp_path)
    assert cli.main([*argv, flag]) == 2
    last_error(capsys.readouterr().err)
    assert not runfiles.sealed_path(run, "run-report.html").exists()


def test_every_loaded_input_has_a_whole_document_raw_control(tmp_path):
    from run_report_fixtures import load, render

    page = Document(render(tmp_path / "page", summaries=FULL / "summaries.json"))
    table = next(t for t in page.by_id("not-covered").all("table") if [th.text for th in t.all("th")][2] == "Run")
    rows = [r for r in table.all("tr") if r.all("td")]
    bundle = load(tmp_path / "bundle")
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
    shown = json.loads(seen["stack.json"])
    # The file as the run holds it, stamped.
    assert re.fullmatch(runfiles.RUN_ID_PATTERN, shown.pop("run_id")) and shown == stack
    # The fields that reach no other section are one click away.
    assert "sources_read" in seen["journeys.json"] and "assumptions" in seen["synthesis.json"]


def test_the_whole_synthesis_leaves_out_the_package_graph_and_records_with_their_own_control():
    from types import SimpleNamespace

    from runreport.frame import _whole_document
    from runreport.html import RawData

    data = {
        "target": "kept-target",
        "components": [{"id": "gone-component"}],
        "inventory": {"categories": {"package": {"status": "kept-status", "dependencies": [{"id": "gone-dep"}]}}},
        "graph": {"nodes": [{"id": "kept-node"}], "edges": [{"from": "gone-edge"}]},
        "health": [{"service_id": "kept-service", "conditions": [{"kind": "gone-condition"}]}],
        "package_graph": {"nodes": ["gone-graph"]},
    }
    before = json.dumps(data)

    def whole(rendered, failures=()):
        bundle = SimpleNamespace(synthesis=lambda: rendered)
        ctx = SimpleNamespace(raw=RawData(), model=SimpleNamespace(bundle=bundle), failures=failures)
        return _whole_document(ctx, SimpleNamespace(kind="synthesis", name="synthesis.json", data=data))

    html = whole(data)
    assert "gone-" not in html
    assert all(f"kept-{name}" in html for name in ("target", "status", "node", "service"))
    assert "package_graph is not embedded" in html and "listed in its own row" in html
    # Another file is on show, or the section failed to render: nothing else on the page carries these records.
    for other in (whole({}), whole(data, ["dependencies"])):
        assert "gone-component" in other and "gone-graph" not in other
    assert json.dumps(data) == before
