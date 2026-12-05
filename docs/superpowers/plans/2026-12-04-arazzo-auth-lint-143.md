# Arazzo Auth-Header Lint Classification Implementation Plan (#143)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `test-api-workflows:arazzo` keeps emitting the auth header as a step parameter, and its Validation step separates the `arazzo-parameter` findings that header draws (known noise, counted per security scheme) from every other lint finding, succeeding only when no other finding remains.

**Architecture:** One new script, `test-api-workflows/scripts/arazzo_lint.py`, runs `vacuum` on the emitted Arazzo document and classifies each finding against the OpenAPI spec's effective security, fail-closed. SKILL.md and the authoring reference are updated to call it, to document auth, and to emit the fields the linter requires. Tests run against recorded vacuum 0.43.0 output.

**Tech Stack:** Python >= 3.11, PyYAML (already the repo's only runtime dependency), `uv run`, pytest, ruff. `vacuum` is used at run time when installed; tests do not need it.

**Spec:** `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md` (created in Task 1 from Appendix A of this plan). Where this plan and the spec differ, stop and report; do not pick one.

**Verified before writing:** every file, test and diff in this plan was built and run in a scratch export of the repository at commit `d1af835`, with vacuum 0.43.0 installed. Applied from this document to a fresh export together with the #145 plan, all five done-gate commands passed (`3584 passed, 1 skipped`; 16 Codex manifests in sync; `verify-marketplace.sh` `FAIL: 0`). With only Task 1 applied, `ruff`, the Codex manifest check, `verify-marketplace.sh` and the plugin-structure, environment and `test_openapi_*` tests passed too. The diffs applied cleanly to the working tree at that commit.

## Global Constraints

- **Decision, closed. Do not reopen. [Eric] "Emit and classify":** keep emitting the auth header as a step parameter; the skill's Validation step recognizes `arazzo-parameter` findings on headers that correspond to the target operation's effective security scheme (HTTP bearer/basic -> `Authorization`; apiKey in header -> its `name`), reports them as one known-noise count naming the scheme, and requires zero OTHER lint findings for success; document this in the authoring reference (an auth section); add a fixture OpenAPI spec with `securitySchemes` bearer auth plus tests.
- **Mechanism (architect's choice, recorded in the spec):** a script, not prose. "Zero other findings" covers every severity (a warning or a hint counts), which is why the reference and the skill also gain `info.summary`, `info.description` and a `description` on every step.
- **No version moves.** Do not change `version` in any `plugin.json`, in `.claude-plugin/marketplace.json`, or any `contract_version` or `requirements_version`.
- **No derived-artifact steps apply.** No plugin or skill is added, removed or renamed and no `disable-model-invocation` changes, so do not touch `scripts/verify-marketplace.sh`, the Codex manifests, `README.md` or `docs/ARCHITECTURE.md`. The one derived file that changes is `test-api-workflows/requirements.json`: two `why` strings (`uv`, `vacuum`). No tool is added to it and nothing becomes required.
- **Do not edit** `test-api-workflows/scripts/find_specs.py`, `test-api-workflows/skills/init/SKILL.md`, `test-api-workflows/skills/api-workflows/SKILL.md`, or any file a task does not name.
- This is a non-package uv project: run everything with `uv run`; never call `python`, `pytest` or `ruff` directly. Search with `rg` and always give a path.
- Tests live in the flat `tests/` directory. Fixtures go in `tests/fixtures/arazzo_auth_lint/`.
- Type the embedded files exactly. They are already ruff-formatted (line length 120). If an embedded "before" text does not match the file you find, match by content; if you cannot, stop and report.
- The script rejects unrecognized input by default (a report that is not a JSON array of well-formed findings, an unknown severity, an unreadable or wrong-kind document) with exit 2 and one `{"error": "..."}` JSON line on stderr, never a traceback.
- The script writes nothing unless `--out` is given, and never into the analyzed repository on its own.
- No secret values anywhere: a skill names the workflow input that carries a credential, never a value.
- American English. Stage only the files a task names; never `git add -A`. `HANDOFF.md` stays untracked. No pull request, no merge, no push. End each commit message with the attribution lines your dispatch gives you.
- A task that cannot be completed as written stops and reports. It does not weaken a test, widen a rule or edit a file the task does not name.

### Exact literals

| Thing | Literal |
|---|---|
| Script | `test-api-workflows/scripts/arazzo_lint.py` (mode 755, like `discover/scripts/exposure.py`) |
| Skill command | `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py --arazzo <arazzo_spec> --openapi <openapi_spec>` |
| vacuum command the script runs | `vacuum lint -b -q --no-update-check --fail-severity none --format json <arazzo>` |
| Rule classified | `arazzo-parameter` |
| Message matched | `^parameter "(?P<name>[^"]+)" in header is not declared by the target operation$` |
| Scheme to header | `type: http` + `scheme` bearer or basic (any case) -> `Authorization`; `type: apiKey` + `in: header` -> its `name`; anything else -> not classified |
| Exit codes | 0 no finding other than known noise; 1 other findings; 2 usage, input or vacuum error; 3 vacuum not on PATH and no `--report` |
| Severity names | 0 `error`, 1 `warn`, 2 `info`, 3 `hint`; any other value is rejected |
| Listed findings cap | `MAX_LISTED = 20` |
| Known-noise report line | `<count>` `arazzo-parameter` findings are known noise: the `<header>` header carries the `<scheme>` security scheme, which the OpenAPI spec does not declare as a parameter. |
| Fixture expectations | `mixed`: 8 findings, noise `bearerAuth`/`Authorization` 2 and `apiKeyAuth`/`X-Api-Key` 1, other 5. `noise-only`: 3 findings, same noise groups, other 0 |

### Done gate (run all five after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

## Issue #143 item mapping

| Issue item | Where it is closed |
|---|---|
| Expected behavior: lint-clean output, or documented, scoped handling of auth that the validation step reports and accounts for | Task 1 (script) and Task 2 (Validation section, Authentication section, `info.summary`, `info.description`, step `description`) |
| Actual behavior: 121 `arazzo-parameter` errors, the self-check passed and the skill reported success | Task 2: success needs zero findings other than known noise; new rule in "Rules" |
| Possible cause 1: the reference shows credentials only as a declared header and gives no guidance for `securitySchemes` | Task 2: "Authentication" section in `references/arazzo-authoring.md` |
| Possible cause 2: Validation has no rule for known-noise findings and no lint-clean requirement | Task 1 (classification) and Task 2 (Validation section) |
| Suggested fix 1: auth section; option (a) ship a suppressing ruleset or (b) ask at the gate | Task 2. [Eric]'s decision replaces both options: the header is emitted and findings are classified by the script. No ruleset or ignore file is shipped. Schemes outside the mapping are raised at the gate |
| Suggested fix 2: Validation flags `arazzo-parameter` findings on scheme-backed headers explicitly | Task 1 and Task 2 |
| Suggested fix 3: fixture spec with `securitySchemes` bearer auth in the plugin's tests | Task 1: `tests/fixtures/arazzo_auth_lint/openapi.yaml` and the recorded reports |

## File structure

| File | Task | Purpose |
|---|---|---|
| `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md` | 1 | Design note: the decision and the mechanism (Appendix A) |
| `tests/fixtures/arazzo_auth_lint/openapi.yaml` | 1 | OpenAPI 3.0.3 fixture: root `bearerAuth`, `listReports` on `apiKeyAuth`, `getHealth` with `security: []` |
| `tests/fixtures/arazzo_auth_lint/noise-only.arazzo.yaml` | 1 | A document built by the updated reference: only auth noise |
| `tests/fixtures/arazzo_auth_lint/noise-only.vacuum.json` | 1 | Its recorded vacuum 0.43.0 report (3 findings) |
| `tests/fixtures/arazzo_auth_lint/mixed.arazzo.yaml` | 1 | A document with auth noise and five other findings |
| `tests/fixtures/arazzo_auth_lint/mixed.vacuum.json` | 1 | Its recorded vacuum 0.43.0 report (8 findings) |
| `test-api-workflows/scripts/arazzo_lint.py` | 1 | Runs vacuum, classifies findings, prints the summary |
| `tests/test_openapi_arazzolint.py` | 1 | Script tests against the recorded reports |
| `test-api-workflows/skills/arazzo/SKILL.md` | 2 | Mapping, Human gate, Emission, Validation, Rules |
| `test-api-workflows/references/arazzo-authoring.md` | 2 | Skeleton fields, "Authentication" section, worked example |
| `test-api-workflows/requirements.json` | 2 | `why` text for `uv` and `vacuum` |
| `tests/test_openapi_coupling.py` | 2 | Ties the prose to the script's constants |

Task 2 depends on Task 1 (its tests import `arazzo_lint`). Run them in order.

---

### Task 1: Fixtures, `arazzo_lint.py` and its tests

**Files:**
- Create: `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md`
- Create: `tests/fixtures/arazzo_auth_lint/openapi.yaml`, `noise-only.arazzo.yaml`, `noise-only.vacuum.json`, `mixed.arazzo.yaml`, `mixed.vacuum.json` (same directory)
- Create: `test-api-workflows/scripts/arazzo_lint.py`
- Test: `tests/test_openapi_arazzolint.py`

**Closes:** suggested fix 3; the classification half of suggested fix 2 and possible cause 2.

**Behavior.** `arazzo_lint.py --arazzo A --openapi O [--report R] [--out F]`:

1. Loads A and O (JSON when the name ends in `.json`, else YAML). Unreadable, unparseable, not a mapping, A without a `workflows` array, or O without a `paths` mapping: exit 2.
2. Findings come from `--report R` when given (vacuum is not run), otherwise from running the vacuum command in "Exact literals". No vacuum on PATH: exit 3. vacuum exits non-zero: exit 2 with `vacuum exited <code>: <first stderr line>`.
3. The report must be a JSON array; every entry an object with a non-empty string `code`, a string `message`, a `path` array of strings and integers, and a `severity` in 0..3 (booleans rejected). Anything else: exit 2 naming the entry index and the field.
4. A finding is known noise only when all hold, otherwise it is "other":
   - `code == "arazzo-parameter"` and `message` matches the literal regex;
   - `source` is absent, or its file name equals the Arazzo document's file name;
   - `path` begins `["workflows", w, "steps", s, "parameters", p]` and resolves to a step mapping and a parameter mapping with `in: header` and a string `name` equal, case-insensitively, to the name in the message;
   - the Arazzo document has exactly one entry in `sourceDescriptions`;
   - the step's `operationId` (optionally `$sourceDescriptions.<name>.<id>`) matches exactly one operation in the OpenAPI `paths`, or its `operationPath` has the form `{$sourceDescriptions.<name>.url}#/paths/<escaped path>/<method>` and that JSON pointer resolves to a mapping;
   - the operation's effective security (`operation["security"]` when the key is present, even `[]`; otherwise the root `security`) names at least one scheme in `components.securitySchemes` whose header, by the scheme-to-header literal, equals the parameter name case-insensitively.
5. Known noise is grouped by (scheme names that matched, sorted and joined with `", "`; the header as the scheme spells it). Groups sort by count descending, then scheme.
6. Stdout: one JSON object with `validator` (`"vacuum"`), `arazzo`, `openapi`, `total`, `known_noise` (`count`, `groups[]` of `scheme`, `header`, `count`), `other` (`count`, `by_rule` sorted by rule, `listed`, `findings[]` capped at 20, each `code`, `severity` name, `message`, `path`, 1-based `line` or null), `notes[]`, `clean`. When the document does not declare exactly one source description, nothing is classified and `notes` holds `auth classification skipped: <n> source descriptions declared, exactly 1 required`.
7. `--out F` also writes `{"known_noise": [...], "other": [...]}` with every finding (noise rows add `scheme` and `header`). F's directory must exist (exit 2 otherwise); an existing F is replaced.
8. Exit 0 when `other.count` is 0, else 1.

**State.** Stateless. A second run prints the same summary and replaces `--out`. Overlapping runs do not interact. Nothing is left behind by a failed run.

- [ ] **Step 1: Create the design spec**

Create `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md` with exactly the content of Appendix A at the end of this plan.

- [ ] **Step 2: Create the fixtures**

These are recorded with vacuum 0.43.0 by running, inside the fixture directory, `vacuum lint -b -q --no-update-check --fail-severity none --format json <name>.arazzo.yaml`. The JSON below is that output with whitespace normalized to one finding per line; the data is unchanged. Do not re-record: type them as given.

`tests/fixtures/arazzo_auth_lint/openapi.yaml`:

````yaml
openapi: 3.0.3
info:
  title: Orders API
  version: 1.0.0
  description: Test fixture. Auth is modeled only through components.securitySchemes.
servers:
  - url: https://api.example.test
security:
  - bearerAuth: []
paths:
  /orders:
    post:
      operationId: createOrder
      summary: Create an order
      parameters:
        - name: X-Request-Id
          in: header
          required: false
          schema:
            type: string
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              properties:
                cartId:
                  type: string
      responses:
        "201":
          description: Created
          content:
            application/json:
              schema:
                type: object
                properties:
                  id:
                    type: string
  /orders/{orderId}:
    get:
      operationId: getOrder
      summary: Fetch an order
      parameters:
        - name: orderId
          in: path
          required: true
          schema:
            type: string
      responses:
        "200":
          description: OK
  /reports:
    get:
      operationId: listReports
      summary: List reports
      security:
        - apiKeyAuth: []
      responses:
        "200":
          description: OK
  /health:
    get:
      operationId: getHealth
      summary: Liveness probe
      security: []
      responses:
        "200":
          description: OK
components:
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer
      bearerFormat: JWT
    apiKeyAuth:
      type: apiKey
      in: header
      name: X-Api-Key
````

`tests/fixtures/arazzo_auth_lint/noise-only.arazzo.yaml` (note `fetch-order` spells the header `authorization` on purpose, and `list-reports` binds by `operationPath`):

````yaml
arazzo: 1.0.1
info:
  title: Orders workflows
  summary: Order journeys for the Orders API
  description: Workflows generated from the confirmed journeys doc.
  version: 1.0.0
sourceDescriptions:
  - name: api
    url: openapi.yaml
    type: openapi
workflows:
  - workflowId: place-order
    summary: Place an order
    description: A shopper pays and receives an order id.
    inputs:
      type: object
      properties:
        token:
          type: string
        apiKey:
          type: string
    steps:
      - stepId: create-order
        description: Create the order from the cart
        operationId: createOrder
        parameters:
          - name: Authorization
            in: header
            value: "Bearer {$inputs.token}"
          - name: X-Request-Id
            in: header
            value: req-1
        requestBody:
          contentType: application/json
          payload:
            cartId: cart-1
        successCriteria:
          - condition: $statusCode == 201
        outputs:
          orderId: $response.body#/id
      - stepId: fetch-order
        description: Read the order back
        operationId: getOrder
        parameters:
          - name: authorization
            in: header
            value: "Bearer {$inputs.token}"
          - name: orderId
            in: path
            value: $steps.create-order.outputs.orderId
        successCriteria:
          - condition: $statusCode == 200
      - stepId: list-reports
        description: List the reports with the API key
        operationPath: '{$sourceDescriptions.api.url}#/paths/~1reports/get'
        parameters:
          - name: X-Api-Key
            in: header
            value: $inputs.apiKey
        successCriteria:
          - condition: $statusCode == 200
      - stepId: check-health
        description: Check liveness without credentials
        operationId: getHealth
        successCriteria:
          - condition: $statusCode == 200
    outputs:
      orderId: $steps.create-order.outputs.orderId
````

`tests/fixtures/arazzo_auth_lint/noise-only.vacuum.json`:

````json
[
{"code":"arazzo-parameter","path":["workflows",0,"steps",0,"parameters",0,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":26,"character":18},"end":{"line":26,"character":18}},"source":"noise-only.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",1,"parameters",0,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":44,"character":18},"end":{"line":44,"character":18}},"source":"noise-only.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",2,"parameters",0,"name"],"message":"parameter \"x-api-key\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":56,"character":18},"end":{"line":56,"character":18}},"source":"noise-only.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"}
]
````

`tests/fixtures/arazzo_auth_lint/mixed.arazzo.yaml` (no `info.summary`; `fetch-order` has no `description`; `X-Trace` is undeclared; `list-reports` sends `Authorization` although `listReports` uses only `apiKeyAuth`; `check-health` sends `Authorization` although `getHealth` has `security: []`):

````yaml
arazzo: 1.0.1
info:
  title: Orders workflows
  description: Workflows generated from the confirmed journeys doc.
  version: 1.0.0
sourceDescriptions:
  - name: api
    url: openapi.yaml
    type: openapi
workflows:
  - workflowId: place-order
    summary: Place an order
    description: A shopper pays and receives an order id.
    inputs:
      type: object
      properties:
        token:
          type: string
        apiKey:
          type: string
    steps:
      - stepId: create-order
        description: Create the order from the cart
        operationId: createOrder
        parameters:
          - name: Authorization
            in: header
            value: "Bearer {$inputs.token}"
          - name: X-Trace
            in: header
            value: trace-1
        requestBody:
          contentType: application/json
          payload:
            cartId: cart-1
        successCriteria:
          - condition: $statusCode == 201
        outputs:
          orderId: $response.body#/id
      - stepId: fetch-order
        operationId: getOrder
        parameters:
          - name: Authorization
            in: header
            value: "Bearer {$inputs.token}"
          - name: orderId
            in: path
            value: $steps.create-order.outputs.orderId
        successCriteria:
          - condition: $statusCode == 200
      - stepId: list-reports
        description: List the reports with both credentials
        operationId: listReports
        parameters:
          - name: X-Api-Key
            in: header
            value: $inputs.apiKey
          - name: Authorization
            in: header
            value: "Bearer {$inputs.token}"
        successCriteria:
          - condition: $statusCode == 200
      - stepId: check-health
        description: Check liveness with a stray credential
        operationId: getHealth
        parameters:
          - name: Authorization
            in: header
            value: "Bearer {$inputs.token}"
        successCriteria:
          - condition: $statusCode == 200
    outputs:
      orderId: $steps.create-order.outputs.orderId
````

`tests/fixtures/arazzo_auth_lint/mixed.vacuum.json`:

````json
[
{"code":"arazzo-info-summary","path":["info","summary"],"message":"Provide a non-empty info.summary.: `info.summary` must be set","severity":3,"range":{"start":{"line":0,"character":0},"end":{"line":72,"character":50}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",0,"parameters",0,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":25,"character":18},"end":{"line":25,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",0,"parameters",1,"name"],"message":"parameter \"x-trace\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":28,"character":18},"end":{"line":28,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-step-description","path":["workflows",0,"steps",1,"description"],"message":"Provide a non-empty description.: `description` must be set","severity":1,"range":{"start":{"line":39,"character":8},"end":{"line":49,"character":41}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",1,"parameters",0,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":42,"character":18},"end":{"line":42,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",2,"parameters",0,"name"],"message":"parameter \"x-api-key\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":54,"character":18},"end":{"line":54,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",2,"parameters",1,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":57,"character":18},"end":{"line":57,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"},
{"code":"arazzo-parameter","path":["workflows",0,"steps",3,"parameters",0,"name"],"message":"parameter \"authorization\" in header is not declared by the target operation","severity":0,"range":{"start":{"line":66,"character":18},"end":{"line":66,"character":18}},"source":"mixed.arazzo.yaml","documentationUrl":"https://github.com/daveshanley/vacuum/blob/main/ARAZZO.md#rules-and-configuration"}
]
````

- [ ] **Step 3: Write the failing tests**

Create `tests/test_openapi_arazzolint.py`:

````python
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
    _mut_two_sources,
    _mut_no_security_schemes,
    _mut_swagger_2,
    _scheme(type="oauth2", flows={}),
    _scheme(type="openIdConnect", openIdConnectUrl="https://id.example.test"),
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
````

- [ ] **Step 4: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_openapi_arazzolint.py -q`
Expected: collection error, `ModuleNotFoundError: No module named 'arazzo_lint'`.

- [ ] **Step 5: Write the script**

Create `test-api-workflows/scripts/arazzo_lint.py`, then `chmod 755 test-api-workflows/scripts/arazzo_lint.py`:

````python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Lint an Arazzo document with vacuum and separate known auth-header noise from every other finding.

An OpenAPI spec that models auth through components.securitySchemes cannot declare the credential header as a
parameter, so vacuum's arazzo-parameter rule reports every step that passes it. This script classifies each
finding of a vacuum JSON report as known noise (an arazzo-parameter finding on a header that carries a security
scheme of the step's target operation) or as "other". Anything it cannot positively attribute is "other".

Usage:
    uv run --script arazzo_lint.py --arazzo ARAZZO --openapi OPENAPI [--report VACUUM.json] [--out FILE]

Without --report the script runs vacuum itself. Read-only: nothing is written unless --out is given.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

_EPILOG = """\
Exit codes:
  0  No finding other than known auth-header noise. One JSON summary on stdout.
  1  At least one other finding. One JSON summary on stdout.
  2  Usage or input error, or vacuum failed. One {"error": "..."} JSON line on stderr.
  3  vacuum is not on PATH and --report was not given. One {"error": "..."} JSON line on stderr.
"""

RULE = "arazzo-parameter"
VACUUM_ARGV = ("vacuum", "lint", "-b", "-q", "--no-update-check", "--fail-severity", "none", "--format", "json")
VACUUM_TIMEOUT_SECONDS = 120
MAX_LISTED = 20
SEVERITIES = {0: "error", 1: "warn", 2: "info", 3: "hint"}
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_MESSAGE = re.compile(r'^parameter "(?P<name>[^"]+)" in header is not declared by the target operation$')
_OPERATION_PATH = re.compile(r"^\{\$sourceDescriptions\.[^.}]+\.url\}#(?P<pointer>/.*)$")
_QUALIFIED_ID = re.compile(r"^\$sourceDescriptions\.[^.]+\.(?P<id>.+)$")


class LintError(Exception):
    """A usage, input or tool error: exit 2."""


class VacuumMissing(Exception):
    """vacuum is not on PATH: exit 3."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise LintError(f"usage: {message}")


def _load_document(path, label):
    try:
        text = Path(path).read_text(encoding="utf-8")
        doc = json.loads(text) if str(path).endswith(".json") else yaml.safe_load(text)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise LintError(f"cannot read {label} {path}: {str(exc).splitlines()[0]}") from exc
    if not isinstance(doc, dict):
        raise LintError(f"{label} {path}: expected a mapping at the top level")
    return doc


def run_vacuum(arazzo_path):
    """Run vacuum on the Arazzo document and return its stdout (a JSON array of findings)."""
    if shutil.which("vacuum") is None:
        raise VacuumMissing(
            "vacuum is not on PATH; install it (brew install daveshanley/vacuum/vacuum) or use --report"
        )
    try:
        proc = subprocess.run(
            [*VACUUM_ARGV, str(arazzo_path)], capture_output=True, text=True, timeout=VACUUM_TIMEOUT_SECONDS
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise LintError(f"vacuum failed to run: {exc}") from exc
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        detail = lines[0] if lines else "no output"
        raise LintError(f"vacuum exited {proc.returncode}: {detail}")
    return proc.stdout


def parse_report(text, label):
    """Validate a vacuum (Spectral-shaped) JSON report and return its findings."""
    try:
        report = json.loads(text)
    except ValueError as exc:
        raise LintError(f"{label}: not JSON: {exc}") from exc
    if not isinstance(report, list):
        raise LintError(f"{label}: expected a JSON array of findings, got {type(report).__name__}")
    for i, entry in enumerate(report):
        where = f"{label}[{i}]"
        if not isinstance(entry, dict):
            raise LintError(f"{where}: expected an object")
        if not isinstance(entry.get("code"), str) or not entry["code"]:
            raise LintError(f"{where}.code: expected a non-empty string")
        if not isinstance(entry.get("message"), str):
            raise LintError(f"{where}.message: expected a string")
        path = entry.get("path")
        if not isinstance(path, list) or not all(_is_key(part) for part in path):
            raise LintError(f"{where}.path: expected an array of strings and integers")
        if not _is_index(entry.get("severity")) or entry["severity"] not in SEVERITIES:
            raise LintError(f"{where}.severity: unrecognized severity {entry.get('severity')!r}")
    return report


def _is_index(part):
    return isinstance(part, int) and not isinstance(part, bool)


def _is_key(part):
    return isinstance(part, str) or _is_index(part)


def _walk(doc, keys):
    """Follow keys through nested mappings and lists; None when any step does not resolve."""
    node = doc
    for key in keys:
        in_mapping = isinstance(node, dict) and isinstance(key, str) and key in node
        in_list = isinstance(node, list) and _is_index(key) and 0 <= key < len(node)
        if not (in_mapping or in_list):
            return None
        node = node[key]
    return node


def _operation(step, openapi):
    """The OpenAPI operation object a step targets, or None when it cannot be resolved to exactly one."""
    operation_id = step.get("operationId")
    if isinstance(operation_id, str):
        qualified = _QUALIFIED_ID.match(operation_id)
        wanted = qualified.group("id") if qualified else operation_id
        paths = openapi.get("paths")
        found = [
            item[method]
            for item in (paths.values() if isinstance(paths, dict) else [])
            if isinstance(item, dict)
            for method in HTTP_METHODS
            if isinstance(item.get(method), dict) and item[method].get("operationId") == wanted
        ]
        return found[0] if len(found) == 1 else None
    operation_path = step.get("operationPath")
    if isinstance(operation_path, str):
        match = _OPERATION_PATH.match(operation_path)
        if not match:
            return None
        keys = [part.replace("~1", "/").replace("~0", "~") for part in match.group("pointer").split("/")[1:]]
        if len(keys) != 3 or keys[0] != "paths" or keys[2] not in HTTP_METHODS:
            return None
        target = _walk(openapi, keys)
        return target if isinstance(target, dict) else None
    return None


def _scheme_header(scheme):
    """The request header a security scheme travels in, or None when it is not one this script recognizes."""
    if not isinstance(scheme, dict):
        return None
    if scheme.get("type") == "http" and str(scheme.get("scheme", "")).lower() in ("bearer", "basic"):
        return "Authorization"
    if scheme.get("type") == "apiKey" and scheme.get("in") == "header" and isinstance(scheme.get("name"), str):
        return scheme["name"]
    return None


def auth_headers(operation, openapi):
    """{lowercased header: (header, [scheme names])} for the operation's effective security."""
    security = operation["security"] if "security" in operation else openapi.get("security", [])
    schemes = _walk(openapi, ["components", "securitySchemes"])
    names = []
    for requirement in security if isinstance(security, list) else []:
        for name in requirement if isinstance(requirement, dict) else []:
            if isinstance(name, str) and name not in names:
                names.append(name)
    headers = {}
    for name in sorted(names):
        header = _scheme_header(schemes.get(name) if isinstance(schemes, dict) else None)
        if header is not None:
            headers.setdefault(header.lower(), (header, []))[1].append(name)
    return headers


def classify(findings, arazzo, openapi, arazzo_name):
    """Split findings into (noise, other). noise items are (finding, scheme label, header)."""
    noise, other = [], []
    sources = arazzo.get("sourceDescriptions")
    single_source = isinstance(sources, list) and len(sources) == 1
    for finding in findings:
        match = _known_noise(finding, arazzo, openapi, arazzo_name) if single_source else None
        if match is None:
            other.append(finding)
        else:
            noise.append((finding, *match))
    return noise, other


def _known_noise(finding, arazzo, openapi, arazzo_name):
    if finding["code"] != RULE:
        return None
    message = _MESSAGE.match(finding["message"])
    if not message:
        return None
    source = finding.get("source")
    if source is not None and (not isinstance(source, str) or Path(source).name != arazzo_name):
        return None
    path = finding["path"]
    if len(path) < 6 or path[0] != "workflows" or path[2] != "steps" or path[4] != "parameters":
        return None
    step = _walk(arazzo, path[:4])
    parameter = _walk(arazzo, path[:6])
    if not isinstance(step, dict) or not isinstance(parameter, dict):
        return None
    name = parameter.get("name")
    if parameter.get("in") != "header" or not isinstance(name, str) or name.lower() != message.group("name").lower():
        return None
    operation = _operation(step, openapi)
    if operation is None:
        return None
    hit = auth_headers(operation, openapi).get(name.lower())
    if hit is None:
        return None
    header, schemes = hit
    return ", ".join(schemes), header


def _line(finding):
    line = _walk(finding, ["range", "start", "line"])
    return line + 1 if _is_index(line) else None


def _row(finding):
    return {
        "code": finding["code"],
        "severity": SEVERITIES[finding["severity"]],
        "message": finding["message"],
        "path": finding["path"],
        "line": _line(finding),
    }


def summarize(noise, other, arazzo_path, openapi_path, source_count):
    groups = {}
    for _finding, scheme, header in noise:
        groups[(scheme, header)] = groups.get((scheme, header), 0) + 1
    by_rule = {}
    for finding in other:
        by_rule[finding["code"]] = by_rule.get(finding["code"], 0) + 1
    notes = []
    if source_count != 1:
        notes.append(f"auth classification skipped: {source_count} source descriptions declared, exactly 1 required")
    return {
        "validator": "vacuum",
        "arazzo": str(arazzo_path),
        "openapi": str(openapi_path),
        "total": len(noise) + len(other),
        "known_noise": {
            "count": len(noise),
            "groups": [
                {"scheme": scheme, "header": header, "count": count}
                for (scheme, header), count in sorted(groups.items(), key=lambda item: (-item[1], item[0]))
            ],
        },
        "other": {
            "count": len(other),
            "by_rule": dict(sorted(by_rule.items())),
            "listed": min(len(other), MAX_LISTED),
            "findings": [_row(finding) for finding in other[:MAX_LISTED]],
        },
        "notes": notes,
        "clean": not other,
    }


def _write_detail(out, noise, other):
    out = Path(out)
    if not out.parent.is_dir():
        raise LintError(f"--out: directory {out.parent} does not exist")
    detail = {
        "known_noise": [{**_row(finding), "scheme": scheme, "header": header} for finding, scheme, header in noise],
        "other": [_row(finding) for finding in other],
    }
    try:
        out.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise LintError(f"--out: cannot write {out}: {exc}") from exc


def _run(argv):
    parser = _Parser(
        description=__doc__, epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    parser.add_argument("--arazzo", required=True, type=Path, help="the Arazzo document to lint (YAML or JSON)")
    parser.add_argument("--openapi", required=True, type=Path, help="the OpenAPI spec the document's steps target")
    parser.add_argument("--report", type=Path, help="a saved `vacuum lint --format json` report; vacuum is not run")
    parser.add_argument("--out", type=Path, help="also write every classified finding to this JSON file")
    args = parser.parse_args(argv)

    arazzo = _load_document(args.arazzo, "--arazzo")
    openapi = _load_document(args.openapi, "--openapi")
    if not isinstance(arazzo.get("workflows"), list):
        raise LintError(f"--arazzo {args.arazzo}: not an Arazzo document (no workflows array)")
    if not isinstance(openapi.get("paths"), dict):
        raise LintError(f"--openapi {args.openapi}: not an OpenAPI document (no paths mapping)")
    if args.report is not None:
        try:
            text = args.report.read_text(encoding="utf-8")
        except OSError as exc:
            raise LintError(f"cannot read --report {args.report}: {exc}") from exc
        label = str(args.report)
    else:
        text = run_vacuum(args.arazzo)
        label = "vacuum output"
    findings = parse_report(text, label)
    noise, other = classify(findings, arazzo, openapi, args.arazzo.name)
    sources = arazzo.get("sourceDescriptions")
    summary = summarize(noise, other, args.arazzo, args.openapi, len(sources) if isinstance(sources, list) else 0)
    if args.out is not None:
        _write_detail(args.out, noise, other)
    print(json.dumps(summary, indent=2))
    return 0 if summary["clean"] else 1


def main(argv=None):
    try:
        return _run(argv)
    except VacuumMissing as exc:
        code, message = 3, str(exc)
    except LintError as exc:
        code, message = 2, str(exc)
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
````

- [ ] **Step 6: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_openapi_arazzolint.py -q`
Expected: `71 passed` when `vacuum` is on PATH; `69 passed, 2 skipped` when it is not (the two skipped tests are `test_live_vacuum_still_reports_the_recorded_auth_noise`).

The live tests assert only the auth-noise groups, on purpose: the other findings and the exit code depend on which rules the installed vacuum ships. If a live test fails while the recorded tests pass, the installed vacuum words or locates the `arazzo-parameter` finding differently from 0.43.0. Stop and report the vacuum version and the script's output; do not edit the recorded fixtures or the regex to make it pass.

- [ ] **Step 7: Run the script by hand on the recorded reports**

```bash
uv run --script test-api-workflows/scripts/arazzo_lint.py \
  --arazzo tests/fixtures/arazzo_auth_lint/noise-only.arazzo.yaml \
  --openapi tests/fixtures/arazzo_auth_lint/openapi.yaml \
  --report tests/fixtures/arazzo_auth_lint/noise-only.vacuum.json
```

Expected: exit 0 and a summary with `"total": 3`, `"known_noise": {"count": 3, "groups": [{"scheme": "bearerAuth", "header": "Authorization", "count": 2}, {"scheme": "apiKeyAuth", "header": "X-Api-Key", "count": 1}]}`, `"other": {"count": 0, ...}`, `"clean": true`.

Run it again with `mixed.arazzo.yaml` and `mixed.vacuum.json`. Expected: exit 1, `"total": 8`, the same `known_noise`, `"other"` with `"count": 5` and `"by_rule": {"arazzo-info-summary": 1, "arazzo-parameter": 3, "arazzo-step-description": 1}`.

- [ ] **Step 8: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 9: Commit**

```bash
git add docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md \
  tests/fixtures/arazzo_auth_lint test-api-workflows/scripts/arazzo_lint.py tests/test_openapi_arazzolint.py
git commit -m "feat(test-api-workflows): arazzo_lint.py separates auth-header lint noise from real findings (#143)"
```

---

### Task 2: Skill prose, authoring reference, requirements and coupling tests

**Files:**
- Modify: `test-api-workflows/skills/arazzo/SKILL.md` (sections "Mapping", "Human gate", "Emission", "Validation", "Rules")
- Modify: `test-api-workflows/references/arazzo-authoring.md` (sections "Document skeleton", "Step shape", new "Authentication" before "Mapping doctrine", "Mapping doctrine", "Worked example")
- Modify: `test-api-workflows/requirements.json` (`why` of `uv` and of `vacuum` only)
- Test: `tests/test_openapi_coupling.py`

**Closes:** expected and actual behavior; possible causes 1 and 2; suggested fixes 1 and 2.

**Requires:** Task 1 is committed (`arazzo_lint.py` exists).

**Behavior.** After this task:

- "Mapping" requires a non-empty `description` on every step and sends credentials by the reference's "Authentication" section: an `in: header` step parameter fed from a workflow input for HTTP bearer, HTTP basic and header apiKey schemes; no credential parameter for an operation with no effective security; unmapped schemes raised at the gate.
- "Human gate" names each workflow's security scheme and the input that carries its credential.
- "Emission" writes a non-empty `info.summary` and `info.description` and exactly one `sourceDescriptions` entry.
- "Validation" runs the script first and states what to do on each exit code (0, 1, 3, 2), the one-line known-noise report per group, that findings are never reclassified by hand, the `redocly`/`spectral` fallback (unclassified, zero findings needed), and the structural self-check that still says no external validator ran.
- "Validation" also gives the end state for a scheme the reference does not map: a credential header the user approved at the gate stays in the document, its findings are reported as unclassified auth findings, and validation is reported as not succeeded for that reason. The skill never strips an approved header to get a clean lint.
- "Rules" forbids reporting the document as valid while a finding other than known noise remains.
- The reference documents the two auth models, the scheme-to-parameter table, an example, and "Known lint noise" with the four conditions the script applies.
- Every phrase `tests/test_openapi_coupling.py` already pins stays (`gate`, `arazzo: 1.0.1`, `arazzo.yaml`, `overwrit`, `not api-shaped`, `no external validator`, `trimmed`, `cluster`, `as before`, `skip the Personas and Trimmed journeys sections`, `not the persona's kind`).

The diffs below are against commit `d1af835`. If a file has changed since (another branch was reflowing prose), apply the same change by content.

- [ ] **Step 1: Write the failing tests**

Apply this diff to `tests/test_openapi_coupling.py` (new imports at the top, one helper pair and one test class before the `__main__` guard):

````diff
--- a/tests/test_openapi_coupling.py
+++ b/tests/test_openapi_coupling.py
@@ -1,11 +1,18 @@
 # tests/test_openapi_coupling.py
+import json
 import sys
 import unittest
 from pathlib import Path
 
+import yaml
+
 sys.dont_write_bytecode = True
 
 REPO = Path(__file__).resolve().parents[1]
+sys.path.insert(0, str(REPO / "test-api-workflows" / "scripts"))
+
+import arazzo_lint
+
 INIT = REPO / "test-api-workflows" / "skills" / "init" / "SKILL.md"
 ARAZZO = REPO / "test-api-workflows" / "skills" / "arazzo" / "SKILL.md"
 AUTHORING = REPO / "test-api-workflows" / "references" / "arazzo-authoring.md"
@@ -89,6 +96,120 @@
 
     def test_arazzo_never_touches_cats_tooling(self):
         self.assertNotIn("cats_tool.py", ARAZZO.read_text(encoding="utf-8"))
+
+
+def _section(text, start, end):
+    return text[text.index(start) : text.index(end)]
+
+
+def _flat(text):
+    return " ".join(text.split())
+
+
+class TestArazzoAuthLint(unittest.TestCase):
+    """Issue #143: auth headers backed by a security scheme are known lint noise, everything else is a finding."""
+
+    def setUp(self):
+        self.skill = ARAZZO.read_text(encoding="utf-8")
+        self.reference = AUTHORING.read_text(encoding="utf-8")
+
+    def test_validation_runs_the_lint_script_and_requires_zero_other_findings(self):
+        validation = _flat(_section(self.skill, "## Validation", "## Run report"))
+        command = (
+            "uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py"
+            " --arazzo <arazzo_spec> --openapi <openapi_spec>"
+        )
+        self.assertIn(command, validation)
+        self.assertTrue((REPO / "test-api-workflows" / "scripts" / "arazzo_lint.py").is_file())
+        for needle in (
+            "zero findings other than known auth-header noise",
+            "a warning or a hint counts",
+            "Never report success while `other.count` is above zero",
+            "`known_noise.groups[]`",
+            "`arazzo-parameter` findings are known noise: the `<header>`",
+            "header carries the `<scheme>` security scheme",
+            "never reclassify a finding by hand",
+            "for a scheme the reference does not map is never known noise. Leave it in the document",
+            "say that validation did not succeed for that reason",
+            "`notes[]`",
+            "success needs zero findings",
+        ):
+            with self.subTest(needle=needle):
+                self.assertIn(needle, validation)
+
+    def test_validation_names_every_exit_code_the_script_documents(self):
+        validation = _section(self.skill, "## Validation", "## Run report")
+        codes = [line.split()[0] for line in arazzo_lint._EPILOG.splitlines()[1:] if line.strip()]
+        self.assertEqual(codes, ["0", "1", "2", "3"])
+        for code in codes:
+            with self.subTest(code=code):
+                self.assertIn(f"- **{code}**:", validation)
+
+    def test_summary_fields_the_skill_names_are_the_ones_the_script_prints(self):
+        summary = arazzo_lint.summarize([], [], "a.yaml", "o.yaml", 1)
+        self.assertEqual(set(summary["known_noise"]), {"count", "groups"})
+        self.assertEqual(set(summary["other"]), {"count", "by_rule", "listed", "findings"})
+        self.assertIn("notes", summary)
+
+    def test_mapping_gate_and_emission_cover_credentials_and_linted_fields(self):
+        mapping = _flat(_section(self.skill, "## Mapping", "## Human gate"))
+        self.assertIn("Every step carries a non-empty `description`", mapping)
+        self.assertIn('authoring reference\'s "Authentication" section', mapping)
+        self.assertIn("never write a credential value into the document", mapping)
+        self.assertIn("no effective security gets no credential parameter", mapping)
+        gate = _flat(_section(self.skill, "## Human gate", "## Emission"))
+        self.assertIn("security scheme each workflow authenticates with", gate)
+        emission = _flat(_section(self.skill, "## Emission", "## Validation"))
+        self.assertIn("non-empty `summary` and `description`", emission)
+        self.assertIn("exactly one `sourceDescriptions` entry", emission)
+
+    def test_reference_authentication_section_matches_the_script(self):
+        auth = _section(self.reference, "## Authentication", "## Mapping doctrine")
+        for needle in (
+            "components.securitySchemes",
+            "| `type: http`, `scheme: bearer` | `Authorization`",
+            "| `type: http`, `scheme: basic` | `Authorization`",
+            "| `type: apiKey`, `in: header` | the scheme's `name`",
+            "`oauth2`, `openIdConnect`",
+            "`security: []` means none",
+            "### Known lint noise",
+            "`arazzo-parameter`",
+            "scripts/arazzo_lint.py",
+            "exactly one source description",
+        ):
+            with self.subTest(needle=needle):
+                self.assertIn(needle, auth)
+        quoted = 'parameter "authorization" in header is not declared by the target operation'
+        self.assertIn(quoted, auth)
+        self.assertIsNotNone(arazzo_lint._MESSAGE.match(quoted))
+        self.assertEqual(arazzo_lint.RULE, "arazzo-parameter")
+        self.assertEqual(arazzo_lint._scheme_header({"type": "http", "scheme": "bearer"}), "Authorization")
+        self.assertEqual(arazzo_lint._scheme_header({"type": "http", "scheme": "basic"}), "Authorization")
+        self.assertEqual(
+            arazzo_lint._scheme_header({"type": "apiKey", "in": "header", "name": "X-Api-Key"}), "X-Api-Key"
+        )
+        for unmapped in ({"type": "oauth2"}, {"type": "openIdConnect"}, {"type": "mutualTLS"}):
+            self.assertIsNone(arazzo_lint._scheme_header(unmapped))
+
+    def test_reference_shapes_carry_the_fields_the_linter_requires(self):
+        skeleton = _section(self.reference, "## Document skeleton", "## Step shape")
+        self.assertIn("\n  summary: ", skeleton)
+        self.assertIn("\n  description: ", skeleton)
+        blocks = self.reference.split("```yaml\n")[1:]
+        auth_example = yaml.safe_load(
+            _section(self.reference, "## Authentication", "### Known lint noise").split("```yaml\n")[1].split("```")[0]
+        )
+        self.assertEqual(auth_example["steps"][0]["parameters"][0]["name"], "Authorization")
+        self.assertTrue(auth_example["steps"][0]["description"])
+        worked = yaml.safe_load(blocks[-1].split("```")[0])
+        for step in worked[0]["steps"]:
+            self.assertTrue(step.get("description"), step["stepId"])
+
+    def test_requirements_name_the_lint_script(self):
+        data = json.loads((REPO / "test-api-workflows" / "requirements.json").read_text(encoding="utf-8"))
+        why = {tool["name"]: tool["why"] for tool in data["tools"]}
+        self.assertIn("scripts/arazzo_lint.py", why["uv"])
+        self.assertIn("classifies auth-header lint noise", why["vacuum"])
 
 
 if __name__ == "__main__":
````

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_openapi_coupling.py -q`
Expected: six of the seven `TestArazzoAuthLint` tests fail (`test_validation_names_every_exit_code_the_script_documents` fails through its four subtests). Only `test_summary_fields_the_skill_names_are_the_ones_the_script_prints` passes, because it exercises the script alone. Typical messages: `ValueError: substring not found` (no `## Authentication` section yet), `'- **3**:' not found in '## Validation...`, and the lint command not found in "Validation". The 13 older tests still pass.

- [ ] **Step 3: Update `test-api-workflows/skills/arazzo/SKILL.md`**

````diff
--- a/test-api-workflows/skills/arazzo/SKILL.md
+++ b/test-api-workflows/skills/arazzo/SKILL.md
@@ -53,6 +53,16 @@
   (created ids, tokens, cursors). Default `successCriteria` is a
   `$statusCode` check against the 2xx code the spec declares for that
   operation.
+- Every step carries a non-empty `description` saying what the call does in
+  the journey; the linter warns on a step without one.
+- Credentials follow the authoring reference's "Authentication" section. When
+  the operation's effective `security` names an HTTP bearer or basic scheme,
+  or an apiKey scheme sent in a header, pass the credential as an `in: header`
+  step parameter fed from a workflow input; never write a credential value
+  into the document. An operation with no effective security gets no
+  credential parameter. A scheme the reference does not map (oauth2,
+  openIdConnect, apiKey in query or cookie, mutualTLS) is called out at the
+  gate for the user to decide.
 - The skip criterion is "not API-shaped", not the persona's kind: automation personas
   (CI, integrations, API clients) are usually API-shaped and are mapped like any other.
 - A journey that is **not API-shaped** (a CLI or UI actor with no operation
@@ -63,16 +73,18 @@
 Before writing anything, present the full mapping as a table — journey →
 proposed steps → operations — with unmapped steps and skipped journeys called
 out explicitly. When the block has `clusters`, group the table by cluster, in
-cluster order. The user approves, edits, or drops entries. Nothing is
-emitted until they respond.
+cluster order. Name the security scheme each workflow authenticates with and
+the workflow input that carries its credential. The user approves, edits, or
+drops entries. Nothing is emitted until they respond.
 
 ## Emission
 
 - Write to the `arazzo_spec` path from the config (default `arazzo.yaml` at
   the repo root, the spec's recommended entry-document name).
-- Document header: `arazzo: 1.0.1`. `info` from the repo's name and version;
-  `sourceDescriptions` pointing at the OpenAPI spec by relative path with
-  `type: openapi`.
+- Document header: `arazzo: 1.0.1`. `info` from the repo's name and version,
+  with a non-empty `summary` and `description`; exactly one
+  `sourceDescriptions` entry, pointing at the OpenAPI spec by relative path
+  with `type: openapi`.
 - If the target file already exists, summarize what would change and ask
   before overwriting.
 - If a committed `apis.yaml` exists at the repo root without an Arazzo entry,
@@ -80,12 +92,53 @@
 
 ## Validation
 
-After emission, validate the document with `redocly`, `spectral`, or `vacuum`
-if one is on PATH, and report its findings. Otherwise run a structural
-self-check — every referenced `operationId` resolves against the OpenAPI
-spec, every `dependsOn` names an emitted workflow, every referenced step
-output exists — and state explicitly that no external validator ran.
+After emission, lint the document. Validation succeeds only with zero findings
+other than known auth-header noise. Severity does not matter: a warning or a
+hint counts.
 
+1. Run the lint script. It runs `vacuum` itself and checks its own inputs:
+
+       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py --arazzo <arazzo_spec> --openapi <openapi_spec>
+
+   It prints one JSON summary and exits with one of:
+
+   - **0**: no finding other than known noise. Report success.
+   - **1**: `other.count` findings remain. Report `other.by_rule` and the
+     listed findings (rule, severity, line, message). Fix the ones that are
+     defects in the emitted document and run the script again; a fix that
+     would change the approved mapping goes back to the user. Never report
+     success while `other.count` is above zero.
+   - **3**: `vacuum` is not installed. Go to step 2.
+   - **2**: the script could not lint; its one `{"error": ...}` line says why.
+     Report that line and go to step 2, saying that the vacuum classification
+     did not run.
+
+   On exit 0 or 1, report each `known_noise.groups[]` entry as one line, and
+   do not list those findings one by one:
+
+   > `<count>` `arazzo-parameter` findings are known noise: the `<header>`
+   > header carries the `<scheme>` security scheme, which the OpenAPI spec
+   > does not declare as a parameter.
+
+   Known noise is an `arazzo-parameter` finding on a header that carries a
+   security scheme of the step's target operation (see "Authentication" in
+   the authoring reference). The script decides; never reclassify a finding
+   by hand. Relay every `notes[]` entry.
+
+   A credential header the user approved at the gate for a scheme the
+   reference does not map is never known noise. Leave it in the document,
+   report its findings as unclassified auth findings, and say that validation
+   did not succeed for that reason.
+
+2. Without the script's result, validate with `redocly` or `spectral` if one
+   is on PATH and report its findings as they are. Nothing is classified
+   there, so success needs zero findings.
+
+3. Otherwise run a structural self-check — every referenced `operationId`
+   resolves against the OpenAPI spec, every `dependsOn` names an emitted
+   workflow, every referenced step output exists — and state explicitly that
+   no external validator ran.
+
 ## Run report
 
 Optional. When `report:project` is an available skill, invoke it by name, handing it the journeys doc (with
@@ -99,5 +152,7 @@
 - Never invent operations: a step that cannot bind to the OpenAPI spec is
   surfaced at the gate, not fabricated.
 - Journeys the user removed or dropped at the gate stay out of the document.
+- Never report the document as valid while a lint finding other than known
+  auth-header noise remains.
 - Never invoke another plugin's scripts by path; `/test-api-workflows:init` and
   `/test-integration:integration-test-plan` are invoked as skills.
````

- [ ] **Step 4: Update `test-api-workflows/references/arazzo-authoring.md`**

````diff
--- a/test-api-workflows/references/arazzo-authoring.md
+++ b/test-api-workflows/references/arazzo-authoring.md
@@ -9,6 +9,8 @@
 arazzo: 1.0.1
 info:
   title: <project> workflows
+  summary: <one line saying what these workflows cover>
+  description: <where the workflows came from and which API they exercise>
   version: 1.0.0
 sourceDescriptions:
   - name: api                    # referenced by operation bindings
@@ -32,12 +34,12 @@
 
 ```yaml
 - stepId: create-order
-  description: Create the order from the cart
+  description: Create the order from the cart   # required: the linter warns without it
   operationId: createOrder          # must exist in the source description
   # or, when the spec has no operationIds:
   # operationPath: '{$sourceDescriptions.api.url}#/paths/~1orders/post'
   parameters:
-    - name: X-Api-Key
+    - name: X-Api-Key               # a header the operation declares as a parameter
       in: header
       value: $inputs.apiKey
   requestBody:
@@ -60,6 +62,75 @@
 | `$inputs.<name>` | a workflow input |
 | `$sourceDescriptions.<name>.url` | a source description's URL (for operationPath) |
 
+## Authentication
+
+Arazzo 1.0 has no auth construct, so a credential travels like any other
+header: a step parameter fed from a workflow input, never a literal value.
+Which header depends on how the OpenAPI spec models auth for the step's
+operation.
+
+**The operation declares the header as a parameter.** Pass it as "Step shape"
+shows. Nothing else is needed.
+
+**The spec models auth through `components.securitySchemes`.** The header is
+then not a parameter of the operation (OpenAPI ignores a header parameter
+named `Authorization`), but the step still has to send it. Find the
+operation's effective security: its own `security` when it has one
+(`security: []` means none), otherwise the document's top-level `security`.
+For each scheme it names:
+
+| Scheme in `components.securitySchemes` | Step parameter |
+|---|---|
+| `type: http`, `scheme: bearer` | `Authorization`, `in: header`, `value: 'Bearer {$inputs.token}'` |
+| `type: http`, `scheme: basic` | `Authorization`, `in: header`, `value: 'Basic {$inputs.basicCredentials}'` (the base64 `user:password` pair) |
+| `type: apiKey`, `in: header` | the scheme's `name`, `in: header`, `value: $inputs.apiKey` |
+| anything else (`oauth2`, `openIdConnect`, `apiKey` in query or cookie, `mutualTLS`) | not mapped: raise it at the gate |
+
+When the operation offers alternative schemes, pick one mapped scheme and name
+it at the gate. An operation with no effective security gets no credential
+parameter.
+
+```yaml
+inputs:
+  type: object
+  properties:
+    token: { type: string }
+steps:
+  - stepId: create-order
+    description: Create the order from the cart
+    operationId: createOrder          # secured by the bearerAuth scheme
+    parameters:
+      - name: Authorization
+        in: header
+        value: 'Bearer {$inputs.token}'
+```
+
+### Known lint noise
+
+`vacuum` checks every step parameter against the parameters its target
+operation declares. A scheme-backed header is not one of them, so every step
+that sends it draws one `arazzo-parameter` error:
+
+    parameter "authorization" in header is not declared by the target operation
+
+That is expected and is not a defect in the document. The skill's Validation
+step runs `scripts/arazzo_lint.py`, which counts these findings per scheme as
+known noise and treats every other finding, at any severity, as a real one. A
+finding is known noise only when all of these hold:
+
+- its rule is `arazzo-parameter` and its message is the one above, for a
+  header;
+- it points at an `in: header` step parameter of this document;
+- the document has exactly one source description, and the step's
+  `operationId` or `operationPath` resolves to one operation in the OpenAPI
+  spec;
+- the header is the one a scheme in that operation's effective security
+  travels in, by the table above (header names compare case-insensitively).
+
+So an `Authorization` header on an operation with `security: []`, a credential
+header for a scheme the operation does not use, and any undeclared header that
+carries no credential are all reported as real findings.
+
 ## Mapping doctrine (journeys → workflows)
 
 - One workflow per kept, confirmed journey; a journey whose `status` is
@@ -67,6 +138,7 @@
   to `[A-Za-z0-9_\-]+`; `dependsOn` = the journey's `depends_on` edges.
 - Decompose the narrative into calls; bind every step to a real operation.
   `operationId` preferred; `operationPath` only when the spec declares no ids.
+  Give every step a non-empty `description`.
 - Chain state explicitly: anything a later step needs (created id, token,
   cursor) becomes an `outputs` entry on the producing step and a runtime
   expression on the consumer. Do not restate literals the API returns.
@@ -96,6 +168,7 @@
   dependsOn: [build-cart]
   steps:
     - stepId: create-order
+      description: Create the order from the cart
       operationId: createOrder
       requestBody:
         contentType: application/json
````

- [ ] **Step 5: Update `test-api-workflows/requirements.json`**

````diff
--- a/test-api-workflows/requirements.json
+++ b/test-api-workflows/requirements.json
@@ -5,7 +5,7 @@
     {
       "name": "uv",
       "required": true,
-      "why": "init runs scripts/find_specs.py via `uv run`",
+      "why": "init runs scripts/find_specs.py and arazzo runs scripts/arazzo_lint.py via `uv run`",
       "probe": ["uv", "--version"],
       "install": {
         "macos": "brew install uv",
@@ -25,7 +25,7 @@
     {
       "name": "vacuum",
       "required": false,
-      "why": "preferred external validator for OpenAPI candidates and emitted specs",
+      "why": "preferred external validator for OpenAPI candidates; arazzo lints the emitted document with it and classifies auth-header lint noise, which redocly and spectral cannot",
       "probe": ["vacuum", "version"],
       "install": {
         "macos": "brew install daveshanley/vacuum/vacuum",
````

- [ ] **Step 6: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_openapi_coupling.py tests/test_openapi_arazzolint.py tests/test_env_declarations.py -q`
Expected: all pass (`tests/test_openapi_coupling.py` alone: `20 passed`).

- [ ] **Step 7: Check the reference against the linter (only when `vacuum` is on PATH)**

The fixture `noise-only.arazzo.yaml` is the document the updated reference describes. Run:

```bash
uv run --script test-api-workflows/scripts/arazzo_lint.py \
  --arazzo tests/fixtures/arazzo_auth_lint/noise-only.arazzo.yaml \
  --openapi tests/fixtures/arazzo_auth_lint/openapi.yaml
```

Expected: exit 0, `"other": {"count": 0, ...}`, `"clean": true`. If `vacuum` is absent the script exits 3; say so in your report and skip this step.

- [ ] **Step 8: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 9: Commit**

```bash
git add test-api-workflows/skills/arazzo/SKILL.md test-api-workflows/references/arazzo-authoring.md \
  test-api-workflows/requirements.json tests/test_openapi_coupling.py
git commit -m "fix(test-api-workflows): arazzo validation classifies auth-header lint noise and requires zero other findings (#143)"
```

---

## Review checklist (for the task reviewer)

- Definition of Done A: the five done-gate commands were run after each task and their output is shown.
- B: the fail-closed list in Task 1 "Behavior" item 4 has a test for each condition (`OTHER_CASES` in `tests/test_openapi_arazzolint.py`), and unrecognized report shapes and severities are rejected with a test (`_bad_reports`).
- C: the recorded-report tests pass without vacuum; the live tests are skipped, not failed, when vacuum is absent.
- D: `test_out_holds_every_classified_finding_and_a_second_run_replaces_it` covers the second run.
- E: the reference's quoted vacuum message equals the script's regex (`test_reference_authentication_section_matches_the_script`).
- No file outside the two tasks' lists changed; no version moved; `git diff --stat` shows only the files in "File structure".

## Follow-ups for the main session (not part of this plan)

- This plan lives in the session scratchpad. Copy it to `docs/superpowers/plans/2026-12-04-arazzo-auth-lint-143.md` on the work branch before dispatching Task 1.
- Open question for Eric (the plan follows the decision's literal mapping, so nothing is blocked): should `oauth2` and `openIdConnect` schemes also map to `Authorization`? As planned their findings stay "other": for an API secured that way the skill keeps the gate-approved header, reports the findings as unclassified, and says validation did not succeed. Mapping them would be a one-line change in `_scheme_header` plus moving two rows between the test tables.
- Candidate issue: `find_specs.py` still treats vacuum as an OpenAPI-only validator, so `init` verifies an existing Arazzo document with `redocly` only. vacuum 0.43.0 lints Arazzo natively.

---

## Appendix A: design spec

Content for `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md`:

````markdown
# Arazzo auth-header lint noise: design note

Issue: #143 (`test-api-workflows:arazzo` emits auth headers that fail the `arazzo-parameter` lint rule).
Date: 2026-12-04. Target location in the repository: `docs/superpowers/specs/2026-12-04-arazzo-auth-lint-design.md`.

## Problem

When an OpenAPI spec models auth through `components.securitySchemes`, the credential header is not a parameter
of any operation. OpenAPI 3.0.3 says so directly (Parameter Object): "If `in` is "header" and the `name` field is
"Accept", "Content-Type" or "Authorization", the parameter definition SHALL be ignored." Arazzo 1.0 has no auth
construct, so the skill passes the credential as a step header parameter. `vacuum` checks every step parameter
against the parameters the target operation declares, and reports one error per authenticated step:

    arazzo-parameter: parameter "authorization" in header is not declared by the target operation

Reproduced with vacuum 0.43.0 on a four-operation fixture. The issue reports 121 such errors from the tmi run; a
local run of vacuum's default Arazzo rules on a working copy of that repository's journeys document gave 157
findings, every one `arazzo-parameter` on `Authorization`. The skill's Validation section has no rule for such
findings and does not require a clean lint, so it reported success.

A second gap surfaced while reproducing: a document built exactly from today's authoring reference also draws
`arazzo-info-description` (warning), `arazzo-info-summary` (hint) and `arazzo-step-description` (warning), because
the reference's skeleton has no `info.summary` or `info.description` and its worked example has a step with no
`description`.

## Decision

**[Eric] Emit and classify.** Keep emitting the auth header as a step parameter. The skill's Validation step
recognizes `arazzo-parameter` findings on headers that correspond to the target operation's effective security
scheme (HTTP bearer or basic maps to `Authorization`; apiKey in header maps to its `name`), reports them as one
known-noise count naming the scheme, and requires zero other lint findings for success. The authoring reference
gains an auth section. A fixture OpenAPI spec with `securitySchemes` bearer auth is added, with tests.

This decision is closed. The rest of this note is the mechanism, which is the architect's choice within it.

## Off-the-shelf options (build versus adopt)

vacuum can already silence findings: an ignore file (`--ignore-file`, `vacuum generate-ignorefile`), inline
`x-lint-ignore`, or a ruleset that turns `arazzo-parameter` off. None of them can decide by the target
operation's security scheme. A ruleset switch also hides genuinely undeclared parameters; an ignore file lists
document paths, must be regenerated for every emitted document, and hides findings rather than counting them.
The decision asks for classification and a count, so the recommendation is to build a small script and adopt
vacuum unchanged as the linter.

## Mechanism (architect's choice)

A script, `test-api-workflows/scripts/arazzo_lint.py`, not SKILL.md prose. The plugin had no validation script
(`find_specs.py` serves `init` only), but classifying a finding means resolving step, operation, effective
security and header for every finding, more than a hundred times in the tmi case. Prose cannot do that
repeatably, and a script can be tested against recorded vacuum output.

- Invocation: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py --arazzo ARAZZO --openapi OPENAPI
  [--report VACUUM.json] [--out FILE]`. PEP 723 header, one dependency (`pyyaml`).
- It runs vacuum itself: `vacuum lint -b -q --no-update-check --fail-severity none --format json ARAZZO`.
  Observed contract (vacuum 0.43.0, and vacuum's `ARAZZO.md`): exit 0 with a JSON array on stdout, one entry per
  finding with `code`, `path`, `message`, `severity` (0 error, 1 warn, 2 info, 3 hint), `range` and `source`;
  exit 2 with an empty stdout for an input or tool error. `--report` classifies a saved report instead and does
  not run vacuum (used by the tests, and for a report produced with a repository's own ruleset).
- Output: one JSON summary on stdout (`known_noise.count`, `known_noise.groups[]` of scheme, header and count;
  `other.count`, `other.by_rule`, at most 20 listed `other.findings`; `notes[]`; `clean`). `--out` writes every
  classified finding to a file.
- Exit codes: 0 clean (no finding other than known noise), 1 other findings remain, 2 usage or input error or a
  vacuum failure (one `{"error": ...}` line on stderr), 3 vacuum is not on PATH and no `--report` was given.

### Classification rule (fail-closed)

A finding is known noise only when all of these hold. Anything else is "other".

1. `code` is `arazzo-parameter` and `message` matches
   `parameter "<name>" in header is not declared by the target operation`.
2. `source`, when present, names the Arazzo document.
3. `path` resolves in the Arazzo document to a step parameter with `in: header` whose `name` equals the name in
   the message, compared case-insensitively (vacuum lowercases it).
4. The document declares exactly one source description, and the step's `operationId` (plain or
   `$sourceDescriptions.<name>.<id>`) or `operationPath` (`{$sourceDescriptions.<name>.url}#/paths/...`) resolves
   to exactly one operation in the OpenAPI spec.
5. That operation's effective security (its own `security` when present, including `[]`, otherwise the root
   `security`) names a scheme in `components.securitySchemes` whose header equals the parameter name:
   `type: http` with `scheme` bearer or basic gives `Authorization`; `type: apiKey` with `in: header` gives its
   `name`.

A report that is not a JSON array of well-formed findings, or that carries an unrecognized severity, is rejected
with exit 2.

### "Zero other findings" covers every severity

The decision's wording is taken literally: a warning or a hint is a finding. For success to be reachable, the
authoring reference and the skill's Emission section add `info.summary`, `info.description` and a `description`
on every step. A fixture document built that way lints to exactly the three auth findings and nothing else.

### Other validators

`redocly` and `spectral` do not produce `arazzo-parameter`, and nothing is classified for them. The skill tries
the script first; on exit 3 (no vacuum) or 2 (could not lint) it falls back to `redocly` or `spectral`, reports
their findings as they are and requires zero. The structural self-check stays the last resort.

## Stated limitations

- Schemes outside the decision's mapping are not classified: `oauth2`, `openIdConnect`, `http` with another
  scheme, `apiKey` in query or cookie, `mutualTLS`. Their findings stay "other", so a document for such an API
  cannot reach a clean validation. The skill raises those schemes at the human gate; a credential header the
  user approves there stays in the document, its findings are reported as unclassified auth findings, and
  validation is reported as not succeeded for that reason.
- Swagger 2.0 `securityDefinitions` is not read; findings stay "other".
- A document with more than one source description is not classified at all; the summary says so in `notes[]`.
- No minimum vacuum version is declared in `requirements.json`: Arazzo linting was recorded on 0.43.0 only (the
  first vacuum release notes that mention Arazzo are v0.33.0, which was not tested). An older vacuum fails on
  its own, and the script reports that as exit 2.

## State

The script is stateless and read-only apart from `--out`. A second run gives the same output and replaces the
`--out` file. Overlapping runs do not interact. There are no leftovers from a failed run.

## What does not change

- No plugin or contract version moves.
- No skill is added, removed or renamed, so none of the derived-artifact steps in `CLAUDE.md` apply except
  `test-api-workflows/requirements.json`, where two `why` strings change (`uv`, `vacuum`). No tool is added.
- `find_specs.py` still lists vacuum as an OpenAPI-only validator for `init`. Letting `init` verify an existing
  Arazzo document with vacuum is a separate follow-up.

## Testing

`tests/fixtures/arazzo_auth_lint/` holds one OpenAPI spec (root `bearerAuth`, one operation on `apiKeyAuth`, one
with `security: []`), two Arazzo documents and their recorded vacuum 0.43.0 reports. `tests/test_openapi_arazzolint.py`
classifies the recorded reports, mutates them to prove each fail-closed rule, rejects malformed reports, drives
the vacuum path through a stub on PATH, and, when vacuum is installed, checks that the installed version still
reports the recorded auth noise. `tests/test_openapi_coupling.py` ties the SKILL.md and reference wording to the
script's constants.
````
