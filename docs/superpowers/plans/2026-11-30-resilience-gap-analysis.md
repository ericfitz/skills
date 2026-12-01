# discover:resilience — monitoring and resilience gap analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `discover:resilience` (ericfitz/skills#50): for every run-lifecycle, non-package dependency and applicable failure mode, state what handling exists (cited), what is required, a status, and a remediation item with an expected signal, as a validated contract plus an HTML report.

**Architecture:** `depscan.py` gains four intermediate `findings` keys (instrumentation, fallback, alarm, health-check evidence). A new stdlib package `discover/scripts/resiliencelib/` turns the `synthesis` contract plus the scan into a deterministic worklist (one item per dependency and mode, with script-correlated evidence), validates the LLM-written contract against a deterministic status floor and citation resolution, and renders the report through a small shared page shell extracted from `reportlib`. The failure-mode vocabulary and the baseline live in one data file that every script reads.

**Tech Stack:** Python stdlib only (scripts run as `uv run --script X.py` or `python3 X.py`), `unittest.TestCase`/pytest tests in flat `tests/`, the repo's stdlib JSON-schema subset validator (`discover/scripts/validate.py`).

**Spec:** `docs/superpowers/specs/2026-11-30-resilience-gap-analysis-design.md`. Read it first; it is authoritative where this plan is terse. Line numbers below were checked against `main` at `f6ea293`; if one has moved, find the quoted text with `rg -n <text> <path>`.

## Global Constraints

- **Done gate, every task, before claiming done** (all five; a subset is not done):
  `uv run ruff check . && uv run ruff format --check . && uv run pytest -q && uv run scripts/gen_codex_manifests.py --check && bash scripts/verify-marketplace.sh`
  The full pytest run is about 1,500 tests and takes roughly three minutes: start it with `run_in_background: true` and wait with Monitor; do not chain `sleep`.
- The Bash tool runs zsh: unquoted `$VAR` is not word-split, and a bare word starting with `=` is expanded as a command path (quote it).
- Python only through `uv run`; never `python`, `pytest`, `pip` or `ruff` directly. ruff is the only linter and formatter.
- Search with `rg` and always give a path (`rg PATTERN .`). Anything beyond a one-liner goes in a script file run with `bash`, starting `set -euo pipefail`, using absolute paths. Bash scripts must pass `shellcheck` (SC1091, an unfollowed `source`, is the one accepted note). `scripts/verify-marketplace.sh` has 13 existing findings; add none.
- **No version changes:** no `plugin.json`, no `depscanlib.VERSION` (`1.3.0`), no existing `contract_version`. Ask before bumping anything.
- Scripts stay stdlib-only, runnable both ways, and read-only against the target: they read files and count lines, and never print file content. The one file written is the HTML report, atomically.
- **Reruns:** every script is a pure function of its inputs; a second run gives byte-identical output (sorted keys, sorted lists), and there is no state to clean up after a failed run.
- New CLIs carry the `uv run --script` header of `discover/scripts/health.py:1-5` and its `main(argv=None)` shape.
- CLI failure convention: one `{"error": ...}` JSON object on stderr and exit 2 (`jsonargs.JsonErrorParser`); a validator prints one error per line on stdout and exits 1.
- **No secret values:** scan records carry a callee or a declared name and a location, never argument text, command text or a value.
- The eight dependency SKILL.md files and the `dependency-model` shortcut are not edited. Do not add `resilience` to `DEPENDENCY_SKILLS` or `DEPENDENCY_SCHEMAS`.
- Do not write "subagent" in the new SKILL.md (`tests/test_plugin_structure.py:105` would then require a fallback block).
- Tests: flat `tests/`, the `sys.path.insert` preamble of `tests/test_depscan_cli.py:9-11`, fixtures built with `tests/repobuilder.py::build_repo`. Prose tests compare lowercased, whitespace-collapsed text (`assert_phrase_in`, `tests/test_dependency_model_coupling.py:34-53`).
- American English. Conventional-commit messages ending with the session's attribution lines. Work on branch `feat/50-resilience`; never open a pull request, and do not merge (Eric decides).

## Review Focus

1. A dependency whose call sites are all in an unscanned language (Rust, Java) must be `not_assessable`, never `gap`; a dependency with sites in both a scanned and an unscanned language is not forced. → Tasks 5, 6.
2. Evidence that exists only under `tests/`, `docs/` or `vendor/` must not lift the floor. → Task 5 `test_only_first_party_records_correlate`.
3. A citation that is absolute, contains `..`, goes through an unsafe symlink, names a missing file or a line past the end must be reported by name, never a traceback and never a read outside `scan_root`. → Task 6.
4. A matched log call or compose `healthcheck.test` line carrying a password must leave no argument text in the index. → Tasks 2, 3.
5. A `<run_dir>/depscan.json` written before this change (keys missing) must exit 2 with a re-scan instruction, not read as "no instrumentation". → Task 5.
6. A `failed` or absent category must be stated in `coverage.categories` and the report banner, never read as "nothing to fix". → Tasks 5, 8.
7. Hostile strings (`<script>`, `</pre>`) in any contract text must be inert in the HTML, and a `proposed` finding must never be in the gap count. → Task 8.

## Verified facts (the spec's open claims, checked in code)

- **No published contract changes.** `findings` is assembled in `discover/scripts/depscanlib/report.py:15-25,52-59` and appears in no schema under `discover/references/contracts/` (only two description strings mention `findings.dynamic_loads` / `depscan.py`). The only pins are tests: `FINDING_KEYS` at `tests/test_depscan_cli.py:19-29` and `scan_version == "1.3.0"` at `:57,:116`. New keys extend the intermediate index only. `scan_version` stays `1.3.0`, as it did when `dynamic_loads` was added.
- **`coverage.skipped` must not be reused for alarm formats.** It drives `coverage.confidence` (`report.py:28-38`), which every discovery envelope copies into `scan.confidence`. Alarm-format coverage goes in a new key, `coverage.alarm_formats`.
- **Terraform:** `.tf`/`.tfvars` are only listed in `files.iac` (`depscanlib/files.py:18,67`); no Terraform content is scanned beyond the language-agnostic literals (`running-discovery.md:78-79` says so). The alarm scan is new.
- **Kubernetes:** `files.k8s` is any `.yaml`/`.yml` whose first 4096 bytes hold `apiVersion:` and `kind:` (`files.py:33-35,69`). `scan_k8s` (`depscanlib/k8s.py:95`) reads only Service, Ingress, NetworkPolicy, `containerPort` and `secretKeyRef`; `scan_resources` reads limits. A `PrometheusRule` manifest already lands in `files.k8s`, so the new scanner reuses `split_docs` and `doc_kind_and_name` (`k8s.py:24,36`). Probes are scanned nowhere.
- **Compose:** `files.compose` is four file names (`files.py:7`); only resource limits are scanned (`resources.py:139`, service name tracked by `SERVICE_RE` at `:89`). No health check is scanned; layer 1's `resilience.health_check` is written by the `service` skill reading the file (`resilience-signatures.md:72-74`).
- **What a compose health check contributes (decision B4):** a `health_checks` record of kind `health_check` for the compose service block it sits in. It counts toward the floor for `unavailable` only. It is an orchestrator-local check, not an operator-visible signal, so SKILL.md says a health check alone is `partial`.
- **Layer-1 correlation is LLM-made** (`service/SKILL.md` step 8), so the floor needs its own deterministic rule (decision B2).
- **Test traps:** `tests/discover_origins.py` lists must name every skill and schema, but `DEPENDENCY_SCHEMAS` bans `remediation`, `priority` and `reachable` (a substring of `unreachable`) at `tests/test_dependency_model_contracts.py:273,282`, and the eight `DEPENDENCY_SKILLS` ban "remediation" and "chaos test" at `tests/test_dependency_model_coupling.py:169`. The new skill and schema get their own origin tuples. The `PLUGINS` string is pinned at `coupling.py:311-316`. `validate.py` has no `$defs`, `#` refs, `oneOf`, `if` or `pattern`, so conditional rules live in the semantic validator. `tests/test_profile_html_cli.py:130` patches `cli.os.replace`, so `profile_report.py` is not edited.

## Builder decisions (spec left open or silent; listed for Eric's review)

- **B0 The floor can be lifted by unrelated evidence (design question for Eric, not resolved here).** Correlation B2 is by file and by name, so an error log that has nothing to do with the dependency still makes `gap` invalid. This plan keeps the spec's floor unchanged and gives the skill one valid form for that case: `partial`, the record cited with a `description` saying why it is doubtful, `confidence: low`, an assumption naming the finding, and the remediation a gap would get. The alternative, a `dismissed[]` list with reasons that lets `gap` stand, changes the approved floor and needs Eric's decision.
- **B1 One source.** `discover/references/failure-modes.json` is the only place the mode vocabulary, category applicability, condition mapping, baseline and floor kinds live. The schema carries no mode enum (proposed modes are open strings anyway); the validator enforces membership.
- **B2 Deterministic correlation.** The script correlates a scan record to a dependency when the record is `path_class: first-party` and (a) source records: its `file` is one of the dependency's call-site files; (b) `alarm_defs`: the alarm `name` or `resource`, slugged, contains the dependency's slugged `name` (3+ characters); (c) `health_checks`: a dependency evidence `file:line` falls inside the record's compose service block. Only these count for the floor. The LLM may cite other scan records by import or wrapper link, as layer 1 does.
- **B3 Applicability.** By category, per the approved table, plus one filter: `insufficient_resource` applies to platform `details.kind` in `cpu`, `memory`, `disk`, `gpu`, `cloud-service`. `arch`, `os` and `runtime-version` entries get no findings (`FIXED_PLATFORM` at `discover/scripts/depgraphlib/health.py:24` already keeps them out of health) and are counted in `coverage.excluded.not_applicable`. Inbound network listeners are kept.
- **B4 Health check floor** as stated above. Kubernetes probes and dashboard definitions are not scanned in v1.
- **B5 Condition mapping** is the spec's, literally: `bound` to `high_latency`; `presence` to `unresolvable`, `unreachable`, `config_missing`, `config_invalid`; `upstream_health` to the four service modes. Platform `bound` and security `presence` conditions map to no mode, so those findings use the baseline. One-table edit if Eric wants otherwise.
- **B6 Outputs.** Contract: `<run_dir>/resilience.json`, and emitted in the reply. Report: `docs/resilience.html` in the target for a working-tree run when `docs/` exists, else `<run_dir>/resilience.html`; always the run dir for `--ref`; `--out` overrides. The report embeds the raw contract text and its SHA-256.
- **B7 Sweep bound.** At most 20 files per dependency (call-site files first, then direct callers) and 200 files per run. A dependency cut off by the run limit is recorded `truncated: true`.
- **B8 Remediation location.** `where` is `{path, line, new_file}`. `new_file: true` means the path must not exist; otherwise the path must exist and `line`, when not null, must be in range.
- **B9 Exposure input.** `--exposure <synthesis.exposure.json>` is read as a `synthesis` document with `journey:<id>` entries in `required_for[]` (#54 is not built yet). A finding's `journeys[]` is the union over every health condition whose `subject_id` is the dependency.
- **B10 `contract_version`** of the new contract starts at `1.0.0`. That is a first value, not a bump.

## File structure

| File | Responsibility |
|---|---|
| `discover/references/failure-modes.json` (new) | The one table: vocabulary, applicability, condition mapping, baseline, floor kinds |
| `discover/scripts/resiliencelib/{__init__,modes,evidence,check,render}.py` (new) | Table loader; worklist and correlation; status floor and citations; HTML body |
| `discover/scripts/resilience_evidence.py`, `resilience_check.py`, `resilience_report.py` (new) | CLIs |
| `discover/scripts/depscanlib/handling.py`, `alarms.py` (new); `source.py`, `report.py` (modify) | Scan extensions |
| `discover/references/handling-signatures.md` (new) | Human spec of the new pattern tables, kept in step by test |
| `discover/scripts/reportlib/html.py`, `page.py` (new); `render.py`, `inputs.py` (modify) | Shared escape helpers and page shell |
| `discover/references/contracts/resilience.schema.json`, `examples/resilience.example.json` (new) | Contract |
| `discover/skills/resilience/SKILL.md` (new) | The skill |
| `tests/resilience_fixtures.py` and `tests/test_resilience_*.py`, `tests/test_depscan_{handling,alarms}.py`, `tests/test_reportlib_page.py` (new) | Tests |

---

### Task 1: failure-mode table and loader

**Files:**
- Create: `discover/references/failure-modes.json`, `discover/scripts/resiliencelib/__init__.py`, `discover/scripts/resiliencelib/modes.py`
- Modify: `pyproject.toml:38` (add `"resiliencelib"` to `known-first-party`)
- Test: `tests/test_resilience_modes.py`

**Interfaces:**
- Produces: `MODES_PATH: Path`; `load_modes(path: Path = MODES_PATH) -> list[dict]`; `applicable_modes(modes: list[dict], category: str, details: dict) -> list[dict]`; `HANDLING_KINDS: tuple[str, ...] = ("timeout", "deadline", "retry", "circuit-breaker", "fallback", "metric", "log", "alarm", "health_check", "validation", "other")`; `SCAN_KINDS: dict[str, tuple[str, ...]] = {"resilience_calls": ("timeout", "deadline", "retry", "circuit-breaker"), "instrumentation_calls": ("metric", "log"), "fallback_calls": ("fallback",), "alarm_defs": ("alarm",), "health_checks": ("health_check",)}`; `CONDITION_KINDS = ("presence", "bound", "upstream_health")`; `CATEGORIES = ("config", "network", "platform", "security", "service")`.
- File shape: `{"modes": [{"mode", "categories", "details_kinds"?, "observation", "condition_kinds", "baseline", "floor_kinds"}], "excluded_categories": {"package": "in-process libraries have no injectable failure; excluded"}}`. `observation` is the spec table's Observation cell, verbatim. Rows, in this order:

| mode | categories | condition_kinds | baseline | floor_kinds |
|---|---|---|---|---|
| `unavailable` | service | upstream_health | a detection signal | metric, log, alarm, health_check |
| `error_response` | service | upstream_health | the error handled and signaled | retry, circuit-breaker, fallback, metric, log, alarm |
| `high_latency` | service, network | bound, upstream_health | a bounded wait | timeout, deadline |
| `low_throughput` | service, network | upstream_health | a detection signal for sustained low throughput, plus stall detection for streaming and bulk transfers | metric, log, alarm |
| `unreachable` | network | presence | a detection signal | metric, log, alarm |
| `unresolvable` | network | presence | a detection signal | metric, log, alarm |
| `authentication_failed` | security | (none) | a detection signal | metric, log, alarm |
| `authorization_denied` | security | (none) | a detection signal | metric, log, alarm |
| `insufficient_resource` | platform, `details_kinds` cpu, memory, disk, gpu, cloud-service | (none) | a detection signal | metric, log, alarm |
| `config_missing` | config | presence | a detection signal | metric, log, alarm |
| `config_invalid` | config | presence | fail-fast validation and a signal | metric, log, alarm |

- [ ] **Step 0:** `git switch -c feat/50-resilience`.
- [ ] **Step 1: Write failing tests.**
  - `test_vocabulary_is_the_approved_one`: `[(m["mode"], m["categories"]) for m in load_modes()]` equals the eleven rows above, in order.
  - `test_package_has_no_modes`: `applicable_modes(modes, "package", {}) == []` and `"package" in` the file's `excluded_categories`.
  - `test_applicable_modes_by_category`: service gives four modes, network four, security two, config two.
  - `test_platform_kind_filter`: `{"kind": "memory"}` gives `["insufficient_resource"]`; `{"kind": "runtime-version"}`, `{"kind": "os"}`, `{"kind": "arch"}` give `[]`.
  - `test_every_floor_kind_is_a_scanned_kind`: each row's `floor_kinds` is a subset of the union of `SCAN_KINDS` values and of `HANDLING_KINDS`.
  - `test_malformed_table_is_rejected`: a temp file with a duplicate mode, an unknown category, an unknown condition kind, or an unknown floor kind each raises `ValueError` whose message names the offending mode and value.
  - `test_spec_mapping`: `bound` appears only on `high_latency`; `presence` only on `unreachable`, `unresolvable`, `config_missing`, `config_invalid`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_modes.py`. Expected: FAIL (`ModuleNotFoundError: resiliencelib`).
- [ ] **Step 3: Implement** the JSON file and `modes.py`. `MODES_PATH` resolves from `__file__` the way `validate.py:16` finds `CONTRACTS`.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): failure-mode vocabulary and baseline table (#50)`.

### Task 2: scan instrumentation and fallback calls in source

**Files:**
- Create: `discover/scripts/depscanlib/handling.py`, `discover/references/handling-signatures.md`
- Modify: `discover/scripts/depscanlib/source.py` (`_scan_file` `:208`, `scan_source` `:234`), `discover/scripts/depscanlib/report.py:15-25`
- Test: `tests/test_depscan_handling.py`, `tests/test_resilience_references.py`, `tests/test_depscan_cli.py:19-29`

**Interfaces:**
- Produces: `INSTRUMENTATION_PATTERNS` and `FALLBACK_PATTERNS`, each `dict[str, list[tuple[re.Pattern, str]]]` keyed `go`, `python`, `js`, `ts` (`ts` is the same list object as `js`), every pattern with exactly one capture group, the callee; `scan_handling_line(path: str, language: str, number: int, line: str, instrumentation_out: list, fallback_out: list) -> None`. Record: `{"kind", "call", "file", "line", "language"}`. `scan_source` returns two more keys, `instrumentation_calls` and `fallback_calls`; `EMPTY_FINDINGS` gains both.
- Pattern rows (the reference's row cell, one sample line, kind, expected `call`):

| table | language | row | sample | kind | `call` |
|---|---|---|---|---|---|
| instrumentation | go | `prometheus.New*` / `promauto.New*` constructor (Counter, Gauge, Histogram, Summary, optional `Vec`) | `reqs := promauto.NewCounterVec(opts, labels)` | metric | `promauto.NewCounterVec` |
| instrumentation | go | `otel.Meter` | `m := otel.Meter("api")` | metric | `otel.Meter` |
| instrumentation | go | error- or warn-level call on `slog`, `log`, `logger`, `zap`, `logrus` (`Error`, `Errorf`, `Errorw`, `Warn`, `Warnf`, `Warnw`, `Fatal`, `Fatalf`) | `slog.Error("db down", "err", err)` | log | `slog.Error` |
| instrumentation | python | `prometheus_client` | `from prometheus_client import Counter` | metric | `prometheus_client` |
| instrumentation | python | `statsd.incr`, `increment`, `gauge`, `timing`, `histogram` | `statsd.incr("db.errors")` | metric | `statsd.incr` |
| instrumentation | python | `get_meter` | `meter = metrics.get_meter(__name__)` | metric | `get_meter` |
| instrumentation | python | `error`, `exception`, `warning`, `critical` on `logger`, `logging`, `log` | `logger.exception("db down")` | log | `logger.exception` |
| instrumentation | js | `prom-client` | `import client from 'prom-client'` | metric | `prom-client` |
| instrumentation | js | `new Counter`, `Gauge`, `Histogram`, `Summary`, optionally qualified | `const c = new client.Counter({ name: 'x' })` | metric | `client.Counter` |
| instrumentation | js | `error` or `warn` on `logger`, `log`, `console` | `logger.error('db down', err)` | log | `logger.error` |
| fallback | go | `hystrix.Do` / `hystrix.Go` | `err := hystrix.Do("db", run, onFail)` | fallback | `hystrix.Do` |
| fallback | go | `fallback.<Constructor>` (failsafe-go) | `fb := fallback.WithResult(cached)` | fallback | `fallback.WithResult` |
| fallback | python | `fallback_function=` keyword | `@circuit(fallback_function=cached)` | fallback | `fallback_function` |
| fallback | js | `.fallback(` method (opossum, cockatiel) | `breaker.fallback(() => cached)` | fallback | `fallback` |

- [ ] **Step 1: Write failing tests.**
  - `tests/test_depscan_handling.py` (helper `scan(files)` as in `tests/test_depscan_source.py:18-22`): one test per language asserting the `(kind, call)` set for a file holding that language's samples; `test_records_file_line_and_language`; `test_info_level_logs_are_not_matched` (`slog.Info(...)`, `logger.info(...)`, `console.log(...)` give no record); `test_collections_counter_is_not_a_metric` (`c = Counter(words)` in Python gives no record); `test_no_argument_text_is_recorded`: `logger.error("token hunter2")` and `hystrix.Do("hunter2", a, b)` leave no `hunter2` in `json.dumps(findings)`, and each record's keys are exactly `call, file, kind, language, line`; `test_skipped_languages_get_no_records` (a `.rs` file with `logger.error(` gives none, and is counted in `skipped`); `test_build_scan_tags_path_class`.
  - `tests/test_depscan_cli.py`: add `fallback_calls` and `instrumentation_calls` to `FINDING_KEYS`.
  - `tests/test_resilience_references.py`, modeled on `TestDynamicLoadingSignaturesMatchCode` (`tests/test_dependency_model_references.py:187-222`), parsing `handling-signatures.md` sections `## Instrumentation: Go|Python|TypeScript / JavaScript` and `## Fallback: ...` with a `DOC_SAMPLES` dict holding the samples above: `test_every_table_is_parsed`, `test_ts_aliases_js`, `test_each_row_has_a_sample_and_each_sample_a_row`, `test_each_row_sample_yields_exactly_its_call_and_kind`, `test_every_pattern_is_documented_by_some_row`.
- [ ] **Step 2: Run** the three test files. Expected: FAIL (`ModuleNotFoundError: depscanlib.handling`, missing reference file, `FINDING_KEYS` mismatch).
- [ ] **Step 3: Implement.** `_scan_file` calls `scan_handling_line` inside its existing per-line loop, so each file is still read once. Write `handling-signatures.md` in the shape of `resilience-signatures.md`: purpose, the tables, "line-based, multi-line constructs are a silent miss", the same language boundary as `coverage.skipped`, "only the callee is recorded", and a pointer to `failure-modes.json` for what each kind satisfies. Add one cross-reference sentence to `resilience-signatures.md` below its last heading's text, not under a language heading (those are parsed by an existing test). Leave `SKIP_REASON` unchanged (`tests/test_depscan_source.py:192` pins it); the new reference states that skipped languages are unscanned for the new keys too.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): scan instrumentation and fallback calls (#50)`.

### Task 3: scan alarm definitions and compose health checks

**Files:**
- Create: `discover/scripts/depscanlib/alarms.py`
- Modify: `discover/scripts/depscanlib/report.py` (`EMPTY_FINDINGS`, `build_scan`), `discover/references/handling-signatures.md`, `discover/references/running-discovery.md` (`:58-84`)
- Test: `tests/test_depscan_alarms.py`, `tests/test_resilience_references.py`, `tests/test_depscan_cli.py`

**Interfaces:**
- Produces: `TERRAFORM_ALARM_TYPES = ("aws_cloudwatch_metric_alarm", "aws_cloudwatch_composite_alarm", "google_monitoring_alert_policy", "azurerm_monitor_metric_alert", "datadog_monitor", "grafana_rule_group")`; `ALARM_FORMATS: dict[str, Callable]` with keys `terraform` and `prometheus-rule` (the reserved extension point: a new format is one function registered here plus a reference row); `HEALTH_CHECK_FORMATS = ("compose-healthcheck",)`; `scan_alarms(root, files: dict) -> {"alarm_defs": list, "health_checks": list}`, each sorted by `(file, line)`.
- Records: terraform `{"kind": "alarm", "format": "terraform", "resource_type", "name", "file", "line"}` from `resource "<type>" "<name>"` lines in `files["iac"]` paths ending `.tf`; prometheus `{"kind": "alarm", "format": "prometheus-rule", "resource", "name", "file", "line"}`, one per `- alert: <Name>` line in a `files["k8s"]` document whose kind is `PrometheusRule` (`resource` is its `metadata.name` or `None`); compose `{"kind": "health_check", "format": "compose-healthcheck", "component", "file", "line", "block_start", "block_end"}`, one per `healthcheck:` key under a compose service (`block_*` are the service block's first and last line numbers), skipped when the block sets `disable: true`.
- `build_scan` adds `coverage["alarm_formats"] = sorted([*ALARM_FORMATS, *HEALTH_CHECK_FORMATS])`. `coverage.skipped` and `confidence` are untouched.

- [ ] **Step 1: Write failing tests** (`build_scan` over `build_repo` fixtures, as `tests/test_depscan_k8s.py:53-57`).
  - `test_terraform_alarm_resources`: a `.tf` with one resource of each listed type plus an `aws_s3_bucket` gives six records with the right `resource_type`, `name` and one-indexed `line`, and none for the bucket.
  - `test_tfvars_and_bicep_are_not_scanned`.
  - `test_prometheus_rule_alerts`: a two-document manifest (a `Deployment`, then a `PrometheusRule` named `db-rules` with alerts `PostgresDown` and `PostgresSlow`) gives two records with `resource == "db-rules"` and lines counted across the `---`.
  - `test_alert_key_outside_a_prometheus_rule_is_ignored`: `- alert: X` in a `ConfigMap` gives nothing.
  - `test_compose_healthcheck_block`: a compose file with services `api` and `postgres`, the latter with a `healthcheck:`, gives one record with `component == "postgres"`, the key's line, and `block_start`/`block_end` bracketing the service.
  - `test_disabled_healthcheck_is_skipped`.
  - `test_healthcheck_command_is_never_recorded`: `test: ["CMD", "mysqladmin", "ping", "-phunter2"]` leaves no `hunter2` in the JSON and the record's keys are exactly the seven above.
  - `test_coverage_names_the_alarm_formats`: `coverage["alarm_formats"] == ["compose-healthcheck", "prometheus-rule", "terraform"]`, and `coverage["confidence"] == "high"` for a repo with only supported languages.
  - `test_records_carry_path_class`.
  - `tests/test_depscan_cli.py`: add `alarm_defs` and `health_checks` to `FINDING_KEYS`.
  - `tests/test_resilience_references.py`: `TestAlarmFormatsMatchCode`: the `## Alarm and health-check formats` table's format column equals `sorted([*ALARM_FORMATS, *HEALTH_CHECK_FORMATS])`, and the Terraform resource types listed equal `TERRAFORM_ALARM_TYPES`. `TestRunningDiscovery`: the text names all four new keys and says "do not assume absence" covers alarm formats outside the table.
- [ ] **Step 2: Run** the three files. Expected: FAIL.
- [ ] **Step 3: Implement.** Line regex only, reusing `k8s.split_docs`, `k8s.doc_kind_and_name` and the indent tracking of `resources._scan_compose`. In `running-discovery.md` add the four keys where findings are described, and to "What depscan does not extract": alarm and dashboard definitions in any format outside the table (plain Prometheus rule files, Datadog or Grafana JSON, CloudFormation), Kubernetes probes, and Terraform alarms built with `for_each` over a map (one record for the block).
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): scan alarm definitions and compose health checks (#50)`.

### Task 4: `resilience` contract, worked example, shared fixture

**Files:**
- Create: `discover/references/contracts/resilience.schema.json`, `discover/references/contracts/examples/resilience.example.json`, `tests/resilience_fixtures.py`
- Modify: `tests/discover_origins.py`, `tests/test_discover_origins.py:39-45`
- Test: `tests/test_resilience_contract.py`

**Interfaces:**
- Consumes: `HANDLING_KINDS`, `CATEGORIES`, `CONDITION_KINDS` (Task 1).
- Produces (schema; every object `additionalProperties: false`): top level requires `contract_version`, `target`, `inputs`, `findings`, `assumptions`, `coverage`; optional `ref` as in `synthesis.schema.json:13-21`.
  - `inputs`: `{"synthesis_contract_version": str, "scan": {"scan_version": str, "confidence": "high"|"partial"|"low"}, "exposure": bool}`.
  - finding, required: `id` (`<dependency_id>/<failure_mode>`), `dependency_id`, `dependency_name`, `category` (enum `CATEGORIES`), `failure_mode` (string, no enum), `proposed` (bool), `requirement`, `handling`, `status` (enum `covered`, `partial`, `gap`, `not_assessable`), `confidence` (enum `high`, `low`), `remediation`; optional `proposed_reason` (string), `journeys` (array of string).
  - `requirement`: `{"source": "condition"|"baseline", "description": str, "conditions": [{"anchor_id", "kind" (enum `CONDITION_KINDS`), "subject_id"}]}`.
  - `handling[]`: `{"kind" (enum `HANDLING_KINDS`), "evidence": "file:line", "source": "scan"|"llm", "description"?: str}`.
  - `remediation[]`: `{"where": {"path": str, "line": int|null, "new_file": bool}, "action": str, "expected_signal": {"kind": "metric"|"alarm"|"log"|"behavior", "description": str, "conventions": [{"description": str, "evidence": "file:line"}]}}`.
  - `assumptions[]`: `{"claim", "why_unconfirmed", "finding_ids"?: [str]}`.
  - `coverage`: `{"skipped": [{"language", "count", "reason"}], "alarm_formats": [str], "categories": {<each of the six inventory categories, `package` included>: {"status": "discovered"|"not-applicable"|"failed"|"not-run", "confidence": "high"|"partial"|"low"|null}}, "excluded": {"package": int, "build": int, "not_applicable": int}, "sweep": {"per_dependency_limit": int, "total_limit": int, "swept": [{"dependency_id", "files": [str], "truncated": bool}]}}`.
- Produces (`tests/resilience_fixtures.py`): `FIXTURE_FILES: dict[str, str]`; `build_fixture(tmp) -> Path`; `synthesis(root) -> dict` (`synthesis.example.json` with `target` set to `root`); `contract(root) -> dict` (`resilience.example.json` with `target` set to `root`); `with_rust_only_service(doc) -> dict` (adds run service `service:legacy-queue` whose only evidence is `legacy/worker.rs:3`); `with_compose_only_service(doc) -> dict` (adds run service `service:redis-cache`, name `redis`, whose only evidence is `docker-compose.yml:24`). `FIXTURE_FILES` makes every citation in both examples resolve: `docker-compose.yml` (`postgres:` service key at line 12, its port at 15, `healthcheck:` at 19; a `redis:` service key at 23 with `healthcheck:` at 27), `internal/db/pool.go` (`promauto.NewCounter(` at 20, client construction at 41, `context.WithTimeout(` at 44, `slog.Error(` at 47, `cfg.ConnConfig.ConnectTimeout = 3 * time.Second` at 50, which no scan pattern matches), `cmd/api/main.go` (30+ lines), `infra/alarms.tf` (`aws_cloudwatch_metric_alarm` named `postgres_connections`), `k8s/rules.yaml` (`PrometheusRule` with `- alert: PostgresDown`), `legacy/worker.rs`.
- The example's findings (statuses fixed here so Tasks 6 and 8 can rely on them):

| finding id | `requirement.source` | handling | status |
|---|---|---|---|
| `service:postgres-primary/unavailable` | condition | health_check `docker-compose.yml:19`, alarm in `k8s/rules.yaml`, log `internal/db/pool.go:47` (all `scan`) | covered |
| `service:postgres-primary/error_response` | condition | log `pool.go:47` (`scan`) | partial; remediation at `pool.go:41`, signal `metric`, convention citing `pool.go:20` |
| `service:postgres-primary/high_latency` | condition | timeout `pool.go:44` (`scan`) | covered |
| `service:postgres-primary/low_throughput` | condition | metric `pool.go:20` (`scan`) | partial; remediation in `infra/alarms.tf` (`line: null`), signal `alarm` |
| `network:postgres-5432/unreachable` | condition | none | gap; remediation with `new_file: true` |
| `network:postgres-5432/unresolvable` | condition | none | gap |
| `network:postgres-5432/high_latency` | baseline | timeout `pool.go:50` (`llm`) | partial, `confidence: low`, referenced by an assumption |
| `network:postgres-5432/low_throughput` | baseline | none | gap |
| `service:postgres-primary/replica_lag` | baseline, `proposed: true` with `proposed_reason` | none | gap |

  `coverage.excluded` is `{"package": 4, "build": 0, "not_applicable": 0}` (a build-lifecycle package counts under `package`); `coverage.sweep.swept` lists `network:postgres-5432`.

- [ ] **Step 1: Write failing tests** in `tests/test_resilience_contract.py`.
  - `test_schema_and_example_validate`: `validate(example, schema, base_dir=CONTRACTS) == []`; and the CLI `validate.py resilience <example>` exits 0.
  - `test_enums_are_pinned`: status, confidence, signal kind, handling source and requirement source enums equal the lists above; `handling.kind` enum equals `list(HANDLING_KINDS)`; `category` enum equals `list(CATEGORIES)`.
  - `test_failure_mode_has_no_enum`: `"enum" not in` the `failure_mode` property, and its description names `failure-modes.json`.
  - `test_malformed_documents_fail`: an unknown status, a stray key on a finding, a remediation item without `expected_signal`, a handling item without `source`, and a missing `coverage` each return errors.
  - `test_example_shows_every_required_part`: `contract_version == "1.0.0"`; statuses include `covered`, `partial` and `gap`; every `partial` or `gap` finding has a remediation item with `expected_signal.kind` and `description`; exactly one finding is `proposed` and it carries `proposed_reason`; one handling item is `source: llm`, its finding is `confidence: low` and its id is in some assumption's `finding_ids`; `coverage.excluded.package == 4`.
  - `test_example_citations_resolve_in_the_fixture`: every `file:line` in handling, conventions and `where` (when `new_file` is false) names an existing line of `build_fixture(tmp)`.
  - `test_no_layer1_schema_refers_to_this_one`: no schema in `DEPENDENCY_SCHEMAS` or `PROFILE_SCHEMAS` contains `resilience.schema.json`.
  - In `tests/discover_origins.py` add `ANALYSIS_SCHEMAS = ("resilience",)` and `ANALYSIS_SKILLS = ("resilience",)` with a comment that layer 3 judges, so the layer-1 vocabulary bans do not apply; in `test_real_contract_dirs_match_the_origin_lists` add `ANALYSIS_SCHEMAS` to the listed set and assert it is disjoint from the other two.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_contract.py tests/test_discover_origins.py`. Expected: FAIL (schema and example missing).
- [ ] **Step 3: Write** the schema, the example and the fixture module. Descriptions state: a `null`-free rule that `gap` means nothing was found, not that nothing exists; `not_assessable` is never a gap; `proposed` findings are never counted as gaps; `expected_signal` is target state checkable in a test environment.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): resilience contract and worked example (#50)`.

### Task 5: worklist script (correlation, requirements, coverage)

**Files:**
- Create: `discover/scripts/resiliencelib/evidence.py`, `discover/scripts/resilience_evidence.py`
- Test: `tests/test_resilience_evidence.py`

**Interfaces:**
- Consumes: Task 1 loader; `depscanlib.source.SOURCE_LANGUAGES`, `OTHER_LANGUAGES`; `resilience_fixtures` (Task 4).
- Produces:
  - `class EvidenceError(ValueError)`
  - `SWEEP_FILES_PER_DEPENDENCY = 20`, `SWEEP_FILES_TOTAL = 200`
  - `call_site_files(dependency: dict, health: list[dict]) -> list[str]`: sorted unique files from the dependency's `evidence[]`, `details.used_by[].evidence[]`, each non-null `resilience` fact's `evidence[]`, and the `evidence[]` and `expectation.evidence[]` of every health condition whose `subject_id` is the dependency.
  - `build_worklist(synthesis: dict, scan: dict, modes: list[dict], exposure: dict | None = None) -> dict` returning `{"target", "ref", "scan_root", "inputs", "coverage", "sweep_limits": {"per_dependency", "total"}, "items": [...], "uncorrelated": {"alarm_defs": [...], "health_checks": [...]}}`. `inputs` and `coverage` are the exact contract objects (with `coverage.sweep.swept == []`). Each item: `{"id", "dependency_id", "dependency_name", "category", "failure_mode", "requirement": {"source", "baseline", "conditions": [{"anchor_id", "kind", "subject_id"}]}, "sites": [str], "languages": {"scanned": [str], "skipped": [str]}, "unscanned_language": bool, "scanned": [{"key", "kind", "file", "line"}], "floor_evidence": bool, "needs_sweep": bool, "journeys": [str]}`.
  - Rules: items exist for dependencies in a `discovered` category with `lifecycle == "run"` and an applicable mode (Task 1); correlation is decision B2; `unscanned_language` is true iff at least one site suffix is in `OTHER_LANGUAGES` and none is in `SOURCE_LANGUAGES`; `floor_evidence` is true iff a correlated record's kind is in the mode's `floor_kinds`; `needs_sweep` is `not floor_evidence`; `requirement.source` is `condition` iff a health condition with `subject_id == dependency_id` has a kind in the mode's `condition_kinds`; `journeys` is decision B9 and is `[]` without `exposure`.
  - CLI: `resilience_evidence.py SYNTHESIS.json DEPSCAN.json [--exposure FILE] [--indent N]`, JSON on stdout, exit 0; exit 2 with `{"error": ...}` on stderr.

- [ ] **Step 1: Write failing tests** (fixture repo, `build_scan`, `fixtures.synthesis(root)`).
  - `test_one_item_per_dependency_and_applicable_mode`: item ids equal the eight non-proposed ids in Task 4's table.
  - `test_packages_and_build_dependencies_are_counted_not_listed`: `coverage["excluded"] == {"package": 4, "build": 0, "not_applicable": 0}`; adding a `build` service and a platform `runtime-version` entry gives `build == 1`, `not_applicable == 1`, and no item for either.
  - `test_same_file_first_party_records_correlate`: `service:postgres-primary/high_latency` has a `timeout` record at `internal/db/pool.go:44` and `floor_evidence` true.
  - `test_only_first_party_records_correlate`: with the dependency's only site rewritten to `tests/db_test.go` (holding `slog.Error(`), `scanned == []` and `floor_evidence` is false.
  - `test_alarm_correlates_by_name`: the `PostgresDown` and `postgres_connections` records are in the `unavailable` item's `scanned`; an alarm named `QueueDepth` is in `uncorrelated["alarm_defs"]`.
  - `test_compose_health_check_correlates_by_block`: the record at `docker-compose.yml:19` is in the service's `unavailable` item (evidence line 12 is inside the block) and lifts only that mode's floor.
  - `test_health_check_alone_lifts_only_unavailable`: with `with_compose_only_service`, the `service:redis-cache/unavailable` item has `floor_evidence` true from the one `health_check` record, and its `error_response`, `high_latency` and `low_throughput` items have `floor_evidence` false and `needs_sweep` true.
  - `test_requirement_source`: service `high_latency` is `condition` with a `bound` and an `upstream_health` condition; network `unreachable` is `condition` (`presence`); network `high_latency` is `baseline`; `requirement["baseline"] == "a bounded wait"`.
  - `test_rust_only_dependency_is_unscanned`: with `with_rust_only_service`, every `service:legacy-queue` item has `unscanned_language` true and `languages["skipped"] == ["rust"]`.
  - `test_mixed_language_dependency_is_not_unscanned`: adding `internal/db/pool.go:41` to that service's evidence makes it false.
  - `test_config_only_sites_are_not_unscanned`: `network:postgres-5432` (site `docker-compose.yml`) is false.
  - `test_coverage_block`: `coverage["skipped"]` equals the scan's `coverage.skipped`; `alarm_formats` equals the scan's; `categories` has `discovered` with the provenance confidence for present categories and `{"status": "not-run", "confidence": None}` for the absent three; a `failed` category yields no items and `status: "failed"`.
  - `test_journeys_only_with_exposure`: without `exposure`, every `journeys == []`; with a copy whose `bound` condition has `required_for: ["component:api", "journey:checkout"]`, all four service items carry `["journey:checkout"]`.
  - `test_output_is_deterministic`: two runs dump to identical JSON.
  - CLI class: `test_stale_index_exits_2` (a scan without `alarm_defs`: the error contains `predates` and `depscan.py`); `test_target_mismatch_exits_2`; `test_ref_mismatch_exits_2`; `test_exposure_for_another_target_exits_2`; `test_unreadable_input_exits_2`; `test_cli_emits_the_worklist`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_evidence.py`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement.** Slug with `depgraphlib.ids.slug` (`postgres_connections` and `PostgresDown` both contain `postgres`; `postgres:5432` slugs to `postgres-5432`, which neither contains). The CLI follows `discover/scripts/health.py` (`JsonErrorParser`, `--indent`, `sort_keys=True`).
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): resilience worklist with deterministic evidence correlation (#50)`.

### Task 6: validator (status floor and citation resolution)

**Files:**
- Create: `discover/scripts/resiliencelib/check.py`, `discover/scripts/resilience_check.py`
- Modify (only if a rule rejects it): `discover/references/contracts/examples/resilience.example.json`
- Test: `tests/test_resilience_check.py`

**Interfaces:**
- Consumes: `build_worklist` (Task 5); `validate.validate` and `validate.CONTRACTS`; `repowalk.is_unsafe_link`.
- Produces: `resolve_citation(scan_root: Path, citation: str) -> str | None` (an error text, or `None` when `path:line` names an existing line); `check_contract(contract: dict, worklist: dict, scan: dict, scan_root: Path, modes: list[dict]) -> list[str]`, each error `"<finding id or $>: <rule>: <detail>"`; CLI `resilience_check.py RESILIENCE.json SYNTHESIS.json DEPSCAN.json [--exposure FILE]`: exit 0 valid, 1 with one error per line on stdout, 2 for unreadable input, a failed worklist build, or a `scan_root` that no longer exists (message says to re-run `depscan.py --write`).
- Rules (rule name is the error's middle field):
  - `schema`: the document validates against `resilience.schema.json`.
  - `completeness`: the non-proposed finding ids equal the worklist item ids exactly (missing, extra and duplicate ids each named); `dependency_name`, `category`, `requirement.source` and `requirement.conditions` equal the item's.
  - `proposed`: a proposed finding's mode is not in the table, its `dependency_id` is a worklist dependency, and it has `proposed_reason`; a non-proposed finding's mode is in the table.
  - `covered-needs-evidence`: `covered` has at least one handling item.
  - `partial-needs-evidence`: `partial` has at least one handling item; `gap` and `not_assessable` have none.
  - `gap-with-scanned-evidence`: `gap` is invalid when the item's `floor_evidence` is true.
  - `not-assessable`: when the item's `unscanned_language` is true and `handling` is empty the status must be `not_assessable`; `not_assessable` is invalid in every other case.
  - `remediation`: at least one item iff status is `partial` or `gap`.
  - `citation`: every handling `evidence`, convention `evidence` and `where` resolves (decision B8); a path that is absolute, contains `..`, or is an unsafe link is rejected without being opened.
  - `scan-source`: a handling item with `source: scan` matches a record at that `file:line` in the scan key that `SCAN_KINDS` maps its `kind` to.
  - `llm-source`: a finding with any `source: llm` handling item has `confidence: low` and its id in some assumption's `finding_ids`.
  - `journeys`: equal to the item's `journeys`.
  - `coverage`: `inputs`, and `coverage` apart from `sweep.swept`, equal the worklist's; every dependency with a `needs_sweep` item appears once in `sweep.swept`; each entry has at most 20 files, each passing the same path checks as a citation (relative, no `..`, not an unsafe link, existing under `scan_root`); the total is at most 200.

- [ ] **Step 1: Write failing tests.** A helper builds the fixture, scan, worklist and `fixtures.contract(root)`, and each test mutates one thing.
  - `test_the_worked_example_passes`: `check_contract(...) == []`.
  - One test per rule above asserting that errors are returned and every one of them carries that rule name: `test_missing_finding`, `test_extra_finding_for_a_package`, `test_duplicate_finding`, `test_requirement_source_must_match`, `test_proposed_mode_in_the_vocabulary`, `test_unknown_mode_not_marked_proposed`, `test_covered_without_evidence`, `test_partial_without_evidence`, `test_gap_with_handling`, `test_gap_when_scanned_evidence_exists` (set `service:postgres-primary/high_latency` to `gap` with a remediation item), `test_rust_only_dependency_must_be_not_assessable` (`with_rust_only_service`, findings written as `gap`), `test_not_assessable_in_a_scanned_language`, `test_not_assessable_not_forced_when_the_sweep_found_evidence` (rust-only service with an `llm` handling item, status `partial`: no `not-assessable` error), `test_gap_without_remediation`, `test_covered_with_remediation`, `test_llm_handling_needs_low_confidence_and_an_assumption`, `test_scan_source_must_match_a_scan_record` (the `pool.go:50` item relabeled `scan`), `test_journeys_must_match`, `test_coverage_must_match_the_scan`, `test_sweep_limits` (21 files for one dependency; a `needs_sweep` dependency missing from `swept`).
  - `test_citations`: subtests for a missing file, line 0, a line past the end, `/etc/passwd:1`, `../x.go:1`, `nolineno.go`, a symlink pointing outside the repo, a convention citation past the end, a `where` with `new_file: false` on a missing path, and a `where` with `new_file: true` on an existing path; each gives a `citation` error naming the citation. `test_sweep_files_are_path_checked`: `../x.go` and `/etc/passwd` in `sweep.swept[].files` each give a `coverage` error.
  - `test_proposed_gap_is_valid_without_a_floor`.
  - `test_doubtful_correlated_record_has_a_valid_form` (decision B0): `service:postgres-primary/low_throughput` written as `partial`, citing the `scan` record at `pool.go:47` with a `description`, `confidence: low`, an assumption naming the finding id, and one remediation item, returns no errors.
  - CLI class: `test_valid_exits_0`, `test_invalid_exits_1_with_one_error_per_line`, `test_schema_error_exits_1`, `test_missing_scan_root_exits_2`, `test_unreadable_contract_exits_2`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_check.py`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement.** Line counts come from `repowalk.read_text`; nothing read is printed. Run `schema` first and return early on its errors so later rules never index a malformed document.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): resilience validator with status floor and citation checks (#50)`.

### Task 7: shared page shell in `reportlib`

**Files:**
- Create: `discover/scripts/reportlib/html.py`, `discover/scripts/reportlib/page.py`
- Modify: `discover/scripts/reportlib/render.py` (`:24-112`, `:634-667`), `discover/scripts/reportlib/inputs.py:38`
- Test: `tests/test_reportlib_page.py`

**Interfaces:**
- Produces: `reportlib.html`: `e(value: object) -> str`, `label(key: str) -> str`, `plain(value: object, limit: int = 170) -> str`, `value(value: object) -> str`, `details(summary: str, body: str, identifier: str | None = None) -> str`, `MISSING` (the bodies of today's `_e`, `_label`, `_plain`, `_value`, `_details`, `_MISSING`). `reportlib.page.render_page(*, title: str, eyebrow: str, intro: list[str], sections: list[tuple[str, str, str]], footer: str, style: str = STYLE, script: str = SCRIPT) -> str`, where a section is `(key, heading, body_html)` and the CSP hashes are computed from the `style` and `script` actually passed. `reportlib.inputs.read_artifact(path: Path, media_type: str) -> Artifact` (public name for `_read_artifact`; the private name stays as an alias).
- `render.py` imports the helpers under their old private names and `render_report` calls `render_page`. `profile_report.py` and every existing test are unchanged.

- [ ] **Step 1: Write the pinning test first, against the current code.** `test_profile_report_bytes_are_unchanged`: build the example bundle as `tests/test_profile_html_report.py:80-87` does, and assert `hashlib.sha256(render_report(bundle).encode()).hexdigest()` equals a literal. Run it once with a placeholder, copy the digest from the failure into the literal, and run again. Expected: PASS before any refactor.
- [ ] **Step 2: Write failing tests:** `test_render_page_shell` (doctype, one `<title>`, a `<section id="k">` and a nav link per section, `<main id="main">`); `test_csp_hashes_follow_the_style_passed` (passing `style=STYLE + ".x{}"` changes the `style-src` hash and the page carries that style); `test_title_and_intro_are_escaped`; `test_helpers_are_public` (`e("<")`, `details("s", "b", "i")`).
- [ ] **Step 3: Run** `uv run pytest -q tests/test_reportlib_page.py`. Expected: the Step 2 tests FAIL, the pin PASSES.
- [ ] **Step 4: Refactor.** Move the helper bodies and the shell; change no markup.
- [ ] **Step 5: Run** the done gate. Expected: all pass, including the pin and every `tests/test_profile_html_*.py` test, unchanged.
- [ ] **Step 6: Commit** `refactor(discover): extract reportlib page shell and HTML helpers (#50)`.

### Task 8: HTML report renderer

**Files:**
- Create: `discover/scripts/resiliencelib/render.py`, `discover/scripts/resilience_report.py`
- Test: `tests/test_resilience_report.py`

**Interfaces:**
- Consumes: `reportlib.html`, `reportlib.page.render_page`, `reportlib.assets.STYLE`, `reportlib.inputs.read_artifact`, `Artifact`, `ReportInputError` (Task 7); `profile_report.write_report` (imported, not copied); `load_modes`; `validate.validate`.
- Produces: `render_resilience(artifact: Artifact, modes: list[dict], title: str | None = None) -> str`; CLI `resilience_report.py RESILIENCE.json [--out FILE.html] [--title TEXT] [--open]`, default output `resilience.html` beside the input, same destination rules, messages and exit codes as `profile_report.py:52-91`; exit 2 when the input fails the `resilience` schema.
- Sections, in order: `summary` (count per status over non-proposed findings, the excluded counts, and a banner), `dependencies` (one block per dependency, each finding a row with status, requirement, and expandable `file:line` evidence tagged `scan` or `llm`), `remediation` (items grouped by `where.path`, each with action and expected signal, for hand-off), `proposed` (proposed modes with their reasons, labeled as not counted), `vocabulary` (the `failure-modes.json` table), `assumptions`, `coverage`, `contract` (exact input text and SHA-256).
- The banner lists, when true: scan confidence not `high` with the skipped languages; each category whose status is `failed` or `not-run`; the alarm formats scanned, with "an alarm in any other format was not seen"; the count of `not_assessable` findings; the count of findings with `confidence: low`; every `truncated` sweep entry.

- [ ] **Step 1: Write failing tests** (parse with the `Document` helper pattern of `tests/test_profile_html_report.py:18-64`; input is `fixtures.contract(root)`).
  - `test_summary_counts_exclude_proposed`: the summary shows covered 2, partial 3, gap 3, not assessable 0; the proposed `replica_lag` finding appears only in `proposed`.
  - `test_package_exclusion_is_stated`: the summary contains "4 packages excluded".
  - `test_banner_states_coverage_limits`: contains `rust`, `not-run`, the three alarm formats, and the low-confidence count 1.
  - `test_failed_category_is_in_the_banner`.
  - `test_evidence_is_expandable_and_tagged`: each handling item is inside a `<details>` and shows its `file:line` and source.
  - `test_remediation_is_grouped_by_path`: one group heading per distinct `where.path`; the `new_file` item is labeled as a new file; each item shows `expected_signal.kind` and its cited conventions.
  - `test_vocabulary_table_comes_from_the_table_file`: eleven rows.
  - `test_hostile_strings_are_inert`: `<script>alert(1)</script>` and `</pre><img src=x>` in an action, a description, a dependency name and a citation produce no `script` or `img` element beyond the shell's own.
  - `test_render_is_deterministic`.
  - `test_raw_contract_and_hash_are_embedded`.
  - CLI: `test_default_and_explicit_output`, `test_schema_invalid_input_exits_2_and_preserves_output`, `test_non_html_suffix_exits_2`, `test_open_is_only_requested_after_a_successful_write`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_report.py`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement.** Status badge styles go in a `RESILIENCE_STYLE` constant passed as `style=STYLE + RESILIENCE_STYLE`; `reportlib/assets.py` is not edited (Task 7's pin depends on it).
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): resilience HTML report (#50)`.

### Task 9: the `resilience` skill and the end-to-end check

**Files:**
- Create: `discover/skills/resilience/SKILL.md`
- Modify: `tests/test_discover_origins.py:63-67` (add `ANALYSIS_SKILLS` to `lists`), `scripts/verify-marketplace.sh` (`PLUGINS` `:48`, `SCRIPTS` `:115-123`), `tests/test_dependency_model_coupling.py:311-316`, `README.md` (`### discover`)
- Generated: whatever `uv run scripts/gen_codex_manifests.py` writes
- Test: `tests/test_resilience_skill.py`, `tests/test_dependency_model_coupling.py`

CLAUDE.md requires a new skill's `PLUGINS` entry, Codex manifests and README section in the same commit as the skill, so they are part of this task.

**Interfaces:**
- Consumes: everything above, by `${CLAUDE_PLUGIN_ROOT}` path; `discover:synthesize` by name.
- Produces: frontmatter `name: resilience`; `description:` "Assess what a system does and what an operator would see when each run-time dependency degrades or fails: per dependency and failure mode, the handling found (cited), what is required, a status, and a remediation item with an expected signal. Read-only. Use when a dependency model needs a monitoring and resilience gap analysis, or before planning failure testing. Emits the discover:resilience contract and an HTML report." No `disable-model-invocation`.
- Usage line: `/discover:resilience [path] [--ref <branch>] [--synthesis <file.json>] [--exposure <synthesis.exposure.json>] [--out <file.html>]`.
- Procedure the SKILL.md states, in this order:
  1. Obtain the `synthesis` contract: the `--synthesis` file, the one handed over, or invoke `synthesize` by name with the same `--ref`; validate it with `validate.py synthesis`.
  2. Scripted scan: `depscan.py <path> [--ref] --write`; it prints the run dir. A saved index without `findings.alarm_defs` predates this skill: run the scan again, never read the gap as "none".
  3. `resilience_evidence.py <synthesis> <run_dir>/depscan.json [--exposure ...]`, saved to `<run_dir>/work/resilience/worklist.json`.
  4. Judgment, one finding per worklist item: read `failure-modes.json`; the applying conditions define the requirement, else the baseline; cite `scanned` records as `source: scan`; a scan record in another file may be cited when an import or wrapper links it, with an assumption saying so; assign `covered`, `partial` or `gap`. A compose health check alone is `partial`. When a correlated record plainly does not concern this dependency, the checker still rejects `gap`: use the form in decision B0.
  5. Bounded sweep for every item with `needs_sweep`: read only the item's `sites` and their direct callers, within `sweep_limits`; record the files read in `coverage.sweep.swept`; anything found is `source: llm`, makes the finding `confidence: low`, and gets an assumption naming the finding id. Nothing found: `not_assessable` when `unscanned_language`, else `gap`.
  6. Remediation for each `partial` and `gap`: where, action, expected signal (`metric`, `alarm`, `log` or `behavior`, checkable in a test environment), and `conventions[]` cited to `file:line`; follow the cited conventions for names and style.
  7. Proposed modes: optional, `proposed: true` with `proposed_reason`, never counted as a gap.
  8. Copy `inputs` and `coverage` from the worklist, write `<run_dir>/resilience.json`, run `resilience_check.py`, and fix the document until it exits 0. Never change a status only to satisfy the checker without re-reading the evidence.
  9. `resilience_report.py` with the output path of decision B6; then emit the contract and a short summary (counts by status, excluded counts, coverage limits, both paths).
- Rules section: read-only; records names and locations, never a secret value; `not_assessable` is never a gap; a `failed` or absent category is stated, never read as nothing to fix; consumes other skills' output by contract or by name.

- [ ] **Step 1: Write failing tests** in `tests/test_resilience_skill.py`.
  - `TestSkillProse` (lowercased, whitespace-collapsed): the body contains "read-only", "`synthesize`" and "by name", "`needs_sweep`", "`sweep_limits`", "`source: llm`", "`confidence: low`", "never counted as a gap", "`not_assessable`", "predates", "does not concern this dependency", "never a secret value", "expected signal", and each of `scripts/depscan.py`, `scripts/resilience_evidence.py`, `scripts/resilience_check.py`, `scripts/resilience_report.py`, `scripts/validate.py`, `references/failure-modes.json`, `references/handling-signatures.md`, `references/contracts/resilience.schema.json`, `references/contracts/examples/resilience.example.json` as a `${CLAUDE_PLUGIN_ROOT}/` path.
  - `test_frontmatter`: `name: resilience`, a description containing "read-only" and "discover:resilience contract", no `version:` and no `disable-model-invocation:`.
  - `test_skill_never_runs_another_plugins_script_by_path`: every `${CLAUDE_PLUGIN_ROOT}` reference resolves inside `discover/`.
  - `TestPipeline.test_scan_worklist_check_report_on_the_fixture`: `build_fixture` → `build_scan` → `build_worklist` → `check_contract(fixtures.contract(root), ...) == []` → `render_resilience` output contains every finding id. This is the harness self-test for the whole chain.
  - `test_real_skill_dir_matches_the_origin_lists` now includes `ANALYSIS_SKILLS`.
  - `TestRegistration`: the README has a line starting `- **resilience**` containing "expected signal" and still says "Ten plugins".
  - In `tests/test_dependency_model_coupling.py`, update the pinned string in `test_verify_script_declares_the_plugin_with_its_full_skill_list` to `"discover:development:config,dependency-model,dependency-report,docs,journeys,network,package,platform,project-profile,project-report,resilience,security,service,stack,synthesize,topology"` and assert the three `discover/scripts/resilience_*.py` paths are in the script.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_skill.py tests/test_discover_origins.py tests/test_plugin_structure.py tests/test_dependency_model_coupling.py`. Expected: FAIL (SKILL.md missing, pinned string mismatch).
- [ ] **Step 3: Write** `SKILL.md` in the shape of `discover/skills/dependency-report/SKILL.md` (header block of contract, example and script paths; Usage; Procedure; Rules), with the `uv run --script` commands and the `python3` fallback sentence.
- [ ] **Step 3a: Register.**
  - `scripts/verify-marketplace.sh`: the `PLUGINS` entry above (directory-listing order) and the three script paths in `SCRIPTS`. Run `shellcheck scripts/verify-marketplace.sh`; the finding count must still be 13.
  - `uv run scripts/gen_codex_manifests.py`, then `git status --short`. The Codex manifest points at `./skills/`, so an empty diff is expected; stage anything it does write.
  - README: a `- **resilience** — ...` bullet after `dependency-report`, and one sentence after the dependency-skills paragraph saying `resilience` is the judging layer (layer 3) built on `synthesize`, read-only, with statuses `covered`, `partial`, `gap`, `not_assessable`. Do not add it to the list of eight "dependency skills".
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): resilience skill, registered and documented in the README (#50)`.

### Task 10: architecture document and requirements declaration

**Files:**
- Modify: `docs/ARCHITECTURE.md` (graph `:36-50,:130`, catalog after `:192`, prose `:196-209`, entry points `:255-263`), `discover/requirements.json` (the `uv` entry's `why`)
- Test: `tests/test_resilience_skill.py`

- [ ] **Step 1: Write failing tests** in a new class `TestArchitectureAndRequirements`: `docs/ARCHITECTURE.md` contains the node `x_res["resilience"]`, the edge `x_synth -- "synthesis" --> x_res`, a catalog row starting ``| `resilience` |`` that names the `resilience` contract, `synthesis`, the `depscan.py` index and `synthesis.exposure.json`, and an entry-point row containing `/discover:resilience`; `discover/requirements.json`'s `uv` `why` names `resilience`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_resilience_skill.py`. Expected: the new assertions FAIL.
- [ ] **Step 3: Edit**, following the document's own "Keeping this current" list (`:265-275`).
  - Graph: the node inside the `discover` subgraph and the solid `synthesis` edge. Extract the Mermaid fence to a scratch `.mmd` file and re-render it: `export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"; npx -y -p @mermaid-js/mermaid-cli mmdc -i <extracted.mmd> -o /tmp/out.svg` must exit 0.
  - Catalog row: value produced; outputs (the `resilience` contract at `<run_dir>/resilience.json` and the HTML report); consumes (`synthesis`, the `depscan.py` index, optional `synthesis.exposure.json`).
  - Prose: two sentences on the worklist, the status floor and the one-table vocabulary.
  - Entry points: a row "Find monitoring and resilience gaps" starting at `/discover:resilience`, noting it runs `/discover:synthesize` when handed no contract.
  - `requirements.json`: extend the `uv` `why` to say the `resilience` scripts run the same way with the same `python3` fallback. No new tool, config file or auth session is needed; `requirements_version` stays `1.0.0`.
  - Check every sentence added here and in the README against the code, and that none names a private host, path or account.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `docs(discover): resilience in the architecture document and requirements (#50)`.

### Task 11: final verification

- [ ] **Step 1:** Confirm no version moved: `git diff main --stat -- '*/plugin.json' discover/scripts/depscanlib/__init__.py discover/scripts/depgraphlib/__init__.py` prints nothing, and `rg -n '"contract_version"' discover/references/contracts/examples` shows only `1.0.0` values.
- [ ] **Step 2:** Run the five CI checks, each to completion, and record each result:
  ```bash
  uv run ruff check .
  uv run ruff format --check .
  uv run pytest -q
  uv run scripts/gen_codex_manifests.py --check
  bash scripts/verify-marketplace.sh
  ```
  Expected: ruff "All checks passed!", format reports nothing to change, pytest 0 failed, the manifest check exits 0, and the marketplace script ends "All structural checks passed."
- [ ] **Step 3:** `git status --short` is clean and `git log --oneline main..HEAD` shows the ten task commits. Report completion with the five results; do not merge, push, bump a version or open a pull request.
