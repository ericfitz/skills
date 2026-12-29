---
name: security
description: Enumerate the secrets and permissions a system requires — what each credential is named, where it is read, and which policies grant what. Records names and locations only, never values. Read-only. Use when auditing a system's credential surface or planning least-privilege review. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# security

Enumerate the secrets and permissions a system requires. Emits the `discovery`
contract with the `security` category populated.

**This skill never executes the project.** It reads the shared scan output and
the repository's own files; nothing is built, started, or queried at runtime.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/security.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/security.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> security.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Sequence: `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`

## Usage

    /discover:security [path] [--ref <branch>] [--run <id>]

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`. Never run the inventory script by path.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:security` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:security
    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. Use `python3` in place of `uv run --script` if `uv` is unavailable. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:security` prints, never in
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

Claim the draft with `runfiles.py draft [path] --run <run_id> security.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> security.json`: it seals a valid draft as
`security.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `security.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read `findings.secret_refs` (Kubernetes `secretKeyRef`: `env`, `secret`, `key`,
   `file:line`; names only) alongside `findings.secret_shaped_keys` — the scanner records key names and
   locations and deliberately never captures a value; the `file:line` of each
   record goes straight into `evidence`. Filter on `path_class` (see
   `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`): `test`, `docs`, `vendored` and
   `generated` hits are rarely real credentials.
2. Read IAM, RBAC, and policy files under `files.iac` and `files.k8s` for
   grants, roles, and scopes.
3. Read auth middleware and client construction for the credentials they
   consume.
4. Set `id` to `security:<slug>` and `name` to the credential's literal name
   (the env var, secret, or role name — e.g. `POSTGRES_PASSWORD`).
5. Set `details.kind` from the enumerated set, `details.provider` from where the
   credential lives (`kubernetes`, `vault`, `aws-secrets-manager`, `env`, `file`,
   `unknown`), `details.scope` from what it authorises, and
   `details.granted_to[]` from the principals a policy names.
6. Set `details.rotation_declared` true only when the repository declares a
   rotation mechanism.
7. `resilience` on a security entry: all four facts `null`, `on_path` from where
   the credential is read.
8. If the scan's `coverage.skipped` is non-empty, record one assumption per
   skipped language, naming the language and what went unscanned.
9. Set `lifecycle` per `${CLAUDE_PLUGIN_ROOT}/references/definitions.md`: `run` for a credential the
   deployed service reads (Kubernetes `secretKeyRef`, runtime env, mounted
   secret); `build` for one needed only to build or test. A secret referenced
   only from CI workflows (`.github/workflows/`, e.g. `secrets.X`) is `build`:
   name it, set `provider` `unknown` unless the workflow names one, and cite the
   workflow `file:line`. If a workflow injects it into a deployed artifact or
   deploys with it, record that in `scope`; if the same name is also read at
   runtime, that is a separate `run` entry (see next step).
   Test-only credentials (`path_class` `test`) are `build`.
10. Environments and repeats. The schema has no environment field. When a
    credential exists only in one environment (dev compose, staging overlay,
    prod manifest), say so in `scope` and record the evidence path. When one env
    var or secret name is read in several places or environments, emit one entry
    per distinct role (different `lifecycle`, provider, or environment) with
    distinct ids (`security:<slug>-<context>`, e.g. `security:postgres-password-ci`);
    do not merge them, and do not split one credential across identical entries.
11. Optional credentials. There is no `optional` field. Treat a credential as
    optional only on declared evidence (`optional: true` on a `secretKeyRef`,
    a guarded or defaulted read); say so in `scope` and add an assumption when
    the reading code was not checked. Otherwise treat it as required and record
    nothing about it.
12. Draft, validate and seal the envelope as Output location says (`validate.py discovery
    --run <run_id> security.json`, exit 0 = sealed); fix what it names in the draft and run
    it again until it passes. Then reply with the run id, the sealed path and a short prose
    summary: credential count by `kind`, how many declare a rotation mechanism, and the
    category's `status`.

## The credential rule

This skill records that a secret exists, what it is called, and where it is
read. It does not record what it is.

- **Never read a secret's value.** Not from a `.env` file, not from a
  Kubernetes manifest's `data:` or `stringData:` block, not from a committed
  config file, not from a fixture.
- **Never open a file under `~/.keys/`.** Not to check its format, not to
  confirm it exists.
- The `security` sub-schema declares no field a value could be written into,
  and a test enforces that. If you find yourself wanting one, the answer is an
  assumption, not a new field.
- A value that appears in the repository by accident is a finding about the
  repository — record the key and its location, add an assumption saying a
  literal-looking value is committed there, and do not reproduce it.

## Rules

- Read-only. Nothing is installed, built, started, or queried at runtime.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third: `build` (build/test only, including CI-only secrets) or `run`. It records which environment
  must contain the dependency, and it does **not** determine health.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding
  for a project this category does not apply to. A scan that could not complete
  is `failed`.
- No criticality, no blast radius, no monitoring-gap judgment, no test strategy.
  This layer reports facts.
