"""The project_report.py command line: arguments, output rules, browser opening and summaries checks."""

import json
import os
import shutil
import stat
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, SUMMARIES, Document, copy_full, pairs


def args(directory, names=None):
    out = []
    for path, schema in pairs(directory, names):
        out += ["--input", str(path)]
        if schema is not None:
            out += ["--schema", str(schema)]
    return out


@pytest.fixture(autouse=True)
def _no_traceback_variable(monkeypatch):
    monkeypatch.delenv("RUN_REPORT_TRACEBACK", raising=False)


@pytest.fixture
def full(tmp_path):
    return copy_full(tmp_path / "in")


def test_renders_the_full_set(full, tmp_path, capsys):
    out = tmp_path / "run-report.html"
    assert cli.main([*args(full), "--out", str(out)]) == 0
    stdout = capsys.readouterr().out
    assert f"Report saved: {out.resolve()}" in stdout and "Browser: not requested" in stdout
    assert out.read_text(encoding="utf-8").lower().startswith("<!doctype html>")


def test_schema_pairs_with_the_preceding_input(full, tmp_path):
    out = tmp_path / "r.html"
    argv = ["--input", str(full / "stack.json"), "--schema", str(pairs(full, ["stack.json"])[0][1])]
    argv += ["--input", str(full / "docs.json"), "--out", str(out)]
    assert cli.main(argv) == 0
    rows = {r.all("td")[0].text: r.all("td")[3].text for r in Document(out.read_text()).root.all("tr") if r.all("td")}
    states = {v for k, v in rows.items() if "stack" in k}, {v for k, v in rows.items() if "docs" in k}
    assert states == ({"validated"}, {"not validated"})


@pytest.mark.parametrize(
    "argv,needle",
    [
        ([], "--input"),
        (["--schema", "s.json"], "--schema"),
        (["--input", "a.json", "--schema", "s", "--schema", "t"], "--schema"),
        (["--input", "a.json"], "--out"),
    ],
)
def test_usage_errors_are_one_json_object(argv, needle, capsys):
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert needle in json.loads(err)["error"] and err.count("\n") == 1


@pytest.mark.parametrize(
    "case",
    ["malformed", "missing", "schema-invalid", "bad-schema", "bad-schema-arazzo", "bad-schema-unrecognized"],
)
def test_invalid_input_exits_2_and_preserves_output(full, tmp_path, case, capsys, monkeypatch):
    opener = Mock()
    monkeypatch.setattr(cli.webbrowser, "open", opener)
    out = tmp_path / "existing.html"
    out.write_bytes(b"previous report\x00")
    argv = [*args(full, ["stack.json"]), "--out", str(out), "--open"]
    if case == "malformed":
        (full / "stack.json").write_text("{", encoding="utf-8")
    elif case == "missing":
        argv += ["--input", str(full / "absent.json")]
    elif case == "schema-invalid":
        data = json.loads((full / "stack.json").read_text())
        data["primary_language"] = 5
        (full / "stack.json").write_text(json.dumps(data), encoding="utf-8")
    elif case == "bad-schema-arazzo":
        argv += ["--input", str(full / "shop.arazzo.yaml"), "--schema", str(full / "nope.schema.json")]
    elif case == "bad-schema-unrecognized":
        (full / "extra.json").write_text('{"a": 1}', encoding="utf-8")
        argv += ["--input", str(full / "extra.json"), "--schema", str(full / "nope.schema.json")]
    else:
        argv += ["--input", str(full / "docs.json"), "--schema", str(full / "nope.schema.json")]
    assert cli.main(argv) == 2
    opener.assert_not_called()
    assert json.loads(capsys.readouterr().err)["error"]
    assert out.read_bytes() == b"previous report\x00"


def test_output_rules(full, tmp_path, capsys):
    summaries = tmp_path / "summaries.json"
    shutil.copyfile(FULL / "summaries.json", summaries)
    base = [*args(full, ["stack.json"]), "--openapi", str(full / "openapi.json"), "--summaries", str(summaries)]
    schema = pairs(full, ["stack.json"])[0][1]
    alias = tmp_path / "alias.html"
    alias.symlink_to(summaries)
    hard = tmp_path / "hard.html"
    os.link(summaries, hard)
    cases = [
        tmp_path / "report.txt",
        tmp_path / "absent" / "r.html",
        full / "stack.json",
        schema,
        full / "openapi.json",
        summaries,
        alias,
        hard,
    ]
    for target in cases:
        before = target.read_bytes() if target.exists() else None
        assert cli.main([*base, "--out", str(target)]) == 2, target
        assert json.loads(capsys.readouterr().err)["error"]
        assert (target.read_bytes() if target.exists() else None) == before
    assert not (tmp_path / "absent").exists()
    assert summaries.read_bytes() == (FULL / "summaries.json").read_bytes()


def test_atomic_write_failure_preserves_output(full, tmp_path, monkeypatch, capsys):
    out = tmp_path / "report.html"
    out.write_bytes(b"previous report")
    before = set(tmp_path.iterdir())

    def reject(source, destination):
        assert Path(source).parent == out.parent
        assert Path(source).read_text(encoding="utf-8").lower().startswith("<!doctype html>")
        raise PermissionError("replacement denied")

    monkeypatch.setattr("runreport.output.os.replace", reject)
    assert cli.main([*args(full), "--out", str(out)]) == 2
    assert "replacement denied" in capsys.readouterr().err
    assert out.read_bytes() == b"previous report"
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("result", [True, False, RuntimeError("opener denied")])
def test_browser_open_success_failure_and_no_open(full, tmp_path, monkeypatch, capsys, result):
    out = tmp_path / "browser report.html"

    def open_saved(uri):
        assert out.is_file() and "<!doctype html>" in out.read_text(encoding="utf-8").lower()
        assert uri == out.resolve().as_uri()
        if isinstance(result, Exception):
            raise result
        return result

    opener = Mock(side_effect=open_saved)
    monkeypatch.setattr(cli.webbrowser, "open", opener)
    base = [*args(full, ["stack.json"]), "--out", str(out)]
    assert cli.main(base) == 0
    opener.assert_not_called()
    capsys.readouterr()
    out.unlink()
    assert cli.main([*base, "--open"]) == 0
    opener.assert_called_once_with(out.resolve().as_uri())
    captured = capsys.readouterr()
    assert str(out) in captured.out
    assert ("warning" in captured.err.lower()) is (result is not True)


def test_check_summaries_valid_invalid_and_usage(full, tmp_path, capsys):
    base = args(full)
    assert cli.main([*base, "--summaries", str(FULL / "summaries.json"), "--check-summaries"]) == 0
    assert json.loads(capsys.readouterr().out) == {"summaries": "valid", "unresolved_cites": []}
    assert cli.main([*base, "--summaries", str(SUMMARIES / "bad-cite.json"), "--check-summaries"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["summaries"] == "valid" and len(result["unresolved_cites"]) == 2
    before = set(tmp_path.rglob("*"))
    assert cli.main([*base, "--summaries", str(SUMMARIES / "malformed.json"), "--check-summaries"]) == 1
    errors = json.loads(capsys.readouterr().err)["errors"]
    assert errors and all(isinstance(item, str) for item in errors)
    assert set(tmp_path.rglob("*")) == before
    assert cli.main([*base, "--check-summaries"]) == 2
    assert "--summaries" in json.loads(capsys.readouterr().err)["error"]


def test_malformed_summaries_still_render(full, tmp_path):
    out = tmp_path / "r.html"
    assert cli.main([*args(full), "--summaries", str(SUMMARIES / "malformed.json"), "--out", str(out)]) == 0
    assert "Summaries were not used" in out.read_text(encoding="utf-8")


def test_unrecognized_input_is_listed_not_fatal(full, tmp_path):
    stray = full / "notes.txt"
    stray.write_text("free text", encoding="utf-8")
    out = tmp_path / "r.html"
    assert cli.main([*args(full), "--input", str(stray), "--out", str(out)]) == 0
    assert "notes.txt" in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(("mask", "expected"), [(0o022, 0o644), (0o077, 0o600), (0o002, 0o664)])
def test_report_mode_follows_the_umask(full, tmp_path, mask, expected):
    out = tmp_path / "r.html"
    old = os.umask(mask)
    try:
        assert cli.main([*args(full, ["stack.json"]), "--out", str(out)]) == 0
    finally:
        os.umask(old)
    assert stat.S_IMODE(out.stat().st_mode) == expected


def test_rerun_resets_the_mode_of_an_existing_report(full, tmp_path):
    out = tmp_path / "r.html"
    out.write_text("old", encoding="utf-8")
    out.chmod(0o600)
    old = os.umask(0o022)
    try:
        assert cli.main([*args(full, ["stack.json"]), "--out", str(out)]) == 0
    finally:
        os.umask(old)
    assert stat.S_IMODE(out.stat().st_mode) == 0o644


def test_check_summaries_with_a_missing_file_exits_1(full, tmp_path, capsys):
    before = set(tmp_path.iterdir())
    argv = [*args(full, ["stack.json"]), "--summaries", str(tmp_path / "missing.json"), "--check-summaries"]
    assert cli.main(argv) == 1
    assert "cannot read summaries" in json.loads(capsys.readouterr().err)["errors"][0]
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("flag", ["--bogus", "--no-open", "--schema-dir"])
def test_unknown_flags_exit_2(full, tmp_path, capsys, flag):
    out = tmp_path / "r.html"
    assert cli.main([*args(full, ["stack.json"]), "--out", str(out), flag]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "unrecognized arguments" in json.loads(err[0])["error"]
    assert not out.exists()


def test_help_states_exit_codes_and_the_traceback_variable(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "RUN_REPORT_TRACEBACK" in out and "Exit 1" in out and "Exit 2" in out


def test_usage_errors_print_no_traceback_even_when_asked(monkeypatch, capsys):
    monkeypatch.setenv("RUN_REPORT_TRACEBACK", "1")
    assert cli.main(["--bogus"]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "Traceback" not in err[0] and "usage" in json.loads(err[0])["error"]
