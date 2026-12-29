"""The project_report.py command line: target and run, run-found inputs, the run's report, summaries and browser."""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
import runfiles

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, SUMMARIES, Document, copy_full, new_run, write_config
from runfiles_fixtures import foreign, install, plant


@pytest.fixture(autouse=True)
def _no_traceback_variable(monkeypatch):
    monkeypatch.delenv("RUN_REPORT_TRACEBACK", raising=False)


@pytest.fixture(autouse=True)
def tick(monkeypatch):
    """Each run starts one second after the last, so ids sort in the order the test opens them."""
    clock = {"now": datetime(2026, 12, 6, 14, 0, 0, tzinfo=UTC)}

    def now():
        clock["now"] += timedelta(seconds=1)
        return clock["now"]

    monkeypatch.setattr(runfiles, "_now", now)


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "project"
    path.mkdir()
    return path


@pytest.fixture
def full(target):
    return copy_full(new_run(target))


def report(run, *extra):
    return cli.main([str(run.target), "--run", run.run_id, *extra])


def page_of(run) -> Path:
    return runfiles.sealed_path(run, "run-report.html")


def error_of(capsys) -> str:
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    return json.loads(err)["error"]


def draft_summaries(run, source: Path = FULL / "summaries.json", **override) -> Path:
    document = json.loads(source.read_text(encoding="utf-8"))
    document.update({"run_id": run.run_id, **override})
    path = runfiles.claim_draft(run, "summaries.json")
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def input_rows(run) -> dict[str, list[str]]:
    page = Document(page_of(run).read_text(encoding="utf-8"))
    table = next(t for t in page.root.all("table") if [th.text for th in t.all("th")][:3] == ["File", "Kind", "Run"])
    return {r.all("td")[0].text: [td.text for td in r.all("td")] for r in table.all("tr") if r.all("td")}


def test_renders_the_full_set_into_the_run(full, capsys):
    assert report(full) == 0
    stdout = capsys.readouterr().out
    page = page_of(full)
    assert page.name == f"run-report.{full.run_id}.html" and page.parent == full.directory
    assert f"Report saved: {page}" in stdout and "Browser: not requested" in stdout
    assert page.read_text(encoding="utf-8").lower().startswith("<!doctype html>")


@pytest.mark.parametrize("flag", ["--input", "--schema", "--openapi", "--summaries", "--out"])
def test_the_report_takes_only_target_and_run(full, capsys, flag):
    assert report(full, flag, "x") == 2
    assert "unrecognized arguments" in error_of(capsys) and not page_of(full).exists()


def test_inputs_are_the_runs_sealed_contracts(target):
    run = new_run(target)
    for name in ("stack.json", "docs.json", "personas.json", "topology.json", "synthesis.json"):
        install(run, name, FULL / name)
    draft = runfiles.claim_draft(run, "journeys.json")  # a draft is never read
    draft.write_text("{", encoding="utf-8")
    (runfiles.scratch(run, "x") / "resilience.json").write_text("{", encoding="utf-8")  # nor scratch
    assert report(run) == 0
    assert set(input_rows(run)) == {"stack.json", "docs.json", "personas.json", "topology.json", "synthesis.json"}


def test_a_contract_of_another_run_is_rejected(target, capsys):
    other = copy_full(new_run(target), ["topology.json"])
    run = copy_full(new_run(target), ["stack.json"])
    foreign(run, other, "topology.json")
    assert report(run) == 2
    message = error_of(capsys)
    assert run.run_id in message and other.run_id in message
    assert not page_of(run).exists()


def test_a_contract_with_no_run_id_is_rejected(target, capsys):
    run = new_run(target)
    plant(run, "stack.json", (FULL / "stack.json").read_text(encoding="utf-8"))
    assert report(run) == 2
    assert "no run_id" in error_of(capsys)


def test_schemas_come_from_plugin_records(target):
    run = copy_full(new_run(target), ["stack.json", "scenarios.json"])
    assert report(run) == 0
    assert {k: v[3] for k, v in input_rows(run).items()} == {"stack.json": "validated", "scenarios.json": "validated"}
    (run.directory / f"plugin.test-integration.{run.run_id}.json").unlink()
    assert report(run) == 0
    assert {k: v[3] for k, v in input_rows(run).items()} == {
        "stack.json": "validated",
        "scenarios.json": "not validated",
    }


def test_a_schema_violation_is_exit_2_and_keeps_the_old_report(target, capsys):
    run = copy_full(new_run(target), ["stack.json"])
    assert report(run) == 0
    before = page_of(run).read_bytes()
    document = json.loads(runfiles.sealed_path(run, "stack.json").read_text())
    document["primary_language"] = 5
    plant(run, "stack.json", json.dumps(document))
    assert report(run) == 2
    assert "primary_language" in error_of(capsys)
    assert page_of(run).read_bytes() == before


def test_a_malformed_contract_is_exit_2(target, capsys):
    run = copy_full(new_run(target), ["stack.json"])
    plant(run, "stack.json", "{")
    assert report(run) == 2
    assert "not valid JSON" in error_of(capsys)


def test_the_specs_come_from_local_config(target, capsys):
    run = copy_full(new_run(target), ["stack.json", "openapi.json", "shop.arazzo.yaml"])
    assert report(run) == 0
    assert {"openapi.json", "shop.arazzo.yaml"} <= set(input_rows(run))
    config = target / ".local" / "openapi" / "config.yaml"
    config.unlink()  # absent: the report renders without the API views
    assert report(run) == 0
    assert not {"openapi.json", "shop.arazzo.yaml"} & set(input_rows(run))
    write_config(target, openapi_spec="gone.json")  # naming a missing file
    assert report(run) == 2
    message = error_of(capsys)
    assert "openapi_spec" in message and "gone.json" in message


@pytest.mark.parametrize("value", ["../outside.json", "/etc/hosts"])
def test_a_spec_outside_the_repository_is_refused(target, capsys, value):
    run = copy_full(new_run(target), ["stack.json"])
    write_config(target, openapi_spec=value)
    assert report(run) == 2
    assert "outside the repository" in error_of(capsys)


def test_the_specs_resolve_from_the_git_top_level_for_a_subdirectory_target(tmp_path):
    repo = tmp_path / "repo"
    service = repo / "services" / "shop"
    service.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    run = copy_full(new_run(service), ["stack.json"])
    shutil.copyfile(FULL / "openapi.json", repo / "openapi.json")  # at the top level, not under the target
    write_config(repo, openapi_spec="openapi.json")
    assert run.target == service.resolve()
    assert report(run) == 0
    assert "openapi.json" in input_rows(run)


@pytest.mark.parametrize("value", ["../outside.json", "a/../../outside.json"])
def test_a_spec_leaving_the_top_level_of_a_subdirectory_target_is_refused(tmp_path, capsys, value):
    repo = tmp_path / "repo"
    service = repo / "services" / "shop"
    service.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    shutil.copyfile(FULL / "openapi.json", tmp_path / "outside.json")
    run = copy_full(new_run(service), ["stack.json"])
    write_config(repo, openapi_spec=value)
    capsys.readouterr()  # the note about the run database, which this repository does not ignore
    assert report(run) == 2
    assert "outside the repository" in error_of(capsys)


def test_a_spec_symlink_pointing_outside_the_repository_is_refused(target, tmp_path, capsys):
    outside = tmp_path / "outside.json"
    shutil.copyfile(FULL / "openapi.json", outside)
    run = copy_full(new_run(target), ["stack.json"])
    (target / "linked.json").symlink_to(outside)
    write_config(target, openapi_spec="linked.json")
    assert report(run) == 2
    assert "outside the repository" in error_of(capsys)


def test_a_missing_arazzo_file_is_a_note_not_an_error(target):
    run = copy_full(new_run(target), ["stack.json"])
    write_config(target, arazzo_spec="arazzo.yaml")  # init's default, before arazzo has written it
    assert report(run) == 0
    assert "arazzo.yaml is named in config.yaml but does not exist" in page_of(run).read_text(encoding="utf-8")


def test_the_plan_of_this_run_is_included(target):
    run, other = new_run(target), new_run(target)
    copy_full(other, ["chaos-plan.json"])
    copy_full(run, ["stack.json", "chaos-plan.json"])
    assert report(run) == 0
    rows = input_rows(run)
    assert rows["chaos-plan.json"][2] == run.run_id
    assert report(copy_full(new_run(target), ["stack.json"])) == 0  # a run without a plan of its own gets none


def test_another_runs_plan_under_this_runs_name_is_rejected(target, capsys):
    other = copy_full(new_run(target), ["chaos-plan.json"])
    run = copy_full(new_run(target), ["stack.json"])
    runfiles.project_path(target, "chaos-plan.json", run.run_id).write_bytes(
        runfiles.project_path(target, "chaos-plan.json", other.run_id).read_bytes()
    )
    assert report(run) == 2
    message = error_of(capsys)
    assert run.run_id in message and other.run_id in message


def test_latest_is_exempt_from_the_own_output_filter(target, capsys):
    older = copy_full(new_run(target), ["stack.json"])
    newest = copy_full(new_run(target), ["docs.json"])
    assert cli.main([str(target)]) == 0
    assert page_of(newest).is_file() and not page_of(older).exists()
    first = page_of(newest).read_bytes()
    capsys.readouterr()
    assert cli.main([str(target), "--run", "latest"]) == 0  # the newest run already holds run-report.html
    assert f"Report saved: {page_of(newest)}" in capsys.readouterr().out
    assert page_of(newest).read_bytes() == first and not page_of(older).exists()


def test_a_run_of_no_inputs_is_exit_2(target, capsys):
    run = new_run(target)
    assert report(run) == 2
    assert "holds no sealed contract" in error_of(capsys)


def test_the_inputs_table_prints_run_ids(full):
    assert report(full) == 0
    text = page_of(full).read_text(encoding="utf-8")
    rows = input_rows(full)
    assert rows["stack.json"][2] == full.run_id and rows["openapi.json"][2] == "none"
    assert not re.search(r"\b[0-9a-f]{64}\b", text)
    assert "SHA-256" not in text


def test_summaries_are_checked_then_sealed(full, capsys):
    path = draft_summaries(full)
    assert cli.main([str(full.target), "--run", full.run_id, "--check-summaries"]) == 0
    assert json.loads(capsys.readouterr().out) == {"summaries": "valid", "unresolved_cites": []}
    assert not path.exists() and runfiles.sealed_path(full, "summaries.json").is_file()
    assert report(full) == 0
    assert "Summaries were not used" not in page_of(full).read_text(encoding="utf-8")


def test_checking_sealed_summaries_again_changes_nothing(full, capsys):
    draft_summaries(full)
    assert report(full, "--check-summaries") == 0
    sealed = runfiles.sealed_path(full, "summaries.json")
    first = sealed.read_bytes()
    capsys.readouterr()
    assert report(full, "--check-summaries") == 0  # a second run: nothing to claim, the sealed file is re-validated
    assert json.loads(capsys.readouterr().out)["summaries"] == "valid"
    assert sealed.read_bytes() == first and not runfiles.draft_path(full, "summaries.json").exists()


def test_an_invalid_summaries_draft_stays_a_draft(full, capsys):
    bad = draft_summaries(full, SUMMARIES / "malformed.json")
    assert report(full, "--check-summaries") == 1
    errors = json.loads(capsys.readouterr().err)["errors"]
    assert errors and all(isinstance(item, str) for item in errors)
    assert bad.is_file() and not runfiles.sealed_path(full, "summaries.json").exists()


def test_a_summaries_draft_of_another_run_stays_a_draft(full, capsys):
    other = new_run(full.target)
    path = draft_summaries(full, run_id=other.run_id)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["run_id"] = other.run_id
    path.write_text(json.dumps(document), encoding="utf-8")
    assert report(full, "--check-summaries") == 1
    errors = json.loads(capsys.readouterr().err)["errors"]
    assert full.run_id in errors[0] and other.run_id in errors[0]
    assert path.is_file()


def test_unresolved_cites_are_listed_and_the_draft_still_seals(full, capsys):
    draft_summaries(full, SUMMARIES / "bad-cite.json")
    assert report(full, "--check-summaries") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["summaries"] == "valid" and len(result["unresolved_cites"]) == 2


def test_check_summaries_seals_the_bytes_it_validated(full, monkeypatch, capsys):
    draft = draft_summaries(full)
    validated = draft.read_text(encoding="utf-8")
    real = cli.unresolved_cites

    def cites_then_swap(*args, **kwargs):
        found = real(*args, **kwargs)
        draft.write_text(json.dumps({"run_id": full.run_id, "swapped": True}), encoding="utf-8")
        return found

    monkeypatch.setattr(cli, "unresolved_cites", cites_then_swap)
    assert report(full, "--check-summaries") == 0, capsys.readouterr()
    assert runfiles.sealed_path(full, "summaries.json").read_text(encoding="utf-8") == validated
    assert not draft.exists()


def test_check_summaries_returns_the_error_when_the_first_read_fails(full, monkeypatch, capsys):
    draft_summaries(full)

    real, calls = cli.runfiles.read_regular_text, []

    def unreadable(path):  # fails once; a re-read by the schema check would succeed
        calls.append(path)
        if len(calls) == 1:
            raise OSError("disk error")
        return real(path)

    def never(*args, **kwargs):
        raise AssertionError("an unread document must not be checked or sealed")

    monkeypatch.setattr(cli.runfiles, "read_regular_text", unreadable)
    monkeypatch.setattr(cli.runfiles, "check_document", never)
    monkeypatch.setattr(cli.runfiles, "seal", never)
    assert report(full, "--check-summaries") == 1
    assert "disk error" in json.loads(capsys.readouterr().err)["errors"][0]


def test_check_summaries_without_a_draft_exits_1(full, capsys):
    assert report(full, "--check-summaries") == 1
    assert "no draft summaries" in json.loads(capsys.readouterr().err)["errors"][0]


def test_a_draft_summaries_file_is_never_rendered(full):
    draft_summaries(full)
    assert report(full) == 0
    assert "Summaries were not used" not in page_of(full).read_text(encoding="utf-8")
    assert "summaries" not in {k.split(".")[0] for k in input_rows(full)}


def test_a_summaries_draft_that_is_a_fifo_is_refused_without_blocking(full, capsys):
    path = draft_summaries(full)
    path.unlink()
    os.mkfifo(path)

    def _timeout(*_):
        raise TimeoutError("read blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        assert report(full, "--check-summaries") == 1
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert "not a regular file" in json.loads(capsys.readouterr().err)["errors"][0]


def test_sealed_summaries_of_another_run_are_rejected(full, capsys):
    other = new_run(full.target)
    install(other, "summaries.json", FULL / "summaries.json")
    foreign(full, other, "summaries.json")
    assert report(full) == 2
    message = error_of(capsys)
    assert full.run_id in message and other.run_id in message


def test_malformed_sealed_summaries_still_render(full):
    install(full, "summaries.json", SUMMARIES / "malformed.json")
    assert report(full) == 0
    assert "Summaries were not used" in page_of(full).read_text(encoding="utf-8")


def test_a_run_id_that_is_a_path_is_refused(full, capsys):
    for bad in ("../x", "/tmp/x", "", "20261206T141503Z-3FA9C1"):
        assert cli.main([str(full.target), "--run", bad]) == 2
        assert error_of(capsys)


def test_a_run_of_another_target_is_refused(full, tmp_path, capsys):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert cli.main([str(elsewhere), "--run", full.run_id]) == 2
    assert "belongs to" in error_of(capsys)


@pytest.mark.parametrize("result", [True, False, RuntimeError("opener denied")])
def test_browser_open_success_failure_and_no_open(target, monkeypatch, capsys, result):
    run = copy_full(new_run(target), ["stack.json"])
    out = page_of(run)

    def open_saved(uri):
        assert out.is_file() and "<!doctype html>" in out.read_text(encoding="utf-8").lower()
        assert uri == out.as_uri()
        if isinstance(result, Exception):
            raise result
        return result

    opener = Mock(side_effect=open_saved)
    monkeypatch.setattr(cli.webbrowser, "open", opener)
    assert report(run) == 0
    opener.assert_not_called()
    capsys.readouterr()
    assert report(run, "--open") == 0
    opener.assert_called_once_with(out.as_uri())
    captured = capsys.readouterr()
    assert str(out) in captured.out
    assert ("warning" in captured.err.lower()) is (result is not True)


def test_a_failed_render_never_opens_the_browser(target, monkeypatch, capsys):
    opener = Mock()
    monkeypatch.setattr(cli.webbrowser, "open", opener)
    run = copy_full(new_run(target), ["stack.json"])
    plant(run, "stack.json", "{")
    assert report(run, "--open") == 2
    opener.assert_not_called()


def test_the_report_is_replaced_in_place_and_owner_only(full):
    assert report(full) == 0
    first = page_of(full).stat().st_ino
    assert report(full) == 0
    assert page_of(full).is_file() and stat.S_IMODE(page_of(full).stat().st_mode) == 0o600
    assert list(full.directory.glob("run-report.*.html")) == [page_of(full)] and first


@pytest.mark.parametrize("flag", ["--bogus", "--no-open", "--schema-dir"])
def test_unknown_flags_exit_2(full, capsys, flag):
    assert report(full, flag) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "unrecognized arguments" in json.loads(err[0])["error"]
    assert not page_of(full).exists()


def test_help_states_exit_codes_and_the_traceback_variable(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "RUN_REPORT_TRACEBACK" in out and "Exit 1" in out and "Exit 2" in out


def test_usage_errors_print_no_traceback_even_when_asked(monkeypatch, capsys):
    monkeypatch.setenv("RUN_REPORT_TRACEBACK", "1")
    assert cli.main(["--bogus"]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "Traceback" not in err[0] and "usage" in json.loads(err[0])["error"]


def test_latest_reports_on_the_newest_run_that_holds_a_contract(target):
    older = copy_full(new_run(target), ["stack.json"])
    scratch_only = runfiles.open_run(target, skill="test-api-fuzzing:run")
    runfiles.scratch(scratch_only, "run")
    assert cli.main([str(target), "--run", "latest"]) == 0
    assert page_of(older).is_file() and not page_of(scratch_only).exists()
