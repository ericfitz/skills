---
name: service
description: Identify the out-of-project services a system needs — databases, caches, queues, object stores, search engines, and APIs — with the timeout, retry, fallback, and health-check declarations that bear on how each one fails. Read-only. Use when mapping a system's runtime dependencies or planning failure testing. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# service

Identify the out-of-project services a system depends on — databases, caches,
queues, object stores, search engines, and APIs — along with the resilience
declarations that bear on how each one fails. Emits the `discovery` contract
with the `service` category populated.

**This skill never executes anything.** Nothing resolves a name, opens a
socket, or boots a container; every entry comes from reading files.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/service.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/service.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> service.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Resilience signatures: `${CLAUDE_PLUGIN_ROOT}/references/resilience-signatures.md`

## Usage

    /discover:service [path] [--ref <branch>] [--run <id>]

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`: the object `{"contract": "discover:topology",
"contract_version": "<its version>"}`, or `null` if you bootstrapped your own seed.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:service` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:service
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:service` prints, never in
`<run_dir>` itself, which is for envelopes and shared inputs; other skills run
concurrently and would overwrite it.

Read evidence files from the `scan_root` that `open` or `join` printed, not from `<path>`: with
`--ref` they differ, and `scan_root` is the snapshot of that branch. Copy the
scan's `target` and `ref` into the envelope unchanged.
Set the envelope's `scan` to the index's `scan_version` and its
`coverage.confidence`, both copied unchanged:
`{"scan_version": ..., "confidence": ...}`. Read them from
the run's scan, `depscan.<run_id>.json`, never from the example, and never raise or lower the
confidence yourself.

Follow a symlink only if it is relative and stays inside the repo. The scan
lists every other link in `unsafe_links[]` and never reads through them; do
not open those paths either, and do not follow any other link that is
absolute or leaves the repo. In a repo under analysis such a link is treated
as hostile: it would pull whatever it points at, a key file or `/etc`, into
the evidence.

Shared ids: when `runfiles.py path [path] --run <run_id> ids.json` prints a path, read that
file before writing any id and use the ids it lists for the components and services the
topology names (rule: `categories.md`, "Ids"). Without it, build ids by the slug rule.

## Output location

Claim the draft with `runfiles.py draft [path] --run <run_id> service.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> service.json`: it seals a valid draft as
`service.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `service.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read the index from the run's scan, `depscan.<run_id>.json`.

2. Seed from the `topology` contract's `real_dependencies` and
   `external_third_parties`. These are coarse by design — refine them, do not
   simply copy them. But each topology-named service stays one entry under its
   `ids.json` id: put finer detail inside that entry, and add a separate service
   only for something the topology does not name.
3. Read every file under the index's `files.compose`, `files.k8s`, and
   `files.iac` for service declarations: images, chart dependencies, managed-
   service resources.
4. Read `findings.url_literals` (the URL is in `value`) and
   `findings.host_port_literals`, keeping `path_class: first-party` (see
   `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`), for services
   the config files do not declare, and the manifests from the `package`
   category for client libraries that imply one. **Filter out registry and
   lockfile URLs before reading `url_literals`.** A package-download URL
   (`files.pythonhosted.org`, `registry.npmjs.org`, a Go module proxy, and
   the like) inside `uv.lock`, `package-lock.json`, `go.sum`, or a similar
   lockfile is a build-time artifact source, not a service the running
   system depends on — it belongs to `package`, not here.
5. For each service identified, set `id` to `service:<slug>`. A service the
   topology names takes exactly its `ids.json` id (when the file exists) and you
   never shorten or rename it. One the topology does not name is slugged from the
   service's name by the rule in `categories.md` (e.g. `service:stripe-api`), with
   a suffix only when the repository distinguishes two instances. Set `name` to
   the service's plain name (e.g. `postgres`, `stripe`). Set `evidence` to the `file:line` locations that
   show this service exists: the compose/k8s/iac declaration line, the
   url/host-port literal's line, or the client-construction line — the
   schema requires `id`, `name`, and `evidence`, and none of them is implied
   by anything else you set.
6. Assign `details.kind` from the enumerated set (`database`, `cache`,
   `queue`, `object-store`, `search`, `api`), and `details.managed_by` from how
   it is brought up: `compose`, `kubernetes`, `terraform`, `managed-cloud`,
   `external`, `unknown` (or `null`). Set `details.client_library` to the client
   package as the code imports it (`github.com/jackc/pgx/v5`,
   `@angular/common/http`, `redis`), since it is matched against the packages of
   the call graph; `null` when none is known.
7. Fill `details.config_keys[]` from `findings.env_refs` whose name plainly
   points at this service, and link each to its `config:` id in
   `related_ids`.
8. Fill `resilience` per `resilience-signatures.md`: correlate
   `findings.resilience_calls` in the files that construct this service's
   client, record the call's `file:line` as evidence, and set every fact you
   cannot find to `null`. The scanner's `kind` does not name-match the
   contract's facts one-to-one: a `deadline` match fills `timeout`, and a
   `circuit-breaker` match fills `fallback` (with `description` naming the
   library) — see the mapping table in `resilience-signatures.md`.
   Clients are often built in one package (`auth`, `db`) and used elsewhere, so
   the same file is not enough. Correlate a call to this service when any of
   these holds, in this order: it is in the file that constructs the client; it
   is in a file that imports the package or type that wraps the client; the
   call's argument or receiver is the client, its wrapper, or a config value
   read for this service. A `context.WithTimeout` in a handler that never
   touches the client does not qualify. Record the call's `file:line` as
   evidence and, when the link is by import or wrapper rather than the same
   file, add an assumption saying so. If several services share one wrapper,
   leave the facts `null` rather than guess which one.
9. Set `resilience.on_path`, an array of any of `startup` (startup wiring),
   `request` (a request handler), `background` (a worker or job), `build` (a
   build step); no other value is valid. Leave it `[]` when the repository does
   not say.
10. Link `related_ids` to the `network:` entry for the host and port this
    service is reached on. Both categories record it; `categories.md` has
    the rule, and its "Ids" section says how to build each id.
    Also set `details.used_by`: for each first-party component (a
    `component:` id from the topology contract) whose code or deployment
    manifests use this service, one `{"component_id", "evidence"}` entry with
    at least one `file:line` of the use. Omit the field when no component can
    be tied to the service; never guess one.
11. If the index's `coverage.skipped` is non-empty, record one assumption per
    skipped language naming it and what went unscanned.
12. Set `lifecycle` to `run` on every dependency — these are needed while the service runs.
13. Draft, validate and seal the envelope as Output location says (`validate.py discovery
    --run <run_id> service.json`, exit 0 = sealed); fix what it names in the draft and run
    it again until it passes. Then reply with the run id, the sealed path and a short prose
    summary: service count by `details.kind`, and the category's `status`.

## Rules

- Read-only; an unconfirmable claim becomes an assumption, never a probe.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third. It records which environment
  must contain the dependency, and it does **not** determine health.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding
  for a pure library or CLI. A scan that could not complete is `failed`.
- `service` records the thing depended on; `network` records the path used to
  reach it. Both categories record the same `postgres:5432` and link through
  `related_ids`.
- When a URL embeds what is plainly a credential in its path (a webhook
  token, a signed URL segment), record the URL with that segment replaced by
  `***`, and record in this category's `assumptions[]` that a credential is
  embedded in the URL, naming the entry id and never the value. The `security`
  category cannot be told directly: skills share no channel, and `dependency-report` reads
  each category's `assumptions[]`.
- No criticality, no blast radius, no monitoring-gap judgment, no test
  strategy. This layer reports facts.
- Never run the inventory script by path; invoke `discover:topology` by name, handing it `--run <run_id>`.
