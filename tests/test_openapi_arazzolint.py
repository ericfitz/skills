# tests/test_openapi_arazzolint.py
"""arazzo_lint.py: known auth-header noise is separated from every other vacuum finding, fail-closed."""

import copy
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "test-api-workflows" / "scripts" / "arazzo_lint.py"
sys.path.insert(0, str(SCRIPT.parent))

import arazzo_lint

FIXTURES = REPO / "tests" / "fixtures" / "arazzo_auth_lint"
OPENAPI = FIXTURES / "openapi.yaml"
MIXED = FIXTURES / "mixed.arazzo.yaml"
MIXED_REPORT = FIXTURES / "mixed.vacuum.json"
NOISE_ONLY = FIXTURES / "noise-only.arazzo.yaml"
NOISE_ONLY_REPORT = FIXTURES / "noise-only.vacuum.json"

GROUPS = [
    {"scheme": "bearerAuth", "header": "Authorization", "count": 2},
    {"scheme": "apiKeyAuth", "header": "X-Api-Key", "count": 1},
]
# The recorded mixed report, by finding index: which are known noise.
MIXED_NOISE_INDEXES = [1, 4, 5]


def _yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _report(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _classify(findings, arazzo=None, openapi=None):
    arazzo = _yaml(MIXED) if arazzo is None else arazzo
    openapi = _yaml(OPENAPI) if openapi is None else openapi
    return arazzo_lint.classify(findings, arazzo, openapi, MIXED.name)


def _bearer_finding():
    """The recorded finding on create-order's Authorization header (known noise as recorded)."""
    return copy.deepcopy(_report(MIXED_REPORT)[1])


def _cli(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env, timeout=60
    )


def _error(proc):
    """The single {"error": ...} line a failed run prints on stderr."""
    assert proc.stdout == ""
    lines = proc.stderr.strip().splitlines()
    assert len(lines) == 1, proc.stderr
    return json.loads(lines[0])["error"]


# ---- recorded vacuum 0.43.0 output


def test_recorded_mixed_report_separates_noise_from_other_findings():
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", MIXED_REPORT)
    assert proc.returncode == 1, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["validator"] == "vacuum"
    assert summary["total"] == 8
    assert summary["known_noise"] == {"count": 3, "groups": GROUPS}
    assert summary["other"]["count"] == 5
    assert summary["other"]["by_rule"] == {
        "arazzo-info-summary": 1,
        "arazzo-parameter": 3,
        "arazzo-step-description": 1,
    }
    assert [(f["code"], f["severity"], f["line"]) for f in summary["other"]["findings"]] == [
        ("arazzo-info-summary", "hint", 1),
        ("arazzo-parameter", "error", 29),
        ("arazzo-step-description", "warn", 40),
        ("arazzo-parameter", "error", 58),
        ("arazzo-parameter", "error", 67),
    ]
    assert summary["notes"] == []
    assert summary["clean"] is False


def test_recorded_noise_only_report_is_clean():
    proc = _cli("--arazzo", NOISE_ONLY, "--openapi", OPENAPI, "--report", NOISE_ONLY_REPORT)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["total"] == 3
    assert summary["known_noise"] == {"count": 3, "groups": GROUPS}
    assert summary["other"] == {"count": 0, "by_rule": {}, "listed": 0, "findings": []}
    assert summary["clean"] is True


def test_empty_report_is_clean(tmp_path):
    report = tmp_path / "empty.json"
    report.write_text("[]", encoding="utf-8")
    proc = _cli("--arazzo", NOISE_ONLY, "--openapi", OPENAPI, "--report", report)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert (summary["total"], summary["known_noise"]["count"], summary["clean"]) == (0, 0, True)


def test_recorded_mixed_classification_by_index():
    findings = _report(MIXED_REPORT)
    noise, other = _classify(findings)
    assert [findings.index(f) for f, _scheme, _header in noise] == MIXED_NOISE_INDEXES
    assert [findings.index(f) for f in other] == [0, 2, 3, 6, 7]


# ---- fail-closed: anything not positively attributed is "other"


def test_header_on_operation_with_empty_security_is_other():
    # check-health targets getHealth (security: []), recorded finding index 7
    noise, other = _classify([_report(MIXED_REPORT)[7]])
    assert (len(noise), len(other)) == (0, 1)


def test_header_of_a_scheme_the_operation_does_not_use_is_other():
    # list-reports targets listReports (apiKeyAuth only); its Authorization header is index 6
    noise, other = _classify([_report(MIXED_REPORT)[6]])
    assert (len(noise), len(other)) == (0, 1)


def test_non_auth_header_is_other():
    noise, other = _classify([_report(MIXED_REPORT)[2]])  # X-Trace
    assert (len(noise), len(other)) == (0, 1)


def _mut_code(f, arazzo, openapi):
    f["code"] = "arazzo-reference"


def _mut_message_location(f, arazzo, openapi):
    f["message"] = 'parameter "authorization" in query is not declared by the target operation'


def _mut_message_text(f, arazzo, openapi):
    f["message"] = 'parameter "authorization" in header has an invalid value'


def _mut_message_name(f, arazzo, openapi):
    f["message"] = 'parameter "x-other" in header is not declared by the target operation'


def _mut_path_out_of_range(f, arazzo, openapi):
    f["path"][5] = 99


def _mut_path_shape(f, arazzo, openapi):
    f["path"] = ["info", "title"]


def _mut_source(f, arazzo, openapi):
    f["source"] = "openapi.yaml"


def _mut_param_in_query(f, arazzo, openapi):
    arazzo["workflows"][0]["steps"][0]["parameters"][0]["in"] = "query"


def _mut_unknown_operation(f, arazzo, openapi):
    arazzo["workflows"][0]["steps"][0]["operationId"] = "noSuchOperation"


def _mut_duplicate_operation_id(f, arazzo, openapi):
    openapi["paths"]["/health"]["get"]["operationId"] = "createOrder"


def _mut_step_targets_a_workflow(f, arazzo, openapi):
    step = arazzo["workflows"][0]["steps"][0]
    del step["operationId"]
    step["workflowId"] = "place-order"


def _mut_bad_operation_path(f, arazzo, openapi):
    step = arazzo["workflows"][0]["steps"][0]
    del step["operationId"]
    step["operationPath"] = "https://api.example.test/openapi.yaml#/paths/~1orders/post"


def _mut_qualified_id_names_another_source(f, arazzo, openapi):
    arazzo["workflows"][0]["steps"][0]["operationId"] = "$sourceDescriptions.bogus.createOrder"


def _mut_operation_path_names_another_source(f, arazzo, openapi):
    step = arazzo["workflows"][0]["steps"][0]
    del step["operationId"]
    step["operationPath"] = "{$sourceDescriptions.bogus.url}#/paths/~1orders/post"


def _mut_source_is_an_arazzo_document(f, arazzo, openapi):
    arazzo["sourceDescriptions"][0]["type"] = "arazzo"


def _mut_two_sources(f, arazzo, openapi):
    arazzo["sourceDescriptions"].append({"name": "other", "url": "other.yaml", "type": "openapi"})


def _mut_no_security_schemes(f, arazzo, openapi):
    del openapi["components"]


def _mut_swagger_2(f, arazzo, openapi):
    openapi["securityDefinitions"] = {"bearerAuth": {"type": "basic"}}
    del openapi["components"]


def _scheme(**fields):
    def mutate(f, arazzo, openapi):
        openapi["components"]["securitySchemes"]["bearerAuth"] = fields

    return mutate


OTHER_CASES = [
    _mut_code,
    _mut_message_location,
    _mut_message_text,
    _mut_message_name,
    _mut_path_out_of_range,
    _mut_path_shape,
    _mut_source,
    _mut_param_in_query,
    _mut_unknown_operation,
    _mut_duplicate_operation_id,
    _mut_step_targets_a_workflow,
    _mut_bad_operation_path,
    _mut_qualified_id_names_another_source,
    _mut_operation_path_names_another_source,
    _mut_source_is_an_arazzo_document,
    _mut_two_sources,
    _mut_no_security_schemes,
    _mut_swagger_2,
    _scheme(type="saml"),
    _scheme(type="http", scheme="digest"),
    _scheme(type="apiKey", **{"in": "query"}, name="Authorization"),
    _scheme(type="apiKey", **{"in": "cookie"}, name="Authorization"),
    _scheme(type="mutualTLS"),
    _scheme(**{"$ref": "#/components/securitySchemes/apiKeyAuth"}),
]


@pytest.mark.parametrize("mutate", OTHER_CASES, ids=lambda m: getattr(m, "__name__", "scheme").lstrip("_"))
def test_anything_not_positively_attributed_is_other(mutate):
    finding, arazzo, openapi = _bearer_finding(), _yaml(MIXED), _yaml(OPENAPI)
    assert len(_classify([finding], arazzo, openapi)[0]) == 1  # baseline: known noise before the mutation
    mutate(finding, arazzo, openapi)
    noise, other = _classify([finding], arazzo, openapi)
    assert (len(noise), len(other)) == (0, 1)


def _keep_basic(f, arazzo, openapi):
    openapi["components"]["securitySchemes"]["bearerAuth"] = {"type": "http", "scheme": "basic"}


def _keep_scheme_case(f, arazzo, openapi):
    openapi["components"]["securitySchemes"]["bearerAuth"]["scheme"] = "Bearer"


def _keep_oauth2(f, arazzo, openapi):
    openapi["components"]["securitySchemes"]["bearerAuth"] = {"type": "oauth2", "flows": {}}


def _keep_openid_connect(f, arazzo, openapi):
    openapi["components"]["securitySchemes"]["bearerAuth"] = {
        "type": "openIdConnect",
        "openIdConnectUrl": "https://id.example.test",
    }


def _keep_qualified_operation_id(f, arazzo, openapi):
    arazzo["workflows"][0]["steps"][0]["operationId"] = "$sourceDescriptions.api.createOrder"


def _keep_operation_path(f, arazzo, openapi):
    step = arazzo["workflows"][0]["steps"][0]
    del step["operationId"]
    step["operationPath"] = "{$sourceDescriptions.api.url}#/paths/~1orders/post"


def _keep_operation_level_security(f, arazzo, openapi):
    del openapi["security"]
    openapi["paths"]["/orders"]["post"]["security"] = [{"apiKeyAuth": []}, {"bearerAuth": []}]


def _keep_no_source_field(f, arazzo, openapi):
    del f["source"]


def _keep_source_with_directory(f, arazzo, openapi):
    f["source"] = "api/" + MIXED.name


@pytest.mark.parametrize(
    "mutate",
    [
        _keep_basic,
        _keep_scheme_case,
        _keep_oauth2,
        _keep_openid_connect,
        _keep_qualified_operation_id,
        _keep_operation_path,
        _keep_operation_level_security,
        _keep_no_source_field,
        _keep_source_with_directory,
    ],
    ids=lambda m: m.__name__.lstrip("_"),
)
def test_supported_variants_stay_known_noise(mutate):
    finding, arazzo, openapi = _bearer_finding(), _yaml(MIXED), _yaml(OPENAPI)
    mutate(finding, arazzo, openapi)
    noise, other = _classify([finding], arazzo, openapi)
    assert other == []
    assert [(scheme, header) for _f, scheme, header in noise] == [("bearerAuth", "Authorization")]


def test_header_name_is_matched_case_insensitively():
    # noise-only.arazzo.yaml spells fetch-order's header "authorization"
    findings = _report(NOISE_ONLY_REPORT)
    noise, other = arazzo_lint.classify(findings, _yaml(NOISE_ONLY), _yaml(OPENAPI), NOISE_ONLY.name)
    assert other == []
    assert [header for _f, _scheme, header in noise] == ["Authorization", "Authorization", "X-Api-Key"]


def test_two_schemes_on_one_header_are_both_named():
    finding, arazzo, openapi = _bearer_finding(), _yaml(MIXED), _yaml(OPENAPI)
    openapi["components"]["securitySchemes"]["basicAuth"] = {"type": "http", "scheme": "basic"}
    openapi["security"] = [{"bearerAuth": []}, {"basicAuth": []}]
    noise, _other = _classify([finding], arazzo, openapi)
    assert [(scheme, header) for _f, scheme, header in noise] == [("basicAuth, bearerAuth", "Authorization")]


def test_two_source_descriptions_skip_classification_and_say_so(tmp_path):
    arazzo = _yaml(NOISE_ONLY)
    arazzo["sourceDescriptions"].append({"name": "other", "url": "other.yaml", "type": "openapi"})
    doc = tmp_path / NOISE_ONLY.name
    doc.write_text(yaml.safe_dump(arazzo), encoding="utf-8")
    proc = _cli("--arazzo", doc, "--openapi", OPENAPI, "--report", NOISE_ONLY_REPORT)
    assert proc.returncode == 1
    summary = json.loads(proc.stdout)
    assert summary["known_noise"]["count"] == 0 and summary["other"]["count"] == 3
    assert summary["notes"] == ["auth classification skipped: 2 source descriptions declared, exactly 1 required"]


# ---- output volume and --out


def test_other_findings_are_listed_up_to_the_cap(tmp_path):
    findings = [dict(_report(MIXED_REPORT)[2]) for _ in range(25)]
    report = tmp_path / "many.json"
    report.write_text(json.dumps(findings), encoding="utf-8")
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", report)
    summary = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert (summary["other"]["count"], summary["other"]["listed"], len(summary["other"]["findings"])) == (25, 20, 20)


def test_out_holds_every_classified_finding_and_a_second_run_replaces_it(tmp_path):
    out = tmp_path / "detail.json"
    for _ in range(2):
        proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", MIXED_REPORT, "--out", out)
        assert proc.returncode == 1, proc.stderr
        detail = json.loads(out.read_text(encoding="utf-8"))
        assert [(f["line"], f["scheme"], f["header"]) for f in detail["known_noise"]] == [
            (26, "bearerAuth", "Authorization"),
            (43, "bearerAuth", "Authorization"),
            (55, "apiKeyAuth", "X-Api-Key"),
        ]
        assert len(detail["other"]) == 5


def test_out_in_a_missing_directory_is_refused(tmp_path):
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", MIXED_REPORT, "--out", tmp_path / "no" / "d.json")
    assert proc.returncode == 2
    assert "--out: directory" in _error(proc) and "does not exist" in _error(proc)


# ---- final-review fixes (#143)


def _mixed_copy(tmp_path, openapi_name="openapi.yaml", openapi=None, arazzo=None):
    """The mixed Arazzo document next to a spec copy, so its relative source url resolves."""
    spec = tmp_path / openapi_name
    spec.write_text(yaml.safe_dump(_yaml(OPENAPI) if openapi is None else openapi), encoding="utf-8")
    doc = tmp_path / MIXED.name
    doc.write_text(yaml.safe_dump(_yaml(MIXED) if arazzo is None else arazzo), encoding="utf-8")
    return doc, spec


def test_matching_spec_copy_keeps_classification(tmp_path):
    doc, spec = _mixed_copy(tmp_path)
    proc = _cli("--arazzo", doc, "--openapi", spec, "--report", MIXED_REPORT)
    summary = json.loads(proc.stdout)
    assert (summary["known_noise"]["count"], summary["notes"]) == (3, [])


def test_source_url_that_is_not_the_openapi_file_skips_classification(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    spec = other / "spec-copy.yaml"
    openapi = _yaml(OPENAPI)
    openapi["paths"]["/health"]["get"].pop("security", None)  # a copy that differs from the real target
    spec.write_text(yaml.safe_dump(openapi), encoding="utf-8")
    doc, _unused = _mixed_copy(tmp_path)
    proc = _cli("--arazzo", doc, "--openapi", spec, "--report", MIXED_REPORT)
    summary = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert (summary["known_noise"]["count"], summary["other"]["count"]) == (0, 8)
    assert len(summary["notes"]) == 1 and "openapi.yaml" in summary["notes"][0] and "--openapi" in summary["notes"][0]


def test_missing_source_file_skips_classification(tmp_path):
    doc, spec = _mixed_copy(tmp_path)
    spec.rename(tmp_path / "renamed.yaml")
    proc = _cli("--arazzo", doc, "--openapi", tmp_path / "renamed.yaml", "--report", MIXED_REPORT)
    summary = json.loads(proc.stdout)
    assert summary["known_noise"]["count"] == 0 and len(summary["notes"]) == 1


@pytest.mark.parametrize("url", ["https://example.com/openapi.yaml", "http://example.com/o.yaml", "file:///x/o.yaml"])
def test_remote_source_url_skips_classification(tmp_path, url):
    arazzo = _yaml(MIXED)
    arazzo["sourceDescriptions"][0]["url"] = url
    doc, spec = _mixed_copy(tmp_path, arazzo=arazzo)
    proc = _cli("--arazzo", doc, "--openapi", spec, "--report", MIXED_REPORT)
    summary = json.loads(proc.stdout)
    assert (summary["known_noise"]["count"], summary["other"]["count"]) == (0, 8)
    assert len(summary["notes"]) == 1 and "remote" in summary["notes"][0]


def test_single_non_openapi_source_says_why_it_skipped(tmp_path):
    arazzo = _yaml(MIXED)
    arazzo["sourceDescriptions"][0]["type"] = "arazzo"
    doc, spec = _mixed_copy(tmp_path, arazzo=arazzo)
    summary = json.loads(_cli("--arazzo", doc, "--openapi", spec, "--report", MIXED_REPORT).stdout)
    assert summary["known_noise"]["count"] == 0
    assert len(summary["notes"]) == 1 and "not an openapi source" in summary["notes"][0]


def test_non_utf8_report_is_exit_two(tmp_path):
    report = tmp_path / "bad.json"
    report.write_bytes(b"[\xff\xfe]")
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", report)
    assert proc.returncode == 2
    assert "cannot read --report" in _error(proc) and "Traceback" not in proc.stderr


def test_unexpected_exception_is_exit_two_with_one_json_line(monkeypatch, capsys):
    def boom(*_args):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(arazzo_lint, "classify", boom)
    code = arazzo_lint.main(["--arazzo", str(MIXED), "--openapi", str(OPENAPI), "--report", str(MIXED_REPORT)])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    assert json.loads(captured.err.strip())["error"] == "unexpected RuntimeError: kaboom"


@pytest.mark.parametrize("flag", ["--arazzo", "--openapi", "--report"])
def test_out_that_is_an_input_file_is_refused_and_left_intact(tmp_path, flag):
    doc, spec = _mixed_copy(tmp_path)
    report = tmp_path / "report.json"
    report.write_text(MIXED_REPORT.read_text(encoding="utf-8"), encoding="utf-8")
    paths = {"--arazzo": doc, "--openapi": spec, "--report": report}
    before = paths[flag].read_bytes()
    proc = _cli("--arazzo", doc, "--openapi", spec, "--report", report, "--out", paths[flag])
    assert proc.returncode == 2
    assert flag in _error(proc) and "input file" in _error(proc)
    assert paths[flag].read_bytes() == before


def test_out_that_is_an_input_file_via_another_path_is_refused(tmp_path):
    doc, spec = _mixed_copy(tmp_path)
    alias = tmp_path / "." / "openapi.yaml"
    proc = _cli("--arazzo", doc, "--openapi", spec, "--report", MIXED_REPORT, "--out", alias)
    assert proc.returncode == 2 and "--openapi" in _error(proc)


def test_failed_run_removes_the_previous_out_file(tmp_path):
    out = tmp_path / "detail.json"
    assert _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", MIXED_REPORT, "--out", out).returncode == 1
    assert out.exists()
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", bad, "--out", out)
    assert proc.returncode == 2
    assert not out.exists()


def test_out_that_exists_with_a_missing_report_is_a_cannot_read_report_error(tmp_path):
    out = tmp_path / "detail.json"
    out.write_text("previous", encoding="utf-8")
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", tmp_path / "nope.json", "--out", out)
    assert proc.returncode == 2
    assert _error(proc).startswith(f"cannot read --report {tmp_path / 'nope.json'}")
    assert out.read_text(encoding="utf-8") == "previous"


def test_input_validation_failure_keeps_the_previous_out_file(tmp_path):
    out = tmp_path / "detail.json"
    out.write_text("previous", encoding="utf-8")
    proc = _cli("--arazzo", tmp_path / "nope.yaml", "--openapi", OPENAPI, "--report", MIXED_REPORT, "--out", out)
    assert proc.returncode == 2
    assert out.read_text(encoding="utf-8") == "previous"


# ---- unrecognized input is rejected (exit 2, one JSON error line, nothing on stdout)


def _bad_reports():
    good = _report(MIXED_REPORT)[1]
    return {
        "not_json": ("{", "not JSON"),
        "object_not_array": (json.dumps({"results": []}), "expected a JSON array of findings, got dict"),
        "entry_not_object": (json.dumps(["x"]), "[0]: expected an object"),
        "code_missing": (json.dumps([{k: v for k, v in good.items() if k != "code"}]), "[0].code: expected"),
        "code_empty": (json.dumps([{**good, "code": ""}]), "[0].code: expected"),
        "message_missing": (json.dumps([{k: v for k, v in good.items() if k != "message"}]), "[0].message: expected"),
        "path_missing": (json.dumps([{k: v for k, v in good.items() if k != "path"}]), "[0].path: expected"),
        "path_is_string": (json.dumps([{**good, "path": "$.workflows[0]"}]), "[0].path: expected"),
        "path_holds_null": (json.dumps([{**good, "path": ["workflows", None]}]), "[0].path: expected"),
        "severity_missing": (
            json.dumps([{k: v for k, v in good.items() if k != "severity"}]),
            "[0].severity: unrecognized severity None",
        ),
        "severity_out_of_range": (json.dumps([{**good, "severity": 4}]), "[0].severity: unrecognized severity 4"),
        "severity_is_a_name": (
            json.dumps([{**good, "severity": "error"}]),
            "[0].severity: unrecognized severity 'error'",
        ),
        "severity_is_a_bool": (json.dumps([{**good, "severity": True}]), "[0].severity: unrecognized severity True"),
        "second_entry_bad": (json.dumps([good, {**good, "severity": 9}]), "[1].severity: unrecognized severity 9"),
    }


@pytest.mark.parametrize("case", sorted(_bad_reports()))
def test_unrecognized_report_is_rejected(tmp_path, case):
    text, needle = _bad_reports()[case]
    report = tmp_path / "report.json"
    report.write_text(text, encoding="utf-8")
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--report", report)
    assert proc.returncode == 2
    message = _error(proc)
    assert str(report) in message and needle in message


def test_unreadable_and_wrong_kind_documents_are_rejected(tmp_path):
    scalar = tmp_path / "scalar.yaml"
    scalar.write_text("just a string\n", encoding="utf-8")
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [1\n", encoding="utf-8")
    cases = [
        (("--arazzo", tmp_path / "nope.yaml", "--openapi", OPENAPI), "cannot read --arazzo"),
        (("--arazzo", MIXED, "--openapi", tmp_path / "nope.yaml"), "cannot read --openapi"),
        (("--arazzo", broken, "--openapi", OPENAPI), "cannot read --arazzo"),
        (("--arazzo", scalar, "--openapi", OPENAPI), "expected a mapping at the top level"),
        (("--arazzo", OPENAPI, "--openapi", OPENAPI), "not an Arazzo document (no workflows array)"),
        (("--arazzo", MIXED, "--openapi", MIXED), "not an OpenAPI document (no paths mapping)"),
        (("--arazzo", MIXED, "--openapi", OPENAPI, "--report", tmp_path / "nope.json"), "cannot read --report"),
    ]
    for args, needle in cases:
        proc = _cli(*args, "--report", MIXED_REPORT) if "--report" not in args else _cli(*args)
        assert proc.returncode == 2, args
        assert needle in _error(proc), args


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--arazzo", "a.yaml"),
        ("--openapi", "o.yaml"),
        ("--arazzo", "a.yaml", "--openapi", "o.yaml", "--bogus"),
        ("--arazzo", "a.yaml", "--openapi", "o.yaml", "extra"),
        ("--ara", "a.yaml", "--openapi", "o.yaml"),
    ],
)
def test_usage_errors_exit_two_without_a_traceback(args):
    proc = _cli(*args)
    assert proc.returncode == 2
    assert _error(proc).startswith("usage: ")
    assert "Traceback" not in proc.stderr


def test_empty_parser_error_message_does_not_crash(tmp_path, monkeypatch):
    def boom(_text):
        raise arazzo_lint.yaml.YAMLError()

    monkeypatch.setattr(arazzo_lint.yaml, "safe_load", boom)
    with pytest.raises(arazzo_lint.LintError, match=r"cannot read --arazzo .*: YAMLError"):
        arazzo_lint._load_document(MIXED, "--arazzo")


def test_out_directory_is_checked_before_vacuum_runs(tmp_path):
    # No vacuum on PATH: a late --out check would exit 3, the early one exits 2.
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, "--out", tmp_path / "no" / "d.json", env=env)
    assert proc.returncode == 2
    assert "--out: directory" in _error(proc)


def test_help_states_the_exit_code_table():
    proc = _cli("--help")
    assert proc.returncode == 0
    for needle in ("Exit codes:", "  0  ", "  1  ", "  2  ", "  3  "):
        assert needle in proc.stdout


# ---- running vacuum itself


def _stub_vacuum(tmp_path, body):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "vacuum"
    stub.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return {**os.environ, "PATH": str(bindir)}


def test_runs_vacuum_with_the_recorded_command_and_classifies_its_stdout(tmp_path):
    argv_file = tmp_path / "argv.txt"
    env = _stub_vacuum(tmp_path, f'printf "%s\\n" "$@" > "{argv_file}"\n/bin/cat "{MIXED_REPORT}"\n')
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, env=env)
    assert proc.returncode == 1, proc.stderr
    assert json.loads(proc.stdout)["known_noise"] == {"count": 3, "groups": GROUPS}
    assert argv_file.read_text(encoding="utf-8").splitlines() == [
        "lint",
        "-b",
        "-q",
        "--no-update-check",
        "--fail-severity",
        "none",
        "--format",
        "json",
        str(MIXED),
    ]


def test_vacuum_tool_error_is_exit_two_with_its_first_stderr_line(tmp_path):
    env = _stub_vacuum(tmp_path, 'echo "Unable to process spec: boom" >&2\necho "second line" >&2\nexit 2\n')
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, env=env)
    assert proc.returncode == 2
    assert _error(proc) == "vacuum exited 2: Unable to process spec: boom"


def test_vacuum_output_that_is_not_a_findings_array_is_exit_two(tmp_path):
    env = _stub_vacuum(tmp_path, 'echo "vacuuming..."\n')
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, env=env)
    assert proc.returncode == 2
    assert _error(proc).startswith("vacuum output: not JSON")


@pytest.mark.parametrize(
    "body",
    ["exit 0\n", "printf '['\n", 'echo "[]x"\n', 'echo "{}"\n'],
    ids=["empty-stdout", "truncated-json", "trailing-garbage", "object-not-array"],
)
def test_vacuum_exiting_zero_with_unusable_stdout_is_exit_two(tmp_path, body):
    env = _stub_vacuum(tmp_path, body)
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, env=env)
    assert proc.returncode == 2
    assert _error(proc).startswith("vacuum output: ")


def test_vacuum_timeout_is_exit_two_naming_the_timeout(tmp_path, monkeypatch, capsys):
    # exec: the stub is the sleeper itself, so the kill on timeout leaves no orphan holding the pipes open.
    env = _stub_vacuum(tmp_path, "exec /bin/sleep 30\n")
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setattr(arazzo_lint, "VACUUM_TIMEOUT_SECONDS", 0.5)
    code = arazzo_lint.main(["--arazzo", str(MIXED), "--openapi", str(OPENAPI)])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    error = json.loads(captured.err.strip())["error"]
    assert error.startswith("vacuum failed to run: ") and "timed out" in error


def test_missing_vacuum_is_exit_three(tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    proc = _cli("--arazzo", MIXED, "--openapi", OPENAPI, env={**os.environ, "PATH": str(empty)})
    assert proc.returncode == 3
    assert _error(proc).startswith("vacuum is not on PATH")


def test_missing_vacuum_does_not_matter_with_a_report(tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}
    proc = _cli("--arazzo", NOISE_ONLY, "--openapi", OPENAPI, "--report", NOISE_ONLY_REPORT, env=env)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(shutil.which("vacuum") is None, reason="vacuum not installed")
@pytest.mark.parametrize("doc", [MIXED, NOISE_ONLY], ids=["mixed", "noise-only"])
def test_live_vacuum_still_reports_the_recorded_auth_noise(doc):
    """Drift check: the installed vacuum still words and locates arazzo-parameter findings as recorded.

    Only the auth noise is asserted. The other findings depend on which rules the installed vacuum ships, so
    neither their count nor the exit code (0 or 1) is pinned here.
    """
    proc = _cli("--arazzo", doc, "--openapi", OPENAPI)
    assert proc.returncode in (0, 1), proc.stderr
    assert json.loads(proc.stdout)["known_noise"] == {"count": 3, "groups": GROUPS}
