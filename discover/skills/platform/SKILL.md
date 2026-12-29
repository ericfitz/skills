---
name: platform
description: Enumerate the OS and cloud resources a system declares a need for — CPU, memory, disk, GPU, architecture, runtime versions, and managed cloud services. Every figure is a declared one; nothing is measured. Read-only. Use when sizing an environment or planning capacity review. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# platform

Enumerate the OS and cloud resources a system declares a need for. Emits the
`discovery` contract with the `platform` category populated.

**This skill never executes the project.** It reads the shared scan output and
the repository's own files; nothing is built, started, or queried at runtime.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/platform.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/platform.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> platform.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Sequence: `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`

## Usage

    /discover:platform [path] [--ref <branch>] [--run <id>]

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`. Never run the inventory script by path.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:platform` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:platform
    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. Use `python3` in place of `uv run --script` if `uv` is unavailable. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:platform` prints, never in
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

Claim the draft with `runfiles.py draft [path] --run <run_id> platform.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> platform.json`: it seals a valid draft as
`platform.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `platform.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read `findings.resource_limits` — each record carries `kind`
   (`cpu`/`memory`/`disk`/`gpu`/`arch`/`runtime-version`), the declared figure
   as `raw`, `file:line`, and the `source` it came from
   (`dockerfile`/`compose`/`kubernetes`). Set `details.kind` and
   `details.source` directly from those two fields, and the record's `file:line`
   goes straight into `evidence`. `bound` (`request`/`limit`) and `component`
   (container or service) are set where the file shows them; use them in `name`.
   A declaration carrying both cpu and memory (`cpu: 2, memory: 4Gi`) is two
   entries, one `cpu` and one `memory`, each with its own `declared_value` —
   there is no combined kind, and never put two figures in one `declared_value`.
2. Set `id` to `platform:<slug>` and `name` to a short label for the figure
   (e.g. `api memory limit`).
3. Read `files.iac` for managed cloud services the system provisions, and
   `files.ci` for runner and image declarations. For each, set `details.kind`
   to `cloud-service`, and `details.source` to `iac` or `ci` as appropriate.
4. Read language manifests for declared runtime version floors — `go.mod`'s
   `go` directive, `package.json` `engines`, `requires-python` in
   `pyproject.toml`, `rust-version` in `Cargo.toml`, `.tool-versions` — and set
   `details.kind` to `runtime-version` and `details.source` to `manifest`.
   A base image tagged `:latest` is also a `runtime-version`: record the tag as
   declared (`node:latest`) and add an assumption that it is unpinned, so the
   version it resolves to is unknown.
5. Set `details.declared_value` to the figure **exactly as the repository
   writes it** — `512Mi`, not `512 MiB`, not `536870912`. For a `cloud-service`
   entry this figure is not a number: write the resource type together with
   whatever sizing or tier the repository declares for it — e.g.
   `aws_db_instance (db.t3.micro)`, `google_storage_bucket (STANDARD)` — never
   just the bare resource type with nothing after it, and never a class or tier
   you infer rather than one the repository states.
6. Set `details.component` to the container or service the figure applies to,
   `null` when it is repository-wide.
7. `resilience` on a platform entry: all four facts `null`, `on_path` from the
   stage the figure applies to.
8. If the scan's `coverage.skipped` is non-empty, record one assumption per
   skipped language, naming the language and what went unscanned.
9. Set `lifecycle` to `run` on every platform entry, whatever `details.kind`
   is — a CPU, memory, disk, or GPU limit, a cloud service, an architecture,
   an OS, or a `runtime-version` floor all constrain the environment the
   system runs in, not merely where it was built. **One owner-decided
   exception (2026-09-28):** a fact about the CI/build environment itself —
   a `runs-on: ubuntu-latest` runner OS, a CI job's `container:` image, a CI
   `runtime-version` such as `setup-go`'s `go-version` — is `lifecycle: build`.
   Test: does the fact describe where the code is built and tested, not where
   it runs? A Dockerfile `FROM` of the shipped image, compose, k8s, IaC, and
   manifest floors describe the runtime and stay `run`.
10. Draft, validate and seal the envelope as Output location says (`validate.py discovery
    --run <run_id> platform.json`, exit 0 = sealed); fix what it names in the draft and run
    it again until it passes. Then reply with the run id, the sealed path and a short prose
    summary: figure count by `kind`, which components carry no declared limit at all, and
    the category's `status`.

## Rules

- Read-only. Nothing is installed, built, started, or queried at runtime.
- Latency and bandwidth come only from declared timeouts and documented SLOs.
  There is nothing to measure from here, and a figure measured on a developer's
  machine would be a confidently wrong figure.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third. It records which environment
  must contain the dependency, and it does **not** determine health.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding
  for a project this category does not apply to. A scan that could not complete
  is `failed`.
- No criticality, no blast radius, no monitoring-gap judgment, no test strategy.
  This layer reports facts.
