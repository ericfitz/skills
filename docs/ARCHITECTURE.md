# Marketplace architecture

How the `estack` plugins compose. The [README](../README.md) says what each
skill does; this document says what each skill *hands to* another, and in what form.

Read this before adding a plugin that builds on an existing one, and update it as
part of that plugin's definition of done — see [Keeping this current](#keeping-this-current).

## How plugins compose

Three kinds of coupling, listed from most stable to least. The kind matters: it
determines whether you can build on the edge and expect it to keep working.

| Coupling | Mechanism | Stability |
|---|---|---|
| **Contract** | A versioned JSON schema under `<plugin>/references/contracts/`. The producing skill emits exactly one conforming JSON object. Every producer works in a run: handed `--run <id>` it calls `runfiles.py join`, otherwise `runfiles.py open`. It saves the object in the run (stored in the run's [database](../discover/references/contracts/run-database.md), with a read-only copy in the run directory) and replies with the run id, the copy's path and a summary (`stack` and `topology` also return the contract in the reply). A skill that invokes another hands it `--run <id>` and the target, never a directory. The consumer is handed `--run <id>` (or the contract), or invokes the producer itself when running standalone. | **Supported interface.** Build on these. |
| **Artifact** | A file on disk that one skill writes and another reads from a well-known path — `docs/journeys.md`, `.local/cats/results/latest.db`, `.local/runs/run.<run_id>.db`. | Stable path, but the format is owned by the writer. |
| **Local config** | `.local/<plugin>/config.yaml` and the shared `.local/repos.json` / `.local/issue-tracker.json`. Provisioned out of band or by an `init` skill; consumer skills read, never write. | Per-repo and machine-local; never committed except where noted. |

Two conventions hold across every composed skill:

- **A skill invoked standalone bootstraps its own inputs.** `test-integration:critique` handed
  no `stack` contract invokes `discover:stack` itself. Contracts are an optimization
  against re-discovery, not a hard prerequisite.
- **Skills call each other by name, never by path.** No skill reaches into another
  plugin's `scripts/` directory. Crossing a plugin boundary means invoking a skill or
  reading a documented artifact.

## Dependency graph

Solid edges carry a contract. Dashed edges are artifacts, config, or optional
invocations. Edge labels name what actually crosses the boundary.

```mermaid
flowchart LR
  subgraph discover["discover — project and dependency discovery"]
    p_stack["stack"]
    p_docs["docs"]
    p_topo["topology"]
    p_personas["personas"]
    p_journeys["journeys"]
    p_matrix["access-matrix"]
    x_pkg["package"]
    x_svc["service"]
    x_cfg["config"]
    x_sec["security"]
    x_plat["platform"]
    x_net["network"]
    x_synth["synthesize"]
    x_report["dependency-report"]
    x_res["resilience"]
    x_calls["call-graph"]
  end

  subgraph itest["test-integration — integration test design"]
    i_design["integration-test-plan"]
    i_conv["conventions"]
    i_crit["critique"]
    i_state["state"]
    i_chaos["chaos-plan"]
  end

  subgraph openapi["test-api-workflows"]
    o_init["init"]
    o_arazzo["arazzo"]
  end

  subgraph cats["test-api-fuzzing — API fuzzing"]
    c_init["init"]
    c_run["run"]
    c_report["report"]
    c_analyze["analyze"]
    c_fp["fp"]
  end

  d_chaos[(".local/chaos/")]

  gh["issues:create-issue"]
  ghb["issues:backlog"]
  sess["session:go"]
  envchk["environment:check"]
  envinit["environment:init"]

  p_stack -- "stack" --> p_docs
  p_stack -- "stack" --> p_topo
  p_stack -- "stack" --> p_journeys
  p_docs  -- "docs" --> p_journeys
  p_stack -- "stack" --> p_personas
  p_docs -- "docs" --> p_personas
  p_personas -- "personas" --> p_journeys
  p_stack -- "stack" --> p_matrix
  p_docs -- "docs" --> p_matrix
  p_personas -- "personas" --> p_matrix
  p_journeys -- "journeys" --> p_matrix

  p_stack -- "stack" --> i_conv
  p_stack -- "stack" --> i_crit
  p_stack -- "stack" --> i_state
  p_docs  -. "docs, optional" .-> i_conv
  p_docs  -. "docs, optional" .-> i_crit
  p_docs  -. "docs, optional" .-> i_state

  i_design -- "orchestrates" --> p_stack
  i_design -- "orchestrates" --> p_docs
  i_design -- "orchestrates" --> p_topo
  i_design -- "orchestrates" --> p_personas
  i_design -- "orchestrates" --> p_journeys
  i_design -- "orchestrates" --> i_conv
  i_design -- "orchestrates" --> i_crit
  i_design -- "orchestrates" --> i_state
  i_design -. "doc/code conflicts, offered" .-> gh
  i_design -. "run-end report, optional" .-> r_project
  i_chaos -. "run-end report, optional" .-> r_project
  o_arazzo -. "run-end report, optional" .-> r_project
  x_res -- "resilience" --> i_chaos
  x_synth -- "synthesis" --> i_chaos
  i_chaos -. "chaos-plan.RUN_ID.json and .html" .-> d_chaos
  d_chaos -. "profiles/NAME.json" .-> i_chaos
  sess -. "no queued work, optional" .-> ghb
  envinit -. "issue-tracker.json" .-> gh
  envinit -. "issue-tracker.json" .-> ghb

  i_design -. "docs/journeys.md" .-> o_arazzo
  o_init -. ".local/openapi/config.yaml" .-> o_arazzo
  c_init -. "spec path hint" .-> o_init

  c_init -. ".local/cats/config.yaml" .-> c_run
  c_run  -. "latest.db" .-> c_report
  c_run  -. "latest.db" .-> c_analyze
  c_fp   -. "false-positive rules" .-> c_run


  p_topo -- "topology" --> x_pkg
  p_topo -- "topology" --> x_svc
  p_topo -- "topology" --> x_cfg
  p_topo -- "topology" --> x_sec
  p_topo -- "topology" --> x_plat
  p_topo -- "topology" --> x_net
  p_topo -- "topology (components)" --> x_synth

  x_svc -. "related_ids" .-> x_net
  x_cfg -. "related_ids" .-> x_svc

  x_pkg -- "discovery" --> x_synth
  x_svc -- "discovery" --> x_synth
  x_cfg -- "discovery" --> x_synth
  x_sec -- "discovery" --> x_synth
  x_plat -- "discovery" --> x_synth
  x_net -- "discovery" --> x_synth
  x_synth -- "synthesis" --> x_report
  x_synth -- "synthesis" --> x_res
  x_calls -. "call graph tables, for error paths" .-> x_res
  x_res -. "resilience, optional (--html)" .-> x_report

  subgraph report["report — unified run report"]
    r_project["project — one offline HTML run report"]
    r_profile["profile"]
  end
  r_profile -- "orchestrates" --> p_stack
  r_profile -- "orchestrates" --> p_docs
  r_profile -- "orchestrates" --> p_personas
  r_profile -- "orchestrates" --> p_journeys
  r_profile -- "orchestrates" --> p_matrix
  r_profile -- "orchestrates" --> p_topo
  r_profile -- "run id" --> r_project
  o_init -. ".local/openapi/config.yaml" .-> r_project

  envchk -. "requirements.json" .-> discover
  envchk -. "requirements.json" .-> itest
  envchk -. "requirements.json" .-> openapi
  envchk -. "requirements.json" .-> cats
```

`environment:check` is drawn against whole plugins because it reads every plugin's sidecar
`requirements.json` — including the plugins omitted above. It consumes no skill output
and produces none; it is a preflight, not a stage.

### Reading the core chain

`report:project` is handed a run id and finds its inputs itself: every sealed contract of the run, the chaos plan of that run in `.local/chaos/`, `docs/journeys.md`, and the `openapi_spec` and `arazzo_spec` files that `.local/openapi/config.yaml` names (the dashed edge from `init`; absent, the report renders without the API views). Each contract's schema comes from the contracts directory its plugin's record in the run names; a contract whose plugin left no record is rendered "not validated". It writes one portable offline HTML run report as the run's `run-report.html` without invoking discovery; it reads nothing of the target but `docs/journeys.md`, `.local/openapi/config.yaml` and the files it names, and the chaos plan in `.local/chaos/`; an output that is not there renders as "not run".

`discover:stack` is the gate. Its contract carries the repo inventory produced by
`profile_inventory.py`, so no downstream skill re-runs the census. `discover:docs` is the
second gate: `journeys` and the `test-integration` discovery skills read the documentary record
from its contract rather than re-reading the documents. `docs` deep-reads 150 documents by default (`--budget N`), fanning the reading out to subagent batch readers via `docs_fanout.py`; large contracts such as `docs` are handed over as files in the run rather than through the conversation, and the skill falls back to a 25-document inline read when it cannot dispatch subagents.

`discover:personas` proposes the kinds of users, human and automation, from `stack` and `docs`; `journeys` reads `personas`, references them from each journey, groups journeys into clusters, and marks near-duplicates `trimmed` instead of capping or dropping them. `discover:access-matrix` reads `personas` and `journeys` (with `stack` and `docs`) and emits one cell per persona and kept journey. Both are candidates for a human to confirm.

`test-integration:integration-test-plan` orchestrates skills in both `discover` and `test-integration`, where
`localization:backfill` and `discover:synthesize` each orchestrate only within their own plugin. It runs
the two gates in sequence, fans the remaining five phases out concurrently, holds a
human confirmation gate, and emits the `scenario` contract. It always saves the `scenario` contract as `scenarios.json` in its run; its durable side effects in the repository are the run database under `.local/runs/` and
`docs/journeys.md`, which it seals as `journeys.md` in its run (the run id in its header) and copies out with `runfiles.py publish` — the confirmed personas and clustered journeys, with the `discover:journeys` contract (and the confirmed `personas` contract under its `personas` key) in
a fenced JSON block at the end. Its confirmation gate confirms personas together with the journeys. That file is the handoff to `test-api-workflows:arazzo`, which is
why the arazzo skill can skip discovery entirely.

`test-integration:chaos-plan` also spans plugins, as a consumer rather than an orchestrator: it reads the `resilience` and `synthesis`
contracts from `discover` as saved files, and invokes `discover:synthesize` and `discover:resilience` by name when a contract is missing, handing each `--run <id>` and the target. The script reads each input by key from the run, so a file that carries another run's id is refused by its `run_id`; no path and no digest pass between the skills. The plan and its report are project data under `.local/chaos/` in the project root, because the executing agent edits the plan and refreshes the report after the run is gone. It executes nothing.

`discover:stack` and `discover:topology` take a path and `--run <id>`; they read the run's `scan_root` (the snapshot for a `--ref` run) and seal their contracts as `stack.json` and `topology.json` in the run (named `stack.<run_id>.json` and `topology.<run_id>.json` on disk; a skill that needs one takes its path from `runfiles.py path`), also returning them in the reply; in the target repo they are written only to the run database under `.local/runs/`. `idmap.py --run <id>` then reads the run's `topology.json` and writes its `ids.json`, the one list of component and service ids the six discovery skills use, so a link in one skill resolves to an entry in another; without a topology contract there is no `ids.json` and the skills slug by the rule in `categories.md`.

`discover:topology` is the seed for all six dependency discovery skills — the same
refinement-tier relationship `stack` has to `topology`, and the same one-way direction
`test-integration` has to `discover`. Both halves now live in one plugin, so the seed is an
invocation by skill name inside `discover` rather than a hand-off between plugins.

## Skill catalog

Skills grouped by plugin. **Outputs** names the durable result; **consumes** names what
it needs handed to it, blank when it needs nothing from another skill.

### discover

| Skill | Value produced | Outputs | Consumes |
|---|---|---|---|
| `stack` | What the codebase is built with — languages, runtimes, package managers, build commands, monorepo layout | `stack` contract, carrying the full inventory census | — |
| `docs` | What the project's own record says it must do — requirements, journey evidence, glossary, invariants; deep-reads 150 documents by default, fanning out to batch readers | `docs` contract | `stack` |
| `topology` | How the system deploys — components, real dependencies, third parties, config mechanism, startup order, standup difficulty | `topology` contract | `stack` |
| `personas` | The kinds of users the system has, human and automation, each with use cases and `file:line` evidence — **candidates for a human to confirm** | `personas` contract | `stack`, `docs` |
| `journeys` | The workflows users actually perform, ranked, grouped into clusters, each naming a persona, with dependency edges; near-duplicates are marked `trimmed`, not dropped — **candidates for a human to confirm** | `journeys` contract | `stack`, `docs`, `personas` |
| `access-matrix` | Which persona may perform which kept journey: each cell `allowed`, `denied`, `conditional` or `unknown`, with evidence and a flag where documents and code disagree | `access-matrix` contract | `stack`, `docs`, `personas`, `journeys` |
| `call-graph` | Every call in Go, Python, JavaScript and TypeScript source with an outcome; callers and call paths come from SQL | `call-graph` contract as the run file `call-graph.json`, and the run database's `definitions`, `calls`, `call_targets`, `call_facts` and `callbacks` tables ([run-database.md](../discover/references/contracts/run-database.md#call-graph)) | — |
| `package` | The libraries the system ships with, with declared/locked/installed resolution and the dependency edges between them, and the OS packages its Dockerfiles install, and with `--image <ref>` those of that image (`imagescan.py`) | `discovery` contract, `package` category; `syft-image.json` in the run with `--image`: `ref`, `digest` and `packages[]` (`name`, `version`, `ecosystem`, `purl`, `depends_on`) | `topology`, `ids.json`, `depscan.py` index (dynamic-loading sites; `os_packages` and `os_package_gaps`, the packages a Dockerfile's `RUN` lines install and the lines whose packages it cannot all list); `syft`; with `--image`, the named image, pulled if needed |
| `service` | Out-of-project services — databases, caches, queues, object stores, search, APIs — with how each is brought up and how it is declared to fail | `discovery` contract, `service` category | `topology`, `ids.json`, `depscan.py` index |
| `config` | The configuration the system must be supplied with, with what reads each key and what it declares as required or defaulted | `discovery` contract, `config` category | `topology`, `ids.json`, `depscan.py` index |
| `security` | The credential and permission surface — what each secret is named and where it is read, never its value | `discovery` contract, `security` category | `topology`, `ids.json`, `depscan.py` index |
| `platform` | Declared OS and cloud resources — CPU, memory, disk, GPU, architecture, runtime versions, managed services | `discovery` contract, `platform` category | `topology`, `ids.json`, `depscan.py` index |
| `network` | The names, hosts, and ports that must resolve and connect, inbound and outbound | `discovery` contract, `network` category | `topology`, `ids.json`, `depscan.py` index |
| `synthesize` | Merges the six discovery contracts into one inventory (carrying each category's scan confidence into `inventory.provenance`) and graph, adds the system's own components as nodes, and derives which dependencies carry a failure-relevant health condition; adds the optional `package_graph`, cited component → file → package → package paths per lockfile (package links read from the lockfile for pnpm 9, npm and Poetry, from syft or `# via` otherwise), and the optional `system_summary` of what the system is, and the optional `scanned_image` (`ref`, `digest`) when an image was scanned | `synthesis` contract, sealed in the run as `synthesis.json` | all six `discovery` contracts, `topology` (components), `syft.json` and `syft-image.json` from `package`, `idmap.py`, `depgraph.py`, `health.py`, `pkggraph.py` |
| `dependency-report` | Renders the `synthesis` contract into a human-readable document — inventory by category, health definitions, dependency graph, cycles, and assumptions, and states any scan confidence that is not `high`; with `--html`, also an offline page that adds the protection found in the code and what happens to a dependency's errors | `dependencies.md` sealed in the run and published to `docs/dependencies.md` (a `--ref` run is not published); with `--html`, `dependencies.html` in the run | `synthesis` contract; for `--html`, the `resilience` contract |
| `resilience` | What the system does, and what an operator would see, when each run-time dependency degrades or fails: per dependency and failure mode, the handling found (cited to `file:line`), the requirement, a status, and a remediation item with an expected signal | `resilience` contract as the run file `resilience.json`, and `resilience.html` in the run | `synthesis` contract, `depscan.py` index, the run's call graph (for `errors`) |
| `dependency-model` | Shortcut: the whole dependency model in one command, chaining `synthesize` then `dependency-report` (user-invoked only) | `synthesis` contract and the `dependency-report` document (published to `docs/dependencies.md` unless the run is a `--ref` run), and with `--html` the `dependencies.html` page | — (runs the skills it chains) |

All six discovery skills emit the same `discovery` envelope with exactly one key
under `categories` populated, so merging them is a key union rather than a
transform. `synthesize` is the dependency half's orchestrator: it gathers all six
contracts, merges them via `depgraph.py` into one inventory and graph — carrying each category's scan confidence into `inventory.provenance` and adding
one `component:<slug>` node per first-party component in the `topology`
contract, so the system's own parts are health anchors without ever being
inventory entries —
reconciles any `related_ids` that `depgraph.py` reports as `unresolved`, and
derives the health view with `health.py` — a deterministic pass over the
merged graph and its resilience facts, in which a dynamically loaded package
(one with a recorded loading site) contributes a condition — with the script filling `required_for`
from each service's `details.used_by` and `synthesize` may only add ids, while it
also records the gaps the envelopes cannot, and `pkggraph.py` sets `package_graph` in the draft from the run's sealed `syft.json`, `topology.json`, `ids.json` and the sources, and `scanned_image` from the run's `syft-image.json` when there is one — emitting the `synthesis` contract, sealed in the run as `synthesis.json`; a skill that invokes it takes the path it reports, or the one `runfiles.py path` prints. `dependency-report` renders that contract into
`dependencies.md` in the run and publishes it to `docs/dependencies.md`, stating any scan confidence that is not `high` and adding no facts of its own; a `--ref` run is not
published, so the checked-out tree is never touched, and no flag names another file. With `--html` it also takes the run's `resilience` contract (invoking `discover:resilience` when the run has none) and `dependency_report.py` writes `dependencies.html` in the run, which is never published. `depgraph.py` pairs the envelopes by run: it reads only the run's sealed contracts, and one copied in from another run is refused by its `run_id`, with no separate comparison of target and ref.

`resilience` is the judging layer built on `synthesize`: a deterministic script turns the `synthesis` contract and the `depscan.py` index into a worklist of dependency and failure-mode items, and the skill writes one finding per item. A checker enforces a status floor (a finding cannot be `gap` where the scan found handling) and holds every finding to the single failure-mode table in `failure-modes.json`, which defines both the vocabulary and the baseline requirement. It also reads the run's call graph, invoking `discover:call-graph` by name when the run has none: `errorpaths.py` lists the paths on which a dependency's error may be caught by nothing, the model gives each a verdict, and the checker rebuilds the list and compares what was copied from it.

### test-integration

| Skill | Value produced | Outputs | Consumes |
|---|---|---|---|
| `integration-test-plan` | A prioritized integration-test scenario plan, with a chosen boundary, a gap map, and recorded doc/code conflicts | `scenario` contract (always drafted and sealed as `scenarios.json` in the run), printed plan, `journeys.md` sealed in the run and published to `docs/journeys.md` (confirmed personas and clustered journeys) | orchestrates the five project skills (`stack`, `docs`, `topology`, `personas`, `journeys`) and the three below; optionally hands its run to `report:project` at the end |
| `conventions` | How tests are written and run here — frameworks, runner commands, unit/integration separation, house style | `conventions` contract as the run file `conventions.json` | `stack`; `docs` optional |
| `critique` | Which existing tests mislead — over-mocking, implementation-detail assertions, non-determinism; keep/repair/replace/delete per test | `critique` contract as the run file `critique.json` | `stack`; `docs` optional |
| `state` | How test state can be established and torn down — writable stores, factories, seeds, test-only endpoints | `state` contract as the run file `state.json` | `stack`; `docs` optional |
| `chaos-plan` | A chaos test plan with one scenario per dependency and failure mode, ordered by finding status, and an embedded run protocol; it executes nothing | `chaos-plan` contract and `chaos-plan.html`, written to `.local/chaos/` in the project root as `chaos-plan.<run_id>.json` and `.html`; `check` and `scripts/chaos_report.py` need only the plan, by target and run id (default the newest) | `resilience` and `synthesis` contracts, both sealed in its run; an environment profile named from `.local/chaos/profiles/`; optionally hands its run to `report:project` at the end |

### test-api-workflows

| Skill | Value produced | Outputs | Consumes |
|---|---|---|---|
| `init` | The project's OpenAPI and Arazzo spec locations, discovered and verified | `.local/openapi/config.yaml` | `.local/cats/config.yaml` as a spec hint, when present |
| `arazzo` | Confirmed (kept) journeys expressed as an Arazzo 1.0 workflow spec bound to real operations; trimmed journeys are skipped | `arazzo.yaml`; the lint's classified findings as the run file `arazzo.lint.json`, and a saved vacuum report as `arazzo.vacuum.json` | `docs/journeys.md`, `.local/openapi/config.yaml`; optionally hands its run to `report:project` at the end |
| `api-workflows` | Shortcut: an Arazzo spec in one command, running `init` when no OpenAPI spec is recorded, then `arazzo` (user-invoked only) | `.local/openapi/config.yaml` when created, `arazzo.yaml` | `docs/journeys.md` |

### test-api-fuzzing

| Skill | Value produced | Outputs | Consumes |
|---|---|---|---|
| `init` | Per-repo fuzzing setup, validated by a doctor check | `.local/cats/config.yaml`, committed false-positive rules file | — |
| `run` | An executed fuzzing campaign, parsed and classified | run database `.local/cats/results/cats-results.<run_id>.db`, the `latest.db` pointer to the last complete run | config, false-positive rules |
| `report` | Answers from the results database; also *is* the schema reference | queries and `cats-report.<run_id>.html` beside the database, found by run id | `latest.db` or a run id |
| `analyze` | Triage of true positives into real bug / spec gap / false-positive candidate, evidence-backed | remediation plan | `latest.db` |
| `fp` | Declarative false-positive rules, added only after a mandatory dry run | committed rules file (a draft rule is read from standard input, so no scratch file) | `latest.db` or a run id for the dry run |
| `api-fuzz` | Shortcut: a whole fuzzing pass, running `init` when `.local/cats/config.yaml` is missing, then `run`, `report` and `analyze` (user-invoked only) | run database, reports, remediation plan | — (runs the skills it chains) |

### report

| Skill | Value produced | Outputs | Consumes |
|---|---|---|---|
| `project` | One offline HTML run report: overview, personas and access, journeys, gaps, stack and topology, dependencies, resilience, test plans, Arazzo workflows, and what was not run; plain-language summaries from a small model, raw contract data one click away | One self-contained HTML file, the run's `run-report.html`; the run's sealed `summaries.json` | A run id and target: the run's sealed contracts, its chaos plan, `docs/journeys.md`, and the specs named in `.local/openapi/config.yaml` |
| `profile` | Shortcut: runs the six project discovery skills, saves their contracts, then renders them with `project` (user-invoked only) | The six contracts and the HTML report, in the run | — (runs the skills it chains; needs `discover`) |

### Self-contained plugins

These have no cross-plugin edges. Internal orchestration is noted where it exists.

| Plugin | Skills | Notes |
|---|---|---|
| `localization` | `analyze`, `coverage`, `detect-nonloc`, `translate-to`, `update-json`, `validate-translation`, `backfill` | `backfill` orchestrates the other six and opens the run its six skills share; `analyze` and `coverage` share the bundled `check-i18n.py` |
| `issues` | `backlog`, `create-issue` | Both read `.local/issue-tracker.json`; `create-issue` also reads `.local/repos.json` for a named target |
| `dependencies` | `bump` | Thin orchestrator over the `bumplib` CLI |
| `test-ui` | `vrt` | Reads `.local/repos.json` when present, else falls back to `gh` defaults |
| `environment` | `check`, `init` | `check` reads every plugin's `requirements.json`; `init` writes `.local/issue-tracker.json` (contract `environment/references/contracts/issue-tracker.schema.json`) for the `issues` skills |
| `session` | `go`, `handoff` | Share the bundled `repo-state.sh`; `handoff` writes a machine-local `HANDOFF.md` that `go` reads; a SessionStart hook prompts `go`; `go` invokes `issues:backlog` (optional) when the handoff queues no work |

## Entry points

| Goal | Start here | Then |
|---|---|---|
| Understand an unfamiliar repo | `/profile` | Runs the six `discover` skills (`stack`, `docs`, `personas`, `journeys`, `access-matrix`, `topology`) then `report:project`; or run `/discover:stack` then `docs`, `topology`, `personas` or `journeys` as needed |
| See who may do what | `/discover:access-matrix` | Runs `/discover:stack`, `docs`, `personas` and `journeys` when handed no contracts; emits the `access-matrix` contract |
| Design an integration test suite | `/test-integration:integration-test-plan` | It runs the whole `discover` + `test-integration` chain and gates on your confirmation |
| Generate an Arazzo workflow spec | `/test-integration:integration-test-plan` | `/api-workflows`, or `/test-api-workflows:init` then `/test-api-workflows:arazzo` — arazzo needs the confirmed `docs/journeys.md` |
| Fuzz an API | `/api-fuzz` | Runs `/test-api-fuzzing:init` when needed, then `run`, `report`, `analyze`; or `/test-api-fuzzing:init`, `/test-api-fuzzing:run`, then `/test-api-fuzzing:analyze`; `/test-api-fuzzing:fp` to suppress confirmed false positives |
| Audit a system's deployment shape and dependencies | `/dependency-model` | Runs `/discover:synthesize` then `/discover:dependency-report`; or `/discover:stack`, `/discover:topology`, then `/discover:synthesize` and `/discover:dependency-report`; `--html` adds an offline page and runs `/discover:resilience` when the run has no sealed analysis |
| Plan failure testing of dependencies | `/test-integration:chaos-plan` | Needs the `resilience` and `synthesis` contracts (invokes `/discover:synthesize` and `/discover:resilience` when handed none); writes `chaos-plan.json` and `chaos-plan.html` under `.local/chaos/`, and executes nothing |
| Find monitoring and resilience gaps | `/discover:resilience` | Runs `/discover:synthesize` when handed no `synthesis` contract and `/discover:call-graph` when the run has no call graph; writes `resilience.json` and an HTML report |
| Update dependencies | `/dependencies:bump` | — |
| Confirm the tooling is installed | `/environment:check` | `--fix` for declared remedies |

## Run files

One resolver, `scripts/runfiles.py` (standard library only), decides where every file a skill writes or hands on lives. Each of `discover`, `test-integration`, `report`, `test-api-workflows`, `test-api-fuzzing`, `dependencies` and `localization` carries a byte-identical copy at `<plugin>/scripts/runfiles.py`, generated by `scripts/gen_runfiles.py`; beside it are copies of `runtables.py`, which makes the run database's tables and loads and rebuilds documents, and of `runshapes.json`, the schemas reduced to what storage needs; a copy learns which plugin it belongs to from the `.claude-plugin/plugin.json` above its `scripts/` directory. Every script of the first five of those plugins that reads or writes a generated file imports it, directly or through its library package (`depscanlib`, `resiliencelib`, `chaoslib`, `runreport`, `catslib`); `dependencies` uses it only for `bump.py`'s Python `audit`, which exports into the run's `work/bump/<n>/` scratch (`dependencies:bump`); `localization` uses it through `i18n_files.py` for `check-i18n.py`, which copies each locale file's original into the run's `work/analyze/` scratch (`localization:analyze`); the helper modules that touch no such file (`contractrefs`, `jsonargs`, `repowalk`) do not. `test-api-fuzzing` also asks the resolver for `sibling_scratch(run, skill)`, a read-only listing of `(run id, work/<skill>)` for every other run of the run's target (it creates nothing, and skips links, non-run names and runs of another layout or target), which `run` uses to sweep the token-bearing `cats-headers*` files that a crashed earlier run left in `work/run/`. `localization` also holds the dedupe plan (`dedupe-plan.<run_id>.txt`, or `.yaml` for `--format yaml`) in the run: `find_duplicate_localizations.py` opens the run as `localization:backfill` unless handed `--run`, and `--force` replaces a plan that exists. `localization:backfill` and `update-json` keep the originals of the locale files they change in their own scratch (`work/backfill/`, `work/update-json/`), first copy wins. `environment` and `issues` carry no copy: `env_check.py` asks git for the top level, and `issues` has no script that reads or writes a generated file. `session` keeps its private directories under its state home (`${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/scratch/`), not in a run.

**`.local/` lookup.** Every reader finds a project's `.local/` by one rule: it is the directory of that name at the target's git top level; when that does not exist and the target is in a real linked worktree (the git directory differs from the git common directory, and the common directory is named `.git` or is itself a bare repository), it is the `.local/` beside the main checkout's git directory (the parent of `git rev-parse --path-format=absolute --git-common-dir`), when that one exists; when neither exists, the top level's is named. A submodule and a checkout with a separate git directory never fall back: they use their own top level's. With no work tree (inside `.git/` or in a bare repository) the readers refuse, each in its own way: the resolver's `local_dir` raises, the snippet exits 1, `repo-state.sh` exits 2, and `env_check.py` reports `no work tree here`; with no repository at all the resolver and the snippet name the working directory's `.local/`, while `env_check.py` reports that it is not inside a git repository, and `repo-state.sh` exits 2 (ADR 0004, #179 addendum). The choice is made for the whole directory, never per file; one exception: a run keeps the database it has, so a linked worktree that gets a `.local/` during a run still uses the main checkout's database. The resolver's `local_dir` in `scripts/runfiles.py` is the definition. The readers that do not import it carry the same logic in their own language: `_local_dir` in `environment/scripts/env_check.py` (for a `scope: repo` path under `.local/`), `state_section` in `session/scripts/repo-state.sh` (which takes the main checkout as the parent of the git common directory only for a real linked worktree of a normal checkout or of a bare repository, and otherwise stays at the top level), and a lookup snippet, wrapped in a subshell that prints the path for later steps to use literally, in `environment:init`, `issues/references/finding-the-tracker.md` (followed by `issues:backlog` and `issues:create-issue`), `test-ui:vrt`, and `test-api-workflows` `init`, `api-workflows` and `arazzo` (the last three `cd` into `[path]` before the lookup, inside the subshell). `test-api-fuzzing` `init`, `api-fuzz`, `analyze` and `run` and `test-integration:chaos-plan` only say where a script looks, with the phrase "main checkout's in a linked worktree that has none" (the pinned text, after "at the git top level" or its equivalent). `tests/test_local_dir_rule.py` (with `tests/local_dir_fixtures.py`) drives every reader through one fixture matrix and compares each answer with `local_dir`, so a reader that drifts fails. Known limitation: a separate git directory that is itself named `.git`, with a linked worktree, still falls back to that directory's parent (ADR 0004, #179 addendum).

**The run database.** A JSON file of a run that is not a tool's output (contracts, indexes, `summaries.json`) is stored as a document in `.local/runs/run.<run_id>.db` of the target, found by the `.local/` rule above; `seal` and the scripts store it there. Scripts read the database, never the read-only copy (mode 0400) that each store writes to the run directory. `revise` writes a stored contract back to a draft, and sealing that draft replaces it; it is refused for a contract a script writes and for one something was derived from. `join` and `path` write a missing or changed copy again from the database, and `join` also a missing run directory, so sealed contracts survive a reboot; drafts, reports, raw tool output and `--ref` snapshots do not come back. A database is never deleted, and nothing edits `.gitignore`: `runfiles.py open` prints a note when git would show the file. The table and the views over it are a contract, [run database](../discover/references/contracts/run-database.md).

**Three homes.** A file lives in one of three places, named by its row in the resolver's table:

| Home | Where | Lifetime |
|---|---|---|
| `run` | `<tempfile.gettempdir()>/estack-<uid>/runs/<run_id>/` | Retention: the five newest runs per target, nothing changed within 24 hours is deleted; a run directory without a parseable manifest, or whose manifest of the current layout (2) names another run, is pruned too as junk, on the same 24-hour rule (a parseable manifest of another layout never is). Stored JSON is also in the run database, which is never deleted |
| `project:<area>` | `<project>/.local/<area>/` (the git top level; in a linked worktree of a normal checkout or of a bare repository, the main checkout's `.local/` when the worktree has none; a submodule and a separate git directory use their own top level) | The resolver never prunes it; fuzzing results keep `keep_runs` databases, pruned by `test-api-fuzzing:run` and `prune`, not by the resolver, and so are raw reports with no database once beyond `keep_runs` and a day old; an unfinished run is kept for 24 hours after its last change or its last read, and so is a finished one whose `cats-results.<run_id>.running` marker `test-api-fuzzing:run` holds until it returns |
| `published:<path>` | A fixed path in the target, such as `docs/journeys.md`, copied from a sealed run file by `publish` | Owned by the project |

`test-api-fuzzing:run` and `parse` open a run only for its id and scratch; the database, the raw report and the HTML report are project files under `.local/cats/results/`, and `latest` there means `latest.db`, the pointer to the last complete, valid run, not the resolver's newest id.

**Root layout.** `estack-<uid>/` and `runs/` are mode 0700 and refused when a symlink or reachable by others. `snapshots/<commit>/` is where the checkout of a run opened with `--ref` lives (the resolver names the path; `depscan.py --run` extracts it once per commit into a staging directory and renames it into place, so two runs of one commit share one read-only tree, the unsafe links it left out are recorded in its `.git/refused.json`, which no scan walks, and a lost race uses the winner's tree); it is deleted when no remaining run's manifest names the commit and nothing in it changed within 24 hours. A run directory holds:

| File | Content |
|---|---|
| `run.<run_id>.json` | The manifest: `layout`, `run_id`, `target`, `ref` (`{name, commit}` or null), `started_at`, `opened_by` |
| `plugin.<plugin>.<run_id>.json` | The plugin record, written once per plugin that joins: `layout`, `run_id`, `plugin`, `contracts_dir` (that plugin's `references/contracts`, where schemas for its rows are found) |
| `<stem>.<run_id>.<ext>` | A sealed file: complete, under its final name; for stored JSON, a read-only copy of the database's document |
| `<stem>.<run_id>.draft.<ext>` | A draft: a producer is still writing it |
| `work/<skill>/` | One skill's private scratch |

**The table.** A path can be obtained only for a row of `TABLE`: each row names the file, its home, its kind (`contract`, `index`, `tool` or `rendering`), the owning skill, the schema (for a contract), the files it derives from, and what seals it (`cli`, `script` or a validator's file name). The `pairing` column is `run` for most rows and `provenance` for `chaos-plan.json`, `chaos-plan.html`, `cats-results.db`, `cats-report.raw` (a directory) and `cats-report.html`, whose home is a project directory (`project:chaos`, `project:cats/results`) that outlives any run. A `home` may name two places, as `run,published:docs/journeys.md` does: the sealed run file and the copy `publish` writes into the target. A consumer in run R reads input X only from the path derived for (R, X) and rejects a JSON file (contract, index or JSON rendering such as `summaries.json`; `_is_json` decides) unless the content's `run_id` is R; a `tool` row, whose format is another tool's, is exempt. A project-data row is read by `read_project_json` (`chaos-plan.json`, for example, whose `pairing` is `provenance`): it is named by its own run id, and the reader requires only that the id in the file name equal the id in the content, never the reader's own run. `read_project_json` consults the `pairing` column: it refuses a row whose pairing is not `provenance`, and `write_project_text_for` writes a project-data text file or rendering from the target and an id alone, for a run that is already gone. The freeze rule refuses rewriting or revising a file once a direct derivation of it exists.

**How a skill gets a run.** `runfiles.py open --skill <plugin>:<skill> [target] [--ref REF]` creates a run and prints it; a skill handed `--run <id>` calls `join --run <id>` (which also accepts `--run latest`, `--need KEY`, `--lacks KEY` and `--kind contract|index|rendering|tool`, repeatable: with `latest`, a run qualifies only if it holds a sealed row of one of the named kinds, which an explicit id ignores). A runs root inside the target is refused, by id as with `latest`. `latest` looks at the runs of the temp directory and of the target's `.local/runs/` together, names on standard error the first three newer databases it could not use and counts the rest, and with `--lacks` of a key that is not a rendering considers only the five newest runs of the target. Then `path`, `draft`, `seal`, `publish` and `scratch` take `--run <id>`. `seal` given the text a validator read and checked writes exactly that validated text, whatever the draft holds. `publish` writes nothing when the target document differs from the run's file only in the run's own id, and says so with a JSON `note` on standard error (a `--ref` run, which is never published, also gets a note, a different one). For a JSON row, `seal` writes the text it checked (the draft read once, or the `text` a validator passes), so a CRLF draft is sealed with LF; any other row (a `.md` or `.html` rendering) is linked or copied byte for byte. `seal` refuses a draft that is a symlink or not a regular file. A user-owned input is read only when it is a regular file: a symlinked `docs/journeys.md` (read by `project_report.py`) or a symlinked named chaos profile is refused with a message that names the link, and only the OpenAPI and Arazzo specs that `.local/openapi/config.yaml` names (kept inside the repository) may be links. A draft is claimed by a direct `O_EXCL` create. Where the file system has no hard links, the other exclusive creates (`seal` of a non-rendering file that is not stored in the database, a script's write of such a file without `force`, the plugin record and a project-home write) take an O_EXCL claim file `.claim-<name>` first, then copy to a `.tmp-` name that is fsynced and renamed with `os.replace`, so the final name never holds a partial file; a rendering or a `force` write replaces the file without the claim, so the exclusivity holds only among writers that take the claim. A crash can leave the claim, and a later write of that name is then refused with an error that names the claim file ("claimed by another writer or left by a killed one: <path>"), not as an existing file. In a run directory a new run starts clean; a claim left in a project home (`.local/chaos/`, `.local/cats/results/`) is not cleared by a new run and stays until it is deleted by hand, since the resolver never prunes there. A script that imports the module passes `script=__file__` so the plugin record names the right plugin. `depscan.py --run <id>` is a producer in the same form: it reads its target and ref from the manifest, writes `depscan.<run_id>.json` once (`--force` replaces it until a draft written from it exists), and prints that path; without `--run` it prints a working-tree scan on stdout and writes nothing. The scan carries no `run_dir` or `scan_root`: the scan root is the manifest's. `resilience_evidence.py`, `resilience_check.py` and `resilience_report.py` take `--run <id>` and no file path too: they read `synthesis.json` and `depscan.json` through the resolver, so a file of another run is refused by its `run_id`, which replaced the comparison of the synthesis's target and ref with the scan's; the worklist is written to the skill's scratch, `resilience_check.py` seals `resilience.json`, and `resilience.html` is written in the run only. `chaos_plan.py generate [target] --run <id> [--profile <name>]` reads the run's sealed `resilience.json` and `synthesis.json` through the resolver, so a file of another run, a byte-identical copy included, is refused by its `run_id`: that replaced the SHA-256 of the synthesis file that `resilience.json` used to record (the digest is gone from the resilience contract, its worklist and its checker) and the target and ref comparison. A named profile in `.local/chaos/profiles/<name>.json` becomes the run's `profile.json`, and the plan is written to `.local/chaos/chaos-plan.<run_id>.json`; `chaos_plan.py check` and `chaos_report.py` take `[target] [--run <id>|latest]` and read only that plan. `validate.py` has one form, `validate.py <contract> --run <id> [<key>]`; a document outside a run is validated by calling `validate.validate`. Plain `seal` refuses a contract a validator seals and names the command: `validate.py` for discover's contracts (`stack.json`, `topology.json` and `docs.json` included), and `test-integration`'s `validate_contract.py <key> --run <id>` for `conventions.json`, `critique.json`, `state.json` and `scenarios.json`, which it checks against their published schemas. `project_report.py [target] [--run <id>|latest] [--title T] [--open] [--check-summaries]` finds its inputs by run (the run's sealed contracts, this run's chaos plan, `docs/journeys.md`, and the specs `.local/openapi/config.yaml` names), validates each contract against the schema in the directory its plugin's record names, writes the run's `run-report.html` in place, and seals `summaries.json` once `--check-summaries` has validated its draft; the inputs table prints each input's run id instead of a digest. Files in a tool's own format (`syft.json`, `arazzo.vacuum.json`) pair by name only, since they carry no `run_id`: `pkglifecycle.py` cannot reject a `syft.json` copied in from another run (a pinned gap, `test_the_syft_gap_is_pinned`; closing it is a design change deferred to Eric).

## Keeping this current

A plugin that adds a cross-plugin edge is not done until this document reflects it:

1. Add the node and the labelled edge to the graph, using the solid/dashed convention.
2. Add or update the plugin's rows in the skill catalog.
3. Add an entry-point row if the plugin serves a goal a user would state directly.

New contracts live at `<plugin>/references/contracts/<name>.schema.json` with a worked
example beside them in `examples/`, matching the `discover` and `test-integration` house style.

After editing `scripts/runfiles.py`, `scripts/runtables.py`, a schema in `scripts/run-schemas/` or the contract schema of a file the run database stores, run `uv run scripts/gen_runfiles.py` and commit the regenerated plugin copies; `uv run scripts/gen_runfiles.py --check` (also asserted by `tests/test_runfiles_copies.py`) fails when a copy is missing or stale. A landing that gives another plugin the resolver adds it to `PLUGINS` in the generator.
