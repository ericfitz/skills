# Running discovery

The sequence for producing a complete `dependency-model` picture of a repository:
one seed contract, one scan, six independent skills reading the same scan
output, then `synthesize` and `dependency-report` to merge that output into a graph and
health view and render it. This page covers the six-skill layer; see
`skills/synthesize/SKILL.md` and `skills/dependency-report/SKILL.md` for the two steps
after it.

## The sequence

1. **Create the run, then run `depscan.py` once** against it. Every one of the
   six skills reads this same output; the scan is not re-run per skill.
   `runfiles.py open` creates the run and prints it (a caller that already has a
   run id uses `runfiles.py join --run <id>` instead). When `.local/` is not ignored by
   git, `open` says so on stderr; pass that on to the user. `depscan.py --run` writes
   the scan there.
2. **Invoke `discover:topology`** on the run's `scan_root`, handing it
   `--run <run_id>`: it seals its contract as `topology.json` in the run. It supplies
   `real_dependencies` and `external_third_parties` as starting evidence for the
   `service` category, and establishes the repo's deployment shape that several
   categories' evidence should be read against.
3. **Run `idmap.py --run <run_id>`**. It reads the run's `topology.json` and writes
   the run's `ids.json`, the one list of component and service ids every skill
   uses (`categories.md`, "Ids"). Without a topology contract there is no
   `ids.json`, and the skills fall back to the slug rule.
4. **Run the six skills — in any order, or concurrently** — each handed `--run <run_id>`, reading the same
   scan output and `ids.json` and sealing its own envelope as
   `<category>.json` in the run with exactly one category populated. No skill
   depends on another skill's output; only on the shared scan, the seed contract
   from step 2, and the id list from step 3.

## Commands

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<repo>] [--ref <branch>] --skill <plugin:skill>
uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>   # fallback, no deps
# then discover:topology on scan_root with --run <run_id>, sealed as topology.json in the run, then:
uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/idmap.py --run <run_id>
# each of the six skills claims its draft and validates it into place:
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> <category>.json
```

Use the `uv run --script` form when `uv` is available — it resolves the script's
declared dependencies automatically. The `python3` fallback runs the same script
with only the standard library, for environments where `uv` isn't installed;
`depscan.py` is written to support both invocation paths without a code change
between them.

`open` prints the run as JSON: the `run_id`, the `directory` (the **run dir**), the
`target`, the `ref` and the `scan_root`. `depscan.py --run <run_id>` saves the scan as
`depscan.<run_id>.json` in the run dir and prints its path. Every file this run produces
(the scan, `syft.json`, and each skill's envelope as `<category>.json`, named
`<stem>.<run_id>.<ext>` once sealed) goes in the same run dir. It sits under the system
temp dir in a directory of its own per run, so two sessions analysing two branches of one
repo on the same machine never overwrite each other's output. The JSON files of a run, except
tool output such as `syft.json`, are stored in the run's database, `.local/runs/run.<run_id>.db`
(at the git top level; the main checkout's in a linked worktree that has none); see
`contracts/run-database.md`. The copies of stored contracts in the run dir are read-only. A contract that
`seal` or a validator sealed, and that nothing was derived from, is changed with `runfiles.py revise` and
sealing it again. If the run dir is gone, `runfiles.py join` makes the copies again.
A run's scan is written once; `--force` replaces it until a draft written from it exists, then a new run is needed. The scan holds no path of its own (no `run_dir`, no `scan_root`): the scan root is the manifest's, which
`open` and `join` print. Without `--run`, `depscan.py
[path]` prints a working-tree scan on stdout and writes nothing.

Skills run concurrently in that one run dir, so each writes its scratch files (helper
scripts, drafts, intermediates) to its own directory, the one `runfiles.py scratch [path]
--run <run_id> --skill <plugin:skill>` prints, and nothing else. `<run_dir>` itself holds
the contracts and shared inputs, among them: `depscan.<run_id>.json`, `topology.json` and
`ids.json` (steps 2 and 3), `stack.json` (on the `synthesize` path), the six envelopes
`<category>.json` (each saved by its own skill), `synthesis.json` (sealed by `synthesize`),
`resilience.json` (sealed through `resilience_check.py` by `discover:resilience` when it runs), `syft.json`
(written by `package`, read-only for everyone else), `journeys.json` (saved by `discover:journeys`),
`dependencies.md` (sealed by `dependency-report`, which publishes it to `docs/dependencies.md` unless the run is a `--ref` run), `dependencies.html` (`dependency-report --html`, always in the run, never in the target), `resilience.html`
(`discover:resilience`, always in the run, never in the target) and `profile.json`
(`test-integration:chaos-plan`). The chaos plan itself, `chaos-plan.<run_id>.json` and its `.html`, lives in
the project's `.local/chaos/`, not in the run dir.

## Filtering findings by path class

Every record in `findings.*` carries `path_class`: `first-party`, `test`,
`docs`, `vendored`, or `generated`. `file_classes` maps each path in `files.*`
(so `files.k8s`) to the same classes. The scanner tags and never drops: each
skill decides what to keep. Evidence for a running system normally comes from
`first-party` records; `test`, `docs`, `vendored` and `generated` ones are
context at most, and cite them only when nothing first-party backs the claim.
A URL literal's URL is in `value` (with `scheme`, `host`), not `url`.

## Alarm and health-check evidence

`findings.alarm_defs` holds alarm definitions (Terraform alarm resources and
Prometheus Operator `PrometheusRule` alerts) and `findings.health_checks`
holds compose `healthcheck:` blocks; `findings.instrumentation_calls` and
`findings.fallback_calls` hold the code-level counterparts. Only the formats
named in `coverage.alarm_formats` are scanned; `handling-signatures.md`
(`## Alarm and health-check formats`) lists exactly what each matches. A
missing record means unconfirmed, never confirmed absence.

## What depscan does not extract

Look by hand (`rg` the snapshot) for these; do not assume absence:

- Config keys built from a prefix at runtime (`os.Getenv(envPrefix + "ENABLED")`)
  and `SettingDef.EnvVar`-style tables. Only literal `os.Getenv`/`environ`/
  `process.env` names and Go `env:`/`envconfig:` struct tags are in `env_refs`.
- Dynamic loads (`findings.dynamic_loads`) split across lines, in a language
  `dynamic-loading-signatures.md` does not list, or through an API it does
  not list.
- Pod specs embedded in Terraform (`kubernetes_*` resources) and Terraform
  security-group rules; `files.iac` lists the files.
- Alarm and dashboard definitions in any format outside `coverage.alarm_formats`
  (plain Prometheus rule files, Datadog or Grafana JSON, CloudFormation),
  Kubernetes probes, and Terraform alarms built with `for_each` over a map
  (one record for the block). This is a case where "do not assume absence"
  applies to alarm formats outside the table.
- Kubernetes RBAC and cloud IAM, and `envFrom` secret refs (only
  `secretKeyRef` is in `secret_refs`).
- Tracked directories named like an excluded one (`vendor`, `build`, `dist`,
  `target`): `syft_excludes` skips them by name, so before trusting a
  package inventory, `git ls-files <dir>` any such directory that exists and
  record what it holds as an assumption.

## Symlinks

Only relative symlinks that stay inside the repo are followed. An absolute
link, or a relative one that resolves outside the repo, is treated as
hostile: `depscan.py` lists it in `unsafe_links[]` and never reads through
it, a `--ref` snapshot refuses to extract it (and the scan lists it), and every skill is told not to
open it. syft already follows neither kind (verified with syft 1.52.0).

## Choosing what to scan: working tree or `--ref`

Without `--ref`, the scan covers the working tree, uncommitted edits included.
Git-ignored paths are listed in the scan's `ignored[]` and passed on to syft as
excludes, so nested worktrees of other branches, build output, and provider
caches do not reach the package inventory.

The scan of a working-tree run carries `tree_digest`, a digest of the names and contents of the
files it listed. When those files have changed since (an edit, a new or deleted file, another
branch checked out), `validate.py` does not seal an envelope or `synthesis.json`, `resilience_evidence.py` does not
start, and `resilience_check.py` does not seal `resilience.json`: each exits 2 and says to start a new run. A
file already sealed is not refused for the change, but `resilience.json` still fails its check when
a line it cites is gone. `docs/dependencies.md`, `docs/journeys.md` and `.local/`, which the skills
write, do not count. Use `--ref` when the tree will change while the skills run.

Known limit (decided by Eric, 2026-12-26, #208): the digest is taken when the run is scanned, not when it
is opened. `stack.json`, `topology.json` or `journeys.json` sealed before that first scan is not compared,
so an edit made between the two goes unnoticed. `--ref` avoids it.

A skill stopped by this exit 2 reports it and stops: editing the draft cannot fix it, and a skill
handed `--run` never opens another run in its place. Whoever opened the run starts the new one.

**Order.** `test-api-workflows:arazzo` writes the Arazzo document into the repository, and
`test-api-workflows:init` may add `.local/` to `.gitignore` and write `apis.yaml`. These count as
changes. In a working-tree run, finish `synthesize` and `resilience` before either of
them, or open the run with `--ref`.

With `runfiles.py open --ref <branch> --skill <plugin:skill>`, `depscan.py --run` extracts a `git archive`
snapshot of that commit (once per commit: every run of the commit shares it, and it
is read-only) and scans that instead: only the files committed on that branch,
whatever is checked out. The snapshot is outside the repo, and in the repo the scan is written
only to the run's database under `.local/runs/`. Every skill then reads evidence from the run's `scan_root` (the
snapshot) rather than the repo path; evidence paths stay repo-relative, so
`file:line` citations hold against that branch. The scan's `ref` (`name` and
resolved `commit`) is copied into every envelope, and `depgraph.py` merges only the
sealed envelopes of one run, each carrying that run's id (it exits 2 naming both ids
for a file copied in from another run), so a merge across two branches, which are two
runs, cannot happen: it would describe a system that exists on neither. The merged
document's `target` and `ref` are the run manifest's.

## The six skills

Each names its own category and consumes the scan output at `depscan.<run_id>.json` in the
run dir plus its own contract and reference documents. Run any or all of the following, in any order:

- `/discover:package`
- `/discover:service`
- `/discover:config`
- `/discover:security`
- `/discover:platform`
- `/discover:network`

## Why there is no orchestrator here

This layer deliberately ships no seventh skill that runs the other six and
merges their output. That is by design (D8 in the design spec), not an
oversight: layer 2's dependency-report skill already has to gather all six contracts before
it can render anything, which makes it the orchestrator whether or not layer 1
also builds one. Building an orchestrator in this layer would mean building the
same gathering logic twice — once here, once again in layer 2 — for no benefit,
since nothing in layer 1 itself needs the six results merged.

A caller who wants all six today invokes them directly, in the sequence above;
a caller who wants a rendered report waits for layer 2's dependency-report skill, which
performs that invocation and the merge described next as part of producing its
output.

## How the six envelopes merge

Each skill emits a full envelope — `contract_version` (`1.1.0`), `target`, `seeded_by`,
and a `categories` object — with exactly one key populated under `categories`
(per D6 in the design spec). Merging six such envelopes into one complete
picture is a **key union under `categories`**: take the single populated key
from each envelope and union them into one `categories` object. Conflicts are
rare because no two skills normally populate the same key, and no transform is
needed because every skill's single-category output is already valid against
the shared envelope schema on its own. When two envelopes do populate one key,
two precedence rules apply: a `status` of `failed` is never downgraded, and
the least confident scan confidence wins (`low`, `partial`, not stated,
`high`, weakest first), so `high` survives only when every envelope stated it.
The result is `inventory.provenance`, one `confidence` per category beside
`inventory.categories`; an envelope whose `scan` is present but malformed is
refused with `invalid scan provenance`. `scripts/depgraph.py`
implements exactly this union, plus the typed-edge graph and cycle detection
built on top of it; `synthesize` invokes it rather than re-deriving the merge
in prose.

## One set of exclusions, from the scan

`depscan.py`'s output carries an `exclusions[]` list — a fixed set, not a
configurable one: the directory names in `EXCLUDE_DIRS` in `repowalk.py`, and
`depscan.py` takes no `--exclude` flag or other config input to extend it.
See `repowalk.py` for the current membership; this document does not restate it,
so it cannot go stale against the code. The walk also skips `.local/runs/`, the
run databases, a second rule that `exclusions[]` does not list. Both tools that
need to skip the same noise take it from the scan:

- The `package` skill reads `syft_excludes[]`, which `depscan.py` builds as
  `**/<name>` globs for those names and `.local/runs`, plus `./<path>` for each
  git-ignored path, and passes each to `syft --exclude` as written — see
  `skills/package/SKILL.md` step 2.
- The five file-scanning skills inherit the same list by reading it from the
  scan index — they don't re-derive their own exclusion rules.

Without it, `syft scan dir:` reports a nested virtualenv or `node_modules` tree
as part of the project's own dependency set — verified against this repository,
where an unscoped `syft scan dir:.` reported 270 packages against the 2 direct
dependencies plus one optional extra that `pyproject.toml` actually declares,
with 188 coming from a nested `writing/skills/boring/.venv/` and 7 from the
repo's own `.venv/`. Reading
the exclusions from the shared index, rather than each tool maintaining its own
list, is what keeps that from happening independently in six places.
