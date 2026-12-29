# tests/test_openapi_arazzolint.py
"""arazzo_lint.py: known auth-header noise is separated from every other vacuum finding, fail-closed.

The script works by run id: specs come from the project's local config, the vacuum report is the run's sealed
``arazzo.vacuum.json`` when there is one, and the findings are always written to the run (#156)."""

import copy
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import runfiles
import yaml
from runfiles_fixtures import foreign, new_run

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


class Project:
    """A project directory with local config, the specs it names, and one open run for it."""

    def __init__(self, root, arazzo_src=MIXED, openapi_src=OPENAPI, config=True):
        self.root = Path(root).resolve() / "proj"
        self.root.mkdir()
        (self.root / "openapi.yaml").write_text(openapi_src.read_text(encoding="utf-8"), encoding="utf-8")
        self.arazzo = self.root / arazzo_src.name
        self.arazzo.write_text(arazzo_src.read_text(encoding="utf-8"), encoding="utf-8")
        if config:
            self.write_config({"openapi_spec": "openapi.yaml", "arazzo_spec": arazzo_src.name})
        self.run = new_run(self.root, skill="test-api-workflows:arazzo")
        self.run_id = self.run.run_id

    def write_config(self, document):
        directory = self.root / ".local" / "openapi"
        directory.mkdir(parents=True, exist_ok=True)
        text = document if isinstance(document, str) else yaml.safe_dump(document)
        (directory / "config.yaml").write_text(text, encoding="utf-8")

    def plant_report(self, source):
        """Put bytes the seal step would refuse (not JSON, not UTF-8) where a sealed report would be."""
        path = runfiles.sealed_path(self.run, "arazzo.vacuum.json")
        path.write_bytes(source if isinstance(source, bytes) else source.encode())
        return path

    def seal_report(self, source):
        """Seal ``source`` (a file, text or bytes) as the run's ``arazzo.vacuum.json``, the way the skill does."""
        draft = runfiles.claim_draft(self.run, "arazzo.vacuum.json")
        if isinstance(source, bytes):
            draft.write_bytes(source)
        elif isinstance(source, Path):
            draft.write_bytes(source.read_bytes())
        else:
            draft.write_text(source, encoding="utf-8")
        return runfiles.seal(self.run, "arazzo.vacuum.json")

    def lint(self, *extra, env=None):
        return _cli(self.root, "--run", self.run_id, *extra, env=env)

    def findings_file(self):
        return runfiles.sealed_path(self.run, "arazzo.lint.json")


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


# ---- recorded vacuum 0.43.0 output


def test_recorded_mixed_report_separates_noise_from_other_findings(project):
    project.seal_report(MIXED_REPORT)
    proc = project.lint()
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


def test_recorded_noise_only_report_is_clean(tmp_path):
    project = Project(tmp_path, arazzo_src=NOISE_ONLY)
    project.seal_report(NOISE_ONLY_REPORT)
    proc = project.lint()
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["total"] == 3
    assert summary["known_noise"] == {"count": 3, "groups": GROUPS}
    assert summary["other"] == {"count": 0, "by_rule": {}, "listed": 0, "findings": []}
    assert summary["clean"] is True


def test_empty_report_is_clean(tmp_path):
    project = Project(tmp_path, arazzo_src=NOISE_ONLY)
    project.seal_report("[]")
    proc = project.lint()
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
    project = Project(tmp_path, arazzo_src=NOISE_ONLY)
    project.arazzo.write_text(yaml.safe_dump(arazzo), encoding="utf-8")
    project.seal_report(NOISE_ONLY_REPORT)
    proc = project.lint()
    assert proc.returncode == 1
    summary = json.loads(proc.stdout)
    assert summary["known_noise"]["count"] == 0 and summary["other"]["count"] == 3
    assert summary["notes"] == ["auth classification skipped: 2 source descriptions declared, exactly 1 required"]


# ---- the lint takes only a target and a run


@pytest.mark.parametrize(
    "flag", ["--arazzo", "--openapi", "--report", "--out", "--ara", "--rep", "--bogus"], ids=lambda f: f.lstrip("-")
)
def test_the_lint_takes_only_target_and_run(project, flag):
    project.seal_report(MIXED_REPORT)
    proc = project.lint(flag, "x.yaml")
    assert proc.returncode == 2
    assert _error(proc).startswith("usage: ") and "Traceback" not in proc.stderr


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--force",),
        ("one", "two", "--run", "20261206T141503Z-3fa9c1"),
    ],
)
def test_usage_errors_exit_two_without_a_traceback(tmp_path, args):
    proc = _cli(*args)
    assert proc.returncode == 2
    assert _error(proc).startswith("usage: ")
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("run_id", ["../x", "/etc", "", "20261206T141503Z-3FA9C1", "20261206T141503Z-3fa9c1\n", "nope"])
def test_a_run_value_that_is_a_path_in_disguise_is_refused(project, run_id):
    proc = _cli(project.root, "--run", run_id)
    assert proc.returncode == 2
    assert "run id" in _error(proc) or "run " in _error(proc)


def test_a_run_that_does_not_exist_is_exit_two_with_a_remedy(project):
    proc = _cli(project.root, "--run", "20261206T141503Z-3fa9c1")
    assert proc.returncode == 2
    assert "20261206T141503Z-3fa9c1" in _error(proc) and "new run" in _error(proc)


def test_latest_is_refused_asking_for_the_run_id(project):
    proc = _cli(project.root, "--run", "latest")
    assert proc.returncode == 2
    assert "run id" in _error(proc) and "latest" in _error(proc)


def test_a_run_for_another_target_is_refused(project, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    proc = _cli(other, "--run", project.run_id)
    assert proc.returncode == 2
    assert project.run_id in _error(proc)


def test_the_target_defaults_to_the_working_directory_repository(project):
    project.seal_report(MIXED_REPORT)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--run", project.run_id],
        capture_output=True,
        text=True,
        cwd=project.root,
        timeout=60,
    )
    assert proc.returncode == 1, proc.stderr
    assert json.loads(proc.stdout)["total"] == 8


# ---- specs come from local config


def test_specs_come_from_local_config(tmp_path):
    present = Project(tmp_path)
    present.seal_report(MIXED_REPORT)
    assert present.lint().returncode == 1
    absent_root = tmp_path / "second"
    absent_root.mkdir()
    absent = Project(absent_root, config=False)
    absent.seal_report(MIXED_REPORT)
    proc = absent.lint()
    assert proc.returncode == 2
    assert "test-api-workflows:init" in _error(proc) and ".local/openapi/config.yaml" in _error(proc)


@pytest.mark.parametrize(
    "config, needle",
    [
        ("{", "config.yaml"),
        ("just a string\n", "mapping"),
        ({"arazzo_spec": "mixed.arazzo.yaml"}, "openapi_spec"),
        ({"openapi_spec": "openapi.yaml"}, "arazzo_spec"),
        ({"openapi_spec": "", "arazzo_spec": "mixed.arazzo.yaml"}, "openapi_spec"),
        ({"openapi_spec": 3, "arazzo_spec": "mixed.arazzo.yaml"}, "openapi_spec"),
    ],
    ids=["unparseable", "scalar", "no-openapi", "no-arazzo", "empty", "not-a-string"],
)
def test_a_config_without_both_spec_paths_is_exit_two(project, config, needle):
    project.seal_report(MIXED_REPORT)
    project.write_config(config)
    proc = project.lint()
    assert proc.returncode == 2
    assert needle in _error(proc) and "test-api-workflows:init" in _error(proc)


def test_a_config_that_is_a_fifo_is_refused_without_blocking(project):
    import signal

    project.seal_report(MIXED_REPORT)
    config = project.root / ".local" / "openapi" / "config.yaml"
    config.unlink()
    os.mkfifo(config)
    previous = signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("blocked on a FIFO")))
    signal.alarm(20)
    try:
        proc = project.lint()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert proc.returncode == 2 and "not a regular file" in _error(proc)


def test_unreadable_and_wrong_kind_documents_are_rejected(tmp_path):
    cases = []
    for name, text, label, needle in [
        ("missing", None, "arazzo_spec", "cannot read arazzo_spec"),
        ("broken", "a: [1\n", "arazzo_spec", "cannot read arazzo_spec"),
        ("scalar", "just a string\n", "arazzo_spec", "expected a mapping at the top level"),
        ("openapi-as-arazzo", OPENAPI.read_text(encoding="utf-8"), "arazzo_spec", "not an Arazzo document"),
    ]:
        root = tmp_path / name
        root.mkdir()
        project = Project(root)
        project.seal_report(MIXED_REPORT)
        if text is None:
            project.arazzo.unlink()
        else:
            project.arazzo.write_text(text, encoding="utf-8")
        cases.append((project, label, needle))
    for name, needle in [
        ("openapi-missing", "cannot read openapi_spec"),
        ("arazzo-as-openapi", "not an OpenAPI document"),
    ]:
        root = tmp_path / name
        root.mkdir()
        project = Project(root)
        project.seal_report(MIXED_REPORT)
        if name == "openapi-missing":
            (project.root / "openapi.yaml").unlink()
        else:
            (project.root / "openapi.yaml").write_text(MIXED.read_text(encoding="utf-8"), encoding="utf-8")
        cases.append((project, "openapi_spec", needle))
    for project, label, needle in cases:
        proc = project.lint()
        assert proc.returncode == 2, (label, needle)
        assert needle in _error(proc), (label, needle)


def test_empty_parser_error_message_does_not_crash(tmp_path, monkeypatch):
    def boom(_text):
        raise arazzo_lint.yaml.YAMLError()

    monkeypatch.setattr(arazzo_lint.yaml, "safe_load", boom)
    with pytest.raises(arazzo_lint.LintError, match=r"cannot read arazzo_spec .*: YAMLError"):
        arazzo_lint._load_document(MIXED, "arazzo_spec")


# ---- a saved vacuum report is used when it is sealed


def test_a_saved_vacuum_report_is_used_when_sealed(project, tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}
    without = project.lint(env=env)
    assert without.returncode == 3
    assert _error(without).startswith("vacuum is not on PATH")
    project.seal_report(MIXED_REPORT)
    proc = project.lint(env=env)
    assert proc.returncode == 1, proc.stderr
    assert json.loads(proc.stdout)["known_noise"] == {"count": 3, "groups": GROUPS}


def test_a_draft_report_is_not_used(project, tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    runfiles.claim_draft(project.run, "arazzo.vacuum.json").write_text("[]", encoding="utf-8")
    proc = project.lint(env={**os.environ, "PATH": str(empty)})
    assert proc.returncode == 3


def test_non_utf8_report_is_exit_two(project):
    project.plant_report(b"[\xff\xfe]")
    proc = project.lint()
    assert proc.returncode == 2
    assert "arazzo.vacuum" in _error(proc) and "is unreadable" in _error(proc) and "Traceback" not in proc.stderr


def test_unexpected_exception_is_exit_two_with_one_json_line(project, monkeypatch, capsys):
    def boom(*_args):
        raise RuntimeError("kaboom")

    project.seal_report(MIXED_REPORT)
    monkeypatch.setattr(arazzo_lint, "classify", boom)
    code = arazzo_lint.main([str(project.root), "--run", project.run_id])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    assert json.loads(captured.err.strip())["error"] == "unexpected RuntimeError: kaboom"


# ---- the findings are always written to the run


def test_findings_are_always_written_to_the_run(project):
    project.seal_report(MIXED_REPORT)
    proc = project.lint()
    assert proc.returncode == 1, proc.stderr
    path = project.findings_file()
    assert path.name == f"arazzo.lint.{project.run_id}.json"
    detail = json.loads(path.read_text(encoding="utf-8"))
    assert detail["run_id"] == project.run_id
    assert [(f["line"], f["scheme"], f["header"]) for f in detail["known_noise"]] == [
        (26, "bearerAuth", "Authorization"),
        (43, "bearerAuth", "Authorization"),
        (55, "apiKeyAuth", "X-Api-Key"),
    ]
    assert len(detail["other"]) == 5
    assert json.loads(proc.stdout)["findings_file"] == str(path)


def test_a_second_lint_in_a_run_needs_force(project):
    project.seal_report(MIXED_REPORT)
    assert project.lint().returncode == 1
    before = project.findings_file().read_bytes()
    again = project.lint()
    assert again.returncode == 2
    assert "--force" in _error(again) and project.run_id in _error(again)
    assert project.findings_file().read_bytes() == before
    forced = project.lint("--force")
    assert forced.returncode == 1, forced.stderr
    assert project.findings_file().read_bytes() == before


def test_a_second_lint_without_force_stops_before_vacuum_runs(project, tmp_path):
    project.seal_report(MIXED_REPORT)
    assert project.lint().returncode == 1
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    # a late check would run vacuum first and exit 3 for want of it
    proc = _cli(project.root, "--run", project.run_id, env={**os.environ, "PATH": str(empty)})
    assert proc.returncode == 2 and "--force" in _error(proc)


def test_a_failed_forced_run_keeps_the_previous_findings(project, tmp_path):
    good = _stub_vacuum(tmp_path / "good", f'/bin/cat "{MIXED_REPORT}"\n')
    assert project.lint(env=good).returncode == 1
    before = runfiles.read_sealed_bytes(project.run, "arazzo.lint.json")
    bad = _stub_vacuum(tmp_path / "bad", 'echo "boom" >&2\nexit 2\n')
    proc = project.lint("--force", env=bad)
    assert proc.returncode == 2
    assert "findings_file" not in proc.stdout
    assert runfiles.read_sealed_bytes(project.run, "arazzo.lint.json") == before
    assert project.findings_file().read_bytes() == before


def test_an_input_failure_keeps_the_previous_findings_file(project):
    project.seal_report(MIXED_REPORT)
    assert project.lint().returncode == 1
    before = project.findings_file().read_bytes()
    project.arazzo.write_text("workflows: not-a-list\n", encoding="utf-8")
    assert project.lint("--force").returncode == 2
    assert project.findings_file().read_bytes() == before


def test_a_run_started_from_failed_leftovers_is_a_fresh_run(project):
    project.seal_report(MIXED_REPORT)
    project.arazzo.write_text("workflows: not-a-list\n", encoding="utf-8")
    assert project.lint().returncode == 2
    assert not project.findings_file().exists()
    # nothing was left behind that blocks the next lint of this run
    project.arazzo.write_text(MIXED.read_text(encoding="utf-8"), encoding="utf-8")
    assert project.lint().returncode == 1


def test_a_findings_file_of_another_run_under_this_runs_name_is_not_trusted(project, tmp_path):
    other_root = tmp_path / "second"
    other_root.mkdir()
    other = Project(other_root)
    other.seal_report(MIXED_REPORT)
    assert other.lint().returncode == 1
    foreign(project.run, other.run, "arazzo.lint.json")
    with pytest.raises(runfiles.RunFilesError, match=rf"{project.run_id}.*{other.run_id}"):
        runfiles.read_json(project.run, "arazzo.lint.json")


# ---- output volume and the source checks (#143)


def test_other_findings_are_listed_up_to_the_cap(project):
    findings = [dict(_report(MIXED_REPORT)[2]) for _ in range(25)]
    project.seal_report(json.dumps(findings))
    proc = project.lint()
    summary = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert (summary["other"]["count"], summary["other"]["listed"], len(summary["other"]["findings"])) == (25, 20, 20)
    assert len(json.loads(project.findings_file().read_text(encoding="utf-8"))["other"]) == 25


def _with_spec_copy(tmp_path, openapi_name="openapi.yaml", openapi=None, arazzo=None, config_openapi=None):
    """The mixed Arazzo document and a spec copy in a project whose config names ``config_openapi``."""
    project = Project(tmp_path)
    spec = project.root / openapi_name
    spec.write_text(yaml.safe_dump(_yaml(OPENAPI) if openapi is None else openapi), encoding="utf-8")
    if arazzo is not None:
        project.arazzo.write_text(yaml.safe_dump(arazzo), encoding="utf-8")
    project.write_config({"openapi_spec": config_openapi or openapi_name, "arazzo_spec": MIXED.name})
    project.seal_report(MIXED_REPORT)
    return project, spec


def test_matching_spec_copy_keeps_classification(tmp_path):
    project, _spec = _with_spec_copy(tmp_path)
    summary = json.loads(project.lint().stdout)
    assert (summary["known_noise"]["count"], summary["notes"]) == (3, [])


def test_source_url_that_is_not_the_openapi_file_skips_classification(tmp_path):
    openapi = _yaml(OPENAPI)
    openapi["paths"]["/health"]["get"].pop("security", None)  # a copy that differs from the real target
    project, _spec = _with_spec_copy(tmp_path, openapi_name="spec-copy.yaml", openapi=openapi)
    proc = project.lint()
    summary = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert (summary["known_noise"]["count"], summary["other"]["count"]) == (0, 8)
    assert (
        len(summary["notes"]) == 1 and "openapi.yaml" in summary["notes"][0] and "openapi_spec" in summary["notes"][0]
    )


def test_missing_source_file_skips_classification(tmp_path):
    project, _spec = _with_spec_copy(tmp_path, openapi_name="renamed.yaml")  # the Arazzo url names openapi.yaml
    (project.root / "openapi.yaml").unlink(missing_ok=True)
    summary = json.loads(project.lint().stdout)
    assert summary["known_noise"]["count"] == 0 and len(summary["notes"]) == 1


@pytest.mark.parametrize("url", ["https://example.com/openapi.yaml", "http://example.com/o.yaml", "file:///x/o.yaml"])
def test_remote_source_url_skips_classification(tmp_path, url):
    arazzo = _yaml(MIXED)
    arazzo["sourceDescriptions"][0]["url"] = url
    project, _spec = _with_spec_copy(tmp_path, arazzo=arazzo)
    summary = json.loads(project.lint().stdout)
    assert (summary["known_noise"]["count"], summary["other"]["count"]) == (0, 8)
    assert len(summary["notes"]) == 1 and "remote" in summary["notes"][0]


def test_single_non_openapi_source_says_why_it_skipped(tmp_path):
    arazzo = _yaml(MIXED)
    arazzo["sourceDescriptions"][0]["type"] = "arazzo"
    project, _spec = _with_spec_copy(tmp_path, arazzo=arazzo)
    summary = json.loads(project.lint().stdout)
    assert summary["known_noise"]["count"] == 0
    assert len(summary["notes"]) == 1 and "not an openapi source" in summary["notes"][0]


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
def test_unrecognized_report_is_rejected(project, case):
    text, needle = _bad_reports()[case]
    (project.plant_report if case == "not_json" else project.seal_report)(text)
    proc = project.lint()
    assert proc.returncode == 2
    message = _error(proc)
    assert "arazzo.vacuum" in message and needle in message
    assert not project.findings_file().exists()


def test_help_states_the_exit_code_table():
    proc = _cli("--help")
    assert proc.returncode == 0
    for needle in ("Exit codes:", "  0  ", "  1  ", "  2  ", "  3  "):
        assert needle in proc.stdout


# ---- running vacuum itself


def _stub_vacuum(tmp_path, body):
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True)
    stub = bindir / "vacuum"
    stub.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return {**os.environ, "PATH": str(bindir)}


def test_runs_vacuum_with_the_recorded_command_and_classifies_its_stdout(project, tmp_path):
    argv_file = tmp_path / "argv.txt"
    env = _stub_vacuum(tmp_path, f'printf "%s\\n" "$@" > "{argv_file}"\n/bin/cat "{MIXED_REPORT}"\n')
    proc = project.lint(env=env)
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
        str(project.arazzo),
    ]


def test_vacuum_tool_error_is_exit_two_with_its_first_stderr_line(project, tmp_path):
    env = _stub_vacuum(tmp_path, 'echo "Unable to process spec: boom" >&2\necho "second line" >&2\nexit 2\n')
    proc = project.lint(env=env)
    assert proc.returncode == 2
    assert _error(proc) == "vacuum exited 2: Unable to process spec: boom"


def test_vacuum_output_that_is_not_a_findings_array_is_exit_two(project, tmp_path):
    env = _stub_vacuum(tmp_path, 'echo "vacuuming..."\n')
    proc = project.lint(env=env)
    assert proc.returncode == 2
    assert _error(proc).startswith("vacuum output: not JSON")


@pytest.mark.parametrize(
    "body",
    ["exit 0\n", "printf '['\n", 'echo "[]x"\n', 'echo "{}"\n'],
    ids=["empty-stdout", "truncated-json", "trailing-garbage", "object-not-array"],
)
def test_vacuum_exiting_zero_with_unusable_stdout_is_exit_two(project, tmp_path, body):
    env = _stub_vacuum(tmp_path, body)
    proc = project.lint(env=env)
    assert proc.returncode == 2
    assert _error(proc).startswith("vacuum output: ")


def test_vacuum_timeout_is_exit_two_naming_the_timeout(project, tmp_path, monkeypatch, capsys):
    # exec: the stub is the sleeper itself, so the kill on timeout leaves no orphan holding the pipes open.
    env = _stub_vacuum(tmp_path, "exec /bin/sleep 30\n")
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setattr(arazzo_lint, "VACUUM_TIMEOUT_SECONDS", 0.5)
    code = arazzo_lint.main([str(project.root), "--run", project.run_id])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    error = json.loads(captured.err.strip())["error"]
    assert error.startswith("vacuum failed to run: ") and "timed out" in error


def test_missing_vacuum_is_exit_three(project, tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    proc = project.lint(env={**os.environ, "PATH": str(empty)})
    assert proc.returncode == 3
    assert _error(proc).startswith("vacuum is not on PATH")
    assert not project.findings_file().exists()


@pytest.mark.skipif(shutil.which("vacuum") is None, reason="vacuum not installed")
@pytest.mark.parametrize("doc", [MIXED, NOISE_ONLY], ids=["mixed", "noise-only"])
def test_live_vacuum_still_reports_the_recorded_auth_noise(tmp_path, doc):
    """Drift check: the installed vacuum still words and locates arazzo-parameter findings as recorded.

    Only the auth noise is asserted. The other findings depend on which rules the installed vacuum ships, so
    neither their count nor the exit code (0 or 1) is pinned here.
    """
    project = Project(tmp_path, arazzo_src=doc)
    proc = project.lint()
    assert proc.returncode in (0, 1), proc.stderr
    assert json.loads(proc.stdout)["known_noise"] == {"count": 3, "groups": GROUPS}


# ---- spec paths stay inside the repository


@pytest.mark.parametrize("key", ["openapi_spec", "arazzo_spec"])
@pytest.mark.parametrize("value", ["../outside.yaml", "/etc/hosts", "~/x.yaml", "a/../../outside.yaml"])
def test_a_spec_path_outside_the_repository_is_refused(project, key, value):
    project.seal_report(MIXED_REPORT)
    config = {"openapi_spec": "openapi.yaml", "arazzo_spec": MIXED.name, key: value}
    project.write_config(config)
    proc = project.lint()
    assert proc.returncode == 2
    assert key in _error(proc) and repr(value) in _error(proc) and "outside the repository" in _error(proc)
    assert not project.findings_file().exists()


def test_a_spec_symlink_pointing_outside_is_refused(project, tmp_path):
    project.seal_report(MIXED_REPORT)
    outside = tmp_path / "outside.yaml"
    outside.write_text(OPENAPI.read_text(encoding="utf-8"), encoding="utf-8")
    (project.root / "linked.yaml").symlink_to(outside)
    project.write_config({"openapi_spec": "linked.yaml", "arazzo_spec": MIXED.name})
    proc = project.lint()
    assert proc.returncode == 2 and "outside the repository" in _error(proc)


def test_a_run_opened_on_a_subdirectory_resolves_specs_from_the_top(tmp_path):
    from repobuilder import git_commit_all, git_init

    top = (tmp_path / "repo").resolve()
    sub = top / "sub"
    sub.mkdir(parents=True)
    git_init(top)
    (top / "openapi.yaml").write_text(OPENAPI.read_text(encoding="utf-8"), encoding="utf-8")
    (top / MIXED.name).write_text(MIXED.read_text(encoding="utf-8"), encoding="utf-8")
    config = top / ".local" / "openapi"
    config.mkdir(parents=True)
    (config / "config.yaml").write_text(f"openapi_spec: openapi.yaml\narazzo_spec: {MIXED.name}\n", encoding="utf-8")
    git_commit_all(top)
    run = new_run(sub, skill="test-api-workflows:arazzo")
    draft = runfiles.claim_draft(run, "arazzo.vacuum.json")
    draft.write_bytes(MIXED_REPORT.read_bytes())
    runfiles.seal(run, "arazzo.vacuum.json")
    proc = _cli(sub, "--run", run.run_id)
    assert proc.returncode == 1, proc.stderr
    assert json.loads(proc.stdout)["total"] == 8
