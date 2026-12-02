# discover — dependency monitoring and resilience gap analysis and plan

Design spec for [#50](https://github.com/ericfitz/skills/issues/50), layer 3 of
[#46](https://github.com/ericfitz/skills/issues/46).

Date: 2026-11-30

Decisions labeled **(Eric)** were made by the user in the brainstorm. Everything else
is the author's call and is open to correction.

## Problem

Layer 1 discovers a system's dependencies and layer 2 (`discover:synthesize`) says
which of them carry a failure-relevant health condition. Nothing yet answers: when this
dependency degrades or fails, what does the code do about it, what would an operator
see, and what is missing? The synthesis contract deliberately leaves that judgment to
this layer ("whether an unbounded request-path dependency is a real gap is a judgment
for a later layer").

## Consumers

- **An agent that improves the project's instrumentation (primary) (Eric).** Each
  finding must be actionable without asking anyone: where to change, what to add, and
  what signal should result.
- **The chaos test plan (#51).** An agent in a test environment, directed by the
  project's dev owner, breaks a dependency and checks that the system behaved as this
  analysis says it should **(Eric)**. So every remediation states an expected signal
  that can be checked.
- **Humans.** An HTML report built from the raw contract, to build confidence in the
  system **(Eric)**.

## Goals

- Per dependency and failure mode: what handling exists (cited), what the health
  condition requires, and whether there is a gap.
- Per gap: a concrete remediation item with the expected signal as target state.
- Evidence reproducible where possible; limits of coverage stated, never silent.

## Non-goals and anti-goals

- Executes nothing and modifies nothing (read-only, like every discovery skill).
- Does not generate fault-injection scenarios; that is #51.
- Does not need journey exposure (#54). If exposure output exists, findings carry the
  journey ids from `required_for[]`; if not, they do not.
- Anti-goal: reporting "no resilience" for a language or format the scan does not
  support. That is `not_assessable`, not a gap.
- Anti-goal: counting model-proposed failure modes as gaps.

## Inputs

| Input | Source | Used for |
|---|---|---|
| Inventory, graph, health conditions | `discover:synthesize` output | the dependencies, their categories, what each condition requires |
| Resilience, instrumentation, fallback and alarm evidence | bundled scan (below) | what handling exists |
| Journey ids (optional) | `required_for[]` from #54 | annotation and later prioritization |

## Approaches considered

**Evidence layer (Eric chose C, staged).** A: reuse only layer 1's `resilience_calls`
(timeouts, retries, breakers); cheap, but reports no instrumentation facts. B: add a
code-level scan for instrumentation and fallbacks; leaves alarms unseen. **C: B plus
alarm and dashboard definitions from config files, delivered in stages.** v1 covers
alarms in Terraform and Kubernetes (for example Prometheus rule resources) and
reads declared health checks from compose; other alarm formats come later through a
reserved extension point.

**Analysis method (Eric chose C).** A: scripted scan then LLM judgment. B: LLM reads
the code directly (not reproducible; cannot distinguish "no handling" from "did not
look"). **C: A, plus a bounded LLM sweep for dependencies with no scanned evidence,**
tagged `source: llm`, listed in `assumptions[]`, and the resulting findings marked
lower confidence.

**Failure modes (Eric chose C).** A: fixed vocabulary per category. B: LLM-defined per
dependency (varies between runs; some modes are not injectable). **C: fixed
vocabulary plus LLM-proposed extras** tagged `proposed: true` with reasoning, never
counted as gaps.

## Design

**Placement (author's call).** New skill `discover:resilience` in the `discover`
plugin, a contract `resilience.schema.json` with a worked example, extensions to
`depscan.py` (instrumentation, fallback and alarm pattern tables), a signatures
reference kept in step with those tables (like `resilience-signatures.md`), and a
report renderer reusing `reportlib`.

**Pipeline.** (1) Run the scan for instrumentation, fallbacks and alarms, correlating
each match to a dependency the way layer 1 does for resilience calls. (2) For each
dependency and applicable failure mode, the LLM compares scanned evidence to the
`health[]` conditions and assigns a status. (3) The bounded sweep covers dependencies
with no scanned evidence. (4) A script validates the output and the renderer builds the
report.

**Finding.** One per dependency and failure mode: dependency id, failure mode,
`proposed` flag, current handling (kind, `file:line`, `source: scan | llm`), the
health condition(s) that apply, and a status:

- `covered`: handling and signals meet what the condition requires.
- `partial`: some handling exists (for example a timeout but no alarm).
- `gap`: nothing found where the condition requires handling.
- `not_assessable`: the language or format is outside scan coverage and the sweep found
  nothing; never counted as a gap.

**Remediation item.** For each `partial` or `gap`: where to change (`file:line` or
config location), the action, and the **expected signal** as target state: kind
(`metric | alarm | log | behavior`), a description checkable in a test environment, and
`conventions[]`, the repo's existing metric names, alarm definitions and logging
library, cited to `file:line` (the stack hint **(Eric)**). Naming and style follow the
cited conventions when present.

**Failure-mode vocabulary (Eric approved).** A failure mode is what the dependent
component observes, never the cause. Causes (wrong credential, expired validity window,
dead service, blocked port, DNS failure) are ways to produce a symptom and belong to
#51's injection methods, not to findings.

| Category | Mode | Observation |
|---|---|---|
| service | `unavailable` | transport works (handshake completes, or the port refuses) but no reply comes, or the service explicitly says it cannot serve (503, gRPC `UNAVAILABLE`, `Retry-After`, a maintenance page) |
| service | `error_response` | any other error reply (500, 4xx, an error body); also an uninformative error where the client cannot tell it is an outage |
| service, network | `high_latency` | each reply takes longer than the dependent tolerates |
| service, network | `low_throughput` | replies arrive, but the volume that can move (bandwidth, rate, bulk transfer) is below what the dependent needs |
| network | `unreachable` | no response to packets at all (a DNS server that never answers is `unreachable` for that dependency) |
| network | `unresolvable` | a name lookup returns no address |
| security | `authentication_failed` | authentication did not succeed, for any reason |
| security | `authorization_denied` | authenticated but not permitted |
| platform | `insufficient_resource` | needed resource unavailable in sufficient amount (disk, memory, CPU, file handles) |
| config | `config_missing` | required setting absent |
| config | `config_invalid` | setting present but malformed or out of range |
| package | none in v1 | in-process libraries have no injectable failure; excluded |

Proposed extras (for example rate limiting, replica lag, TLS handshake failure) use
the same finding shape with `proposed: true`. Terms follow the Cristian failure
taxonomy (crash/omission, timing, response) and the SRE golden signals.

**Report.** HTML with a summary by status, a per-dependency view with expandable
`file:line` evidence, remediation items grouped for hand-off, and a banner for coverage
limits and sweep-sourced findings.

## Builder-check resolutions (author's calls)

- **What a finding requires.** Findings exist for every run-lifecycle, non-package
  dependency and each applicable failure mode, whether or not it has a `health[]`
  entry. When conditions exist they define the requirement (`bound` applies to
  `high_latency`; `presence` to `unresolvable`, `unreachable`, `config_missing` or
  `config_invalid`;
  `upstream_health` to the upstream's modes). Where no condition covers a mode, a fixed
  baseline applies: `high_latency` needs a bounded wait; `low_throughput` needs a
  detection signal for sustained low throughput, plus stall detection for streaming and
  bulk transfers; `error_response` needs the error handled and signaled; `unavailable`, `unreachable`, `unresolvable`,
  `authentication_failed`, `authorization_denied`, `config_missing` and
  `insufficient_resource` need a detection signal; `config_invalid` needs fail-fast
  validation and a signal. Each finding records `requirement.source: condition | baseline`. The
  baseline lives in one reference table, shown to Eric with the vocabulary.
- **Who sets status.** The LLM proposes status; the validator enforces a deterministic
  floor: `covered` needs at least one cited evidence item; `gap` is invalid when
  scanned evidence of the required kind exists; `not_assessable` is forced when the
  dependency's call sites are in a language the scan skipped and no evidence was found;
  every `file:line` citation must resolve.
- **Coverage.** Taken from the scan's per-language `coverage.skipped` counts (the scan
  already reports unscanned languages), not guessed from the stack contract.
- **Where the new scan output goes.** The new patterns extend depscan.py's intermediate
  `findings`, alongside `resilience_calls`, which is not a published contract schema.
  No layer-1 contract changes; the plan confirms this before building.
- **Invocation.** Same shape as `discover:dependency-report`: takes a saved synthesis
  JSON or runs `discover:synthesize` itself; a `--ref` run writes under the run
  directory; the optional exposure input is the path to `synthesis.exposure.json`.
- **Vocabulary freeze.** The mode enum and the baseline table each live in one place, so
  changes after Eric's review are one-table edits and planning can proceed on the draft.
- **Sweep boundary.** The sweep covers dependencies with no scanned evidence for a mode,
  including those in unsupported languages, and reads only the files holding that
  dependency's call sites plus their direct callers; the builder sets the numeric bound.
  If the sweep finds nothing: `not_assessable` for an unsupported language, `gap` for a
  supported one.
- **Conventions.** Found by the LLM; a script checks that every cited convention
  resolves to a real `file:line`.
- **Packages.** Excluded from findings; the report states how many were excluded.

## Constraints

- Read-only; factual claims carry `file:line`; unconfirmed inference goes in
  `assumptions[]`.
- Skills record no secret values.
- Consumes other plugins' output through the published contracts or by invoking the
  producing skill, never by reaching into another plugin's directory.
- Derived artifacts follow CLAUDE.md: `requirements.json`, the skills list in
  `verify-marketplace.sh`, Codex manifests, README section, and the
  `docs/ARCHITECTURE.md` node and catalog row.
- No version bumps without the user declaring the feature productionized.

## Left to the builder

Pattern tables per language and per alarm format; how matches correlate to
dependencies; the exact schema; report layout; the bound for the sweep; how a
condition maps to "requires" for each status; fixture repositories.

## Downstream

#51 turns findings into scenarios: one per dependency and failure mode, ordered by
status and (when available) journey criticality, with the expected signal as the pass
criterion. It must not generate scenarios from `proposed` modes unless the dev owner
accepts them.

## Amendments (Eric's ruling 8 of 2026-12-01)

This is a decision by Eric (2026-12-01), not a controller call. It adds an option the
text above does not describe.

- **`resilience_report.py` can state that the contract was checked.** It accepts optional
  `--synthesis` and `--depscan`, which must be given together (one without the other is an
  argument error), and an optional `--exposure`, which needs both. With the pair, the
  contract is run through the `resilience_check.py` rules (`check_documents`, with the
  exposure document when given) before the page is rendered, and the page says the check
  passed. Without them the page says the contract was validated against the schema only.
  A failed check, an unreadable document, or a scan root that no longer exists exits 2 with
  one `{"error": ...}` JSON object on stderr, and an existing output file is left untouched.
