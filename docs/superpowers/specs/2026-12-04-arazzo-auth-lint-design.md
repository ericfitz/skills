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
4. The document declares exactly one source description, whose `type` is `openapi` or absent, and the step's
   `operationId` (plain or `$sourceDescriptions.<name>.<id>`) or `operationPath`
   (`{$sourceDescriptions.<name>.url}#/paths/...`) resolves to exactly one operation in the OpenAPI spec. A
   qualified `operationId` or an `operationPath` must name that one source description. **[controller ruling]
   fail closed on spec mismatch**: the source description's `url`, resolved against the Arazzo document's
   directory, must be an existing local path that is the same file as `--openapi`. A remote `http(s)` url, a
   missing file or a different file skips classification entirely: every finding is "other" and `notes[]` gives
   the reason. A single source of `type: arazzo` also skips with a `notes[]` reason.
5. That operation's effective security (its own `security` when present, including `[]`, otherwise the root
   `security`) names a scheme in `components.securitySchemes` whose header equals the parameter name:
   `type: http` with `scheme` bearer or basic gives `Authorization`; `type: apiKey` with `in: header` gives its
   `name`. **[controller ruling] oauth2/openIdConnect map to Authorization (RFC 6750)**: OAuth 2.0 and OpenID
   Connect tokens are sent as `Authorization: Bearer`.

A report that is not a JSON array of well-formed findings, or that carries an unrecognized severity, is rejected
with exit 2.

### "Zero other findings" covers every severity

The decision's wording is taken literally: a warning or a hint is a finding. For success to be reachable, the
authoring reference and the skill's Emission section add `info.summary`, `info.description` and a `description`
on every step. A fixture document built that way lints to exactly the three auth findings and nothing else.

### Other validators

`redocly` and `spectral` do not produce `arazzo-parameter`, and nothing is classified for them. The skill tries
the script first; on exit 3 (no vacuum) it falls back to `redocly` or `spectral`, reports
their findings as they are and requires zero. The structural self-check stays the last resort.
**[controller ruling] exit 2 is never success**: if the error line starts with `vacuum exited` or names `--arazzo`,
the skill fixes the document and reruns the script; otherwise it reports the error and stops. The fallback
validators never apply to exit 2.

## Stated limitations

- Schemes outside the mapping are not classified: `http` with another scheme (the `oauth2` and `openIdConnect`
  types are mapped by the controller ruling above), `apiKey` in query or cookie, `mutualTLS`. Their findings
  stay "other", so a document for such an API cannot reach a clean validation. The skill raises those schemes at the human gate; a credential header the
  user approves there stays in the document, its findings are reported as unclassified auth findings, and
  validation is reported as not succeeded for that reason.
- Swagger 2.0 `securityDefinitions` is not read; findings stay "other".
- A document with more than one source description is not classified at all; the summary says so in `notes[]`.
- No minimum vacuum version is declared in `requirements.json`: Arazzo linting was recorded on 0.43.0 only (the
  first vacuum release notes that mention Arazzo are v0.33.0, which was not tested). An older vacuum fails on
  its own, and the script reports that as exit 2.

## State

The script is stateless and read-only apart from `--out`. A second run gives the same output and replaces the
`--out` file. `--out` is refused (exit 2) when it is the same file as `--arazzo`, `--openapi` or `--report`.
Once the inputs validate, any previous `--out` file is removed before vacuum runs, so a failed run leaves no
file that looks current. Overlapping runs on one `--out` path race and the last writer wins; give each run its own.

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
