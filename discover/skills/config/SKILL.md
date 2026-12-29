---
name: config
description: Enumerate the configuration a system must be supplied with to run — environment variables, config files, flags, and remote config — with what reads each key, whether it is required, and what default it declares. Read-only. Use when documenting deployment requirements or planning test environments. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# config

Enumerate the configuration a system must be supplied with to run. Emits the
`discovery` contract with the `config` category populated.

**This skill never executes the project.** It reads the shared scan output and
the repository's own files; nothing is built, started, or queried at runtime.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/config.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/config.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> config.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Sequence: `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`

## Usage

    /discover:config [path] [--ref <branch>] [--run <id>]

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`. Never run the inventory script by path.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:config` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:config
    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. Use `python3` in place of `uv run --script` if `uv` is unavailable. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:config` prints, never in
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

Claim the draft with `runfiles.py draft [path] --run <run_id> config.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> config.json`: it seals a valid draft as
`config.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `config.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read `findings.env_refs` — each is a `{name, file, line}` triple; that is your
   primary evidence and the `file:line` goes straight into `evidence`. Skip `path_class: test` records
   (see `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`). Go struct-tag keys (`env:"X"`) carry `mechanism`.
2. Read every file under `files.env` for declared keys and their presence, and
   every config loader in the repository for keys the literal scan missed.
   The scan sees only literal names, so prefer a committed generated config
   reference (e.g. `config-reference.md`) as the main key source when one exists,
   and cite it as evidence. Also cover keys the scan cannot see, or record each
   gap as an assumption: DB-backed settings (a `system_settings` table or
   `SettingDef`-style registry: `mechanism` `remote`), dotted YAML-only keys
   (`file`), and dynamic-prefix patterns such as `TMI_SECRET_<KEY>` (one entry
   for the pattern, or an assumption if the concrete keys are unknowable).
   Drop `_test.go` and test-harness keys (`TEST_DB_*`) even where `path_class`
   did not tag them.
3. Set `id` to `config:<key-slug>` (by the `categories.md` rule; a link to a listed
   service or component uses its `ids.json` id) and `name` to the key's literal name (e.g.
   `DATABASE_URL`), and set `details.key` to that same literal name — the
   schema requires `details.key` and it is not implied by anything else you
   set.
4. Set `details.mechanism` from where the key is read: `env`, `file`, `flag`,
   `remote`, `constant`, or `unknown`.
5. Set `details.required` from whether the code fails without it — a lookup with
   no default is required, a `.get(name, default)` is not. Set it `null` when the
   repository does not say. `required` is boolean or null, so a key needed by
   only some components (e.g. workers) is `true` with those files in
   `consumed_by[]` and an assumption naming who needs it.
6. Record `details.default` only when the repository declares one literally.
7. Fill `details.consumed_by[]` from the files the key is read in.
8. Set `details.validated` true only when the repository declares a parse or
   validation step for the key.
9. Link `related_ids` to the `service:` or `network:` entry the key points at. Build each id by the rule in `categories.md` ("Ids").
10. `resilience` on a config entry: all four facts `null`, `on_path` from where the
    key is read.
11. If the scan's `coverage.skipped` is non-empty, record one assumption per
    skipped language, naming the language and what went unscanned.
12. Set `lifecycle` to `run` on every dependency — these are needed while the service runs.
13. Draft, validate and seal the envelope as Output location says (`validate.py discovery
    --run <run_id> config.json`, exit 0 = sealed); fix what it names in the draft and run it
    again until it passes. Then reply with the run id, the sealed path and a short prose
    summary: key count, how many are required, how many carry no declared default, and the
    category's `status`.

## Rules

- Read-only. Nothing is installed, built, started, or queried at runtime.
- Record a key's name, its location, and its declared default — never a value
  read from a `.env` file that is not a committed placeholder. If a `.env` file
  carries a real-looking value, record the key and add an assumption; do not
  copy the value.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third. It records which environment
  must contain the dependency, and it does **not** determine health.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding
  for a project this category does not apply to. A scan that could not complete
  is `failed`.
- No criticality, no blast radius, no monitoring-gap judgment, no test strategy.
  This layer reports facts.
