---
name: network
description: Enumerate the names, hosts, and ports a system must resolve and connect to — inbound listeners, outbound endpoints, DNS, proxies, and ingress. Nothing is resolved or probed. Read-only. Use when mapping a system's network surface or planning egress policy. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# network

Enumerate the names, hosts, and ports a system must resolve and connect to.
Emits the `discovery` contract with the `network` category populated.

**This skill never executes the project.** It reads the shared scan output and
the repository's own files; nothing is resolved, connected to, or probed.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/network.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/network.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> network.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Sequence: `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`

## Usage

    /discover:network [path] [--ref <branch>] [--run <id>]

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`. Never run the inventory script by path.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:network` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:network
    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. Use `python3` in place of `uv run --script` if `uv` is unavailable. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:network` prints, never in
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

Claim the draft with `runfiles.py draft [path] --run <run_id> network.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> network.json`: it seals a valid draft as
`network.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `network.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read `findings.host_port_literals` and `findings.url_literals` (the URL is
   in `value`) — both carry `file:line`, which goes straight into `evidence`,
   and `path_class`: keep `first-party`, see `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`. **Filter out registry and
   lockfile URLs before doing anything else with `url_literals`.** A
   package-download URL (`files.pythonhosted.org`, `registry.npmjs.org`, a Go
   module proxy, and the like) inside `uv.lock`, `package-lock.json`, `go.sum`,
   or a similar lockfile is a build-time artifact source, not a network path the
   running system reaches — it belongs to `package`, not here. Measured on this
   repository, 2035 of 2339 `url_literals` entries were exactly this:
   package-download URLs from `uv.lock` files. Recording them here would drown
   the real network surface in noise.
2. Read `findings.k8s_network` (Service/Ingress/NetworkPolicy objects and
   containerPorts: `kind`, `name`, `ports`, `file:line`), and `files.compose` and `files.k8s` for published ports, services, and
   ingress; `files.iac` for security groups, egress rules, and DNS records; and
   proxy configuration wherever it lives.
3. Set `id` to `network:<slug>` (by the `categories.md` rule; a link to a listed
   service or component uses its `ids.json` id) and `name` to the literal being recorded (e.g.
   `postgres:5432`).
4. Set `details.kind` and `details.direction` from what the declaration is: a
   published container port is `port` / `inbound`; a connection string host is
   `hostname` / `outbound`; an ingress host is `ingress` / `inbound`.
5. Set `details.value` to the literal as written, and
   `details.resolution_mechanism` to how the name is expected to resolve
   (compose service name, kubernetes DNS, public DNS, hosts file,
   environment-supplied), `null` when the repository does not say.
6. Link `related_ids` to the `service:` entry this path reaches and the
   `config:` key that supplies it. Build each id by the rule in `categories.md` ("Ids").
7. `resilience` on a network entry: correlate `findings.resilience_calls` in the
   same file where the endpoint is used, exactly as `service` does. Each of
   `timeout`, `retry`, `fallback`, `health_check` is `null` or an object with
   `evidence[]` and `value` (`timeout`) or `description` (the others), e.g.
   `"timeout": {"value": "5s", "evidence": ["client.go:42"]}`; see
   `${CLAUDE_PLUGIN_ROOT}/references/resilience-signatures.md` for the `kind` mapping.
8. If the scan's `coverage.skipped` is non-empty, record one assumption per
   skipped language, naming the language and what went unscanned.
9. Set `lifecycle` to `run` on every dependency — these are needed while the service runs.
10. Draft, validate and seal the envelope as Output location says (`validate.py discovery
    --run <run_id> network.json`, exit 0 = sealed); fix what it names in the draft and run
    it again until it passes. Then reply with the run id, the sealed path and a short prose
    summary: entry count by `direction`, how many carry no declared resolution mechanism,
    and the category's `status`.

## Rules

- Read-only. Nothing is resolved and nothing is probed. A hostname that
  resolves on your workstation may not resolve where the system runs; a port
  that answers here proves nothing there. Record what is declared.
- `network` records the path used to reach a dependency; `service` records the
  thing itself. Both record the same `postgres:5432` and link through
  `related_ids`.
- Dev-only endpoints (OAuth stubs, Tilt or local registries, ports that only a
  Makefile or dev compose file opens) are not recorded: `lifecycle` here is
  `run`, and these never ship in the runtime artifact. Note their exclusion in
  one assumption, naming the files.
- Ignore registry and lockfile URLs — they name where a package is downloaded
  from, not a network path the running system reaches. See step 1.
- When a URL embeds what is plainly a credential in its path (a webhook
  token, a signed URL segment), record the URL with that segment replaced by
  `***`, and record in this category's `assumptions[]` that a credential is
  embedded in the URL, naming the entry id and never the value. The `security`
  category cannot be told directly: skills share no channel, and `dependency-report` reads
  each category's `assumptions[]`.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third. It records which environment
  must contain the dependency, and it does **not** determine health.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding
  for a project this category does not apply to. A scan that could not complete
  is `failed`.
- No criticality, no blast radius, no monitoring-gap judgment, no test strategy.
  This layer reports facts.
