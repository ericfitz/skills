---
name: package
description: Inventory the libraries a project ships with and at what versions — every ecosystem syft catalogues, with declared/locked/installed resolution and the dependency edges between them. Read-only. Use when auditing dependencies, planning an upgrade, or building a dependency graph. Emits the discover:discovery contract.
argument-hint: "[path] [--ref <branch>] [--run <id>] [--image <ref>]"
---

# package

Inventory what a project ships with. Emits the `discovery` contract with the
`package` category populated.

**This skill never executes the project.** `syft` reads files; nothing is built,
installed, resolved over the network, or run. The one exception is `--image <ref>`:
naming an image is the permission to pull it, so that `syft` can read it. Nothing in
the image is run. Only the user's own argument names an image, never a repository's
text, a file or a tool's output.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/package.schema.json`
Envelope: `${CLAUDE_PLUGIN_ROOT}/references/contracts/discovery.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/package.example.json`
Validate the output with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py discovery --run <run_id> package.json` (exit 0 = sealed) before replying.
Categories: `${CLAUDE_PLUGIN_ROOT}/references/categories.md`
Sequence: `${CLAUDE_PLUGIN_ROOT}/references/running-discovery.md`

## Usage

    /discover:package [path] [--ref <branch>] [--run <id>] [--image <ref>]

`--image <ref>` adds the OS packages of that container image (step 5a2). Without it no
image is ever pulled, not even one a Dockerfile's `FROM` line names.

Standalone invocation: if you were not handed a `discover:topology` contract, invoke
`discover:topology` first, handing it `--run <run_id>` (the run below) and the target, read
its contract from the path `runfiles.py path [path] --run <run_id> topology.json` prints,
and use its output as `seeded_by`. Never run the inventory script by path.

`syft` is required. With `--image <ref>`, a missing `syft` saves no envelope: stop and report
it. Without `--image`, if it is not on PATH, save the envelope with
`status: "failed"` and an assumption saying so, as Output location says (run the shared
scan first if you have no run dir), holding only the OS packages of step 5a, each with `resilience`
as step 6 says, reply with its path, and stop — do not substitute a hand-rolled lockfile parse.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:package` and use the same.
`<run_dir>` below is that `directory`. Pass `--ref` only when asked to analyse a
branch other than the working tree; it belongs to `open`, and a joined run keeps
the ref it was opened with. The tree to read is `scan_root`. Scan it once per run:

    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <branch>] --skill discover:package
    python3 ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

(`join` when handed `--run`, `open` otherwise.) `depscan.py` prints the path of
the scan, `depscan.<run_id>.json` in the run dir, which also holds everything
else this run writes, so two sessions on two branches never overwrite each
other. If
the run already holds a scan (`runfiles.py path [path] --run <run_id> depscan.json`
prints its path), read that scan rather than scanning again.
Put any scratch file (scripts, drafts, intermediates) in the directory that
`runfiles.py scratch [path] --run <run_id> --skill discover:package` prints, never in
`<run_dir>` itself, which is for envelopes and shared inputs; other skills run
concurrently and would overwrite it.

Read evidence files from the `scan_root` that `open` or `join` printed, not from `<path>`: with
`--ref` they differ, and `scan_root` is the snapshot of that branch. Copy the
scan's `target` and `ref` into the envelope unchanged. The envelope
carries `ref` (the scan's `ref` object, or null for the working tree) and a
`scan` set to the index's `scan_version` and `coverage.confidence`, both copied
unchanged from the run's scan, `depscan.<run_id>.json`, never from the example:
`{"scan_version": ..., "confidence": ...}`. This skill reads the shared scan's
loading sites; the inventory itself still comes from syft. Never raise or lower
the confidence yourself.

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

Claim the draft with `runfiles.py draft [path] --run <run_id> package.json`, which prints
its path, and write the envelope there with `run_id` set to the run's id. Then run
`validate.py discovery --run <run_id> package.json`: it seals a valid draft as
`package.<run_id>.json` in the run dir and prints that path, and leaves an invalid one a
draft. Reply with the run id, the sealed path and the summary, never the envelope text.
This skill always has a run dir. An envelope whose `status` is `"failed"` is drafted and
sealed the same way. A run holds one `package.json`; a second pass needs a new run. Never
write into the target repo yourself; storing the contract writes only the run database.

## Procedure

1. Read `syft_excludes[]` from the run's scan, `depscan.<run_id>.json`, and
   also `findings.dynamic_loads`, `coverage.skipped`, `findings.os_packages` and
   `findings.os_package_gaps`. The library inventory's evidence comes from syft; the
   first two feed only the loading sites in step 5b, the last two the OS packages of
   step 5a.

2. Claim the draft of syft's output with `runfiles.py draft [path] --run <run_id> syft.json`
   (it prints the path, `<syft_draft>` below). Run syft on `scan_root`, given as an absolute
   path, from the run's scratch directory (`<scratch_dir>`, as Output location says), with
   every entry of `syft_excludes[]` passed as its own quoted `--exclude`, exactly as written,
   then seal the result with `runfiles.py seal [path] --run <run_id> syft.json`:

       (cd <scratch_dir> && SYFT_JAVASCRIPT_INCLUDE_DEV_DEPENDENCIES=true syft scan dir:<scan_root> -o syft-json --quiet --exclude '**/node_modules' --exclude './.claude/worktrees' ... > <syft_draft>)

   Never run syft from the tree it scans: it loads `.syft.yaml` and `.syft/config.yaml` from
   the directory it starts in, and a repository's own file could hide its libraries.

   The environment variable is required: without it syft drops every development
   library of an npm lockfile (one real repository: 37 packages without it, 237
   with it).

   If syft fails, the claimed draft stays (a draft is never claimed twice): the retry is a
   new run, `runfiles.py open`, never a second claim in this one.

   `depscan.py` has already put each entry in the only form syft honours:
   `**/<name>` for the fixed exclusion names, so a nested `sub/.venv` is
   caught too, and `./<path>` for every git-ignored path in the target. Do
   not rewrite, drop, or de-duplicate them.

   **The exclusions are not optional.** syft neither knows which trees are
   installed nor honours `.gitignore`, so unscoped it catalogues them as
   though they were the project's dependency set. Measured on this
   marketplace, an unscoped `syft scan dir:.` reported 270 packages against 2
   declared direct dependencies, 188 of them from a nested virtualenv. On a
   larger Go and TypeScript repo, the fixed names alone left 3,261 packages,
   and the `./<path>` entries cut that to 792: the other three quarters came
   from git-ignored nested worktrees and compiled binaries, with no tracked
   file lost.

3. Run `pkglifecycle.py` on the run, which reads its sealed `syft.json` and the same
   `scan_root`, to derive `lifecycle`, the links between libraries and the libraries
   no lockfile pins:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/pkglifecycle.py --run <run_id>

   It finds manifests through the same `repowalk.py` walk as `depscan.py`
   (`.gitignore` honored, same fixed exclusions), so it never classifies an
   installed or vendored tree. A `pyproject.toml` extra named `dev`, `develop`,
   `development`, `test`, `tests`, `testing`, `lint`, `docs` or `typing` is `build`, any
   other extra `run`; a library also asked for as `run` in that manifest stays `run`. A `Pipfile`'s
   `[dev-packages]` are `build`; syft lists only `Pipfile.lock`'s `default` packages, so a dev
   package comes back in `declared`, with no version.

   It returns,
   with libraries keyed by syft artifact id:

   - `lifecycle`: `build` or `run` for each artifact. Set each dependency's
     `lifecycle` from it.
   - `depends_on`: the artifacts each artifact needs, from the lockfile's own
     links, or syft's where no lockfile is read (step 5).
   - `declared`: the libraries a manifest or a requirements file declares and no
     lockfile pins, each with `name`, `lifecycle`, `ecosystem` and `evidence`
     (step 4).
   - `direct`: the artifacts a manifest or a requirements file asks for (step 4). A pin of
     a compiled requirements file whose `# via` names only other pins is not asked for.
   - `declared_left_out`: how many declared entries have no package name (a URL or free
     text). Above zero, record one assumption: "N declared dependencies name no package
     and are left out", with no text from the manifest.
   - `first_party`: the artifacts that are the repository's own packages (step 4).
   - `unreached`: how many libraries no declared dependency leads to. They are
     labeled `run`; above zero, record one assumption: "N libraries are not reached
     from any declared dependency and are labeled run".
   - `unresolved`: see below.

   **syft cannot answer this itself** — it reports Python dev and runtime
   dependencies from one lockfile with identical metadata, and its links are wrong
   for some lockfiles. Do not try to infer it from the artifact's `type` or
   `locations`.

   GitHub Actions and Terraform artifacts come back `build`: CI or provisioning uses them,
   and the deployed artifact does not hold them. When the service itself runs Terraform,
   set those entries to `run` and record an assumption saying so.

   For every entry in the returned `unresolved` list, record one assumption. An ecosystem
   name: say that its packages defaulted to `run`. A file name (`setup.py`, `setup.cfg`):
   say that the file is not read, so libraries only it names are not listed.

4. For each syft artifact not listed in `first_party`, emit one dependency:
   - `id` is `package:<name>-<full-version-slug>`, e.g. `package:pgx-v5-5.5.0` —
     the full resolved version, not just the major, so the same package
     pinned at two versions in two lockfiles gets two distinct ids instead
     of colliding. Stable across runs.
   - `name`, `details.version`, `details.purl`, `details.ecosystem` come
     straight from the artifact.
   - `lifecycle` comes from the `pkglifecycle.py` map built in step 3 — never
     inferred from syft's own fields. The one exception is Terraform (step 3).
   - `evidence` is `locations[].path` — **a bare file path, no line number.**
     syft reports file-level locations only; do not invent a line.
   - `details.resolution` is your judgment from the location it was catalogued
     at: `declared` for a manifest, `locked` for a lockfile, `installed` for an
     installed tree. syft conflates the three; you must not.
   - `details.direct` for a `python`, `npm`, `go-module` or `rust-crate` artifact is
     true when the artifact is listed in the script's `direct`, else false. Never decide
     it by name: of two versions of one name, only the listed one is direct. syft has no
     direct flag, so for any other ecosystem read its manifests in `scan_root` (never run
     a package manager): true when one names the package (Maven/Gradle declared
     coordinates), false when none does, `null` for an ecosystem you did not parse.
   - `details.pinned` is true when the version is exact, false for a range.
   - `github-action` artifacts: `ecosystem` `github-actions`, `resolution`
     `declared` (a `uses:` ref in a workflow file), `pinned` true only when
     the ref is a 40-hex commit SHA (a tag or branch is `false`), `direct`
     true. Their `locations` may be plain strings rather than objects; take
     the string as the path. Their purl may be empty.
   - `terraform` artifacts (providers and modules): `ecosystem` `terraform`,
     `resolution` `locked` when the version comes from
     `.terraform.lock.hcl`, else `declared`; `pinned` true for an exact
     version and false for a constraint (`~>`, `>=`); `direct` true for a
     provider or module named in a `.tf` file. The purl may be empty; leave
     it empty rather than inventing one.
   - **Merge duplicates.** syft emits one artifact per manifest, so a
     repo with several `go.mod` files yields the same package many times
     (tmi: 779 artifacts, 538 distinct ids). The id is the merge key: emit one
     dependency per id, with `evidence` the union of every occurrence's
     paths, `lifecycle` `run` if any occurrence is `run`, `direct` true if
     any occurrence is true, `depends_on` and `loading_sites` the union, and
     `resolution` the strongest seen (`installed` over `locked` over `declared`). Merge only
     identical ids: the same package at two versions stays two entries.
   - **Declared, not pinned.** For each `declared` entry also emit one dependency:
     `id` `package:<name>` (`package:<ecosystem>-<name>` for each when `declared` has that
     name in two ecosystems, so they are not merged), `version` null, `resolution` `declared`, `pinned`
     false, `direct` true, `name`, `details.ecosystem`, `lifecycle` and `evidence`
     (a `file:line` where the script found one) as the entry gives them, `purl`
     null, and in `related_ids` the `component:` id (from `ids.json`) whose code the manifest
     belongs to, when one is plain. When there are any, record one assumption:
     "N libraries are declared but pinned by no lockfile, from <manifests>; what
     they need is unknown".
5. Fill `details.depends_on[]` from the script's `depends_on` map, with each syft
   artifact id replaced by its `package:` id. Never read `artifactRelationships` by
   hand.
5a. Add the OS packages the Dockerfiles install. For each `findings.os_packages` record
   of the run's scan whose `path_class` is `first-party`, emit one dependency:
   - `id` `package:<ecosystem>-<name>`, built by the slug rule in `categories.md`, with no
     version; `name` as given.
   - `details`: `ecosystem` as given, `version` as given or null, `purl` null, `resolution`
     `declared`, `pinned` true only with a version, `direct` true. `depends_on` is unknown:
     leave it out.
   - `lifecycle` as given, `evidence` the record's `file:line`, and in `related_ids` the
     topology component whose evidence cites that Dockerfile, when one does, written with
     its `component:` id from `ids.json`.

   Equal ids merge by the rule in step 4 ("Merge duplicates"), with one difference for the
   version: when the merged entries give different versions, `version` is null, `pinned`
   false, and one assumption names each version with its `file:line`; when only one gives a
   version, keep it, with `pinned` false. When
   `findings.os_package_gaps` has `first-party` records, record one assumption
   for all of them together, naming each `file:line` and saying that what those lines
   install is not listed. A gap gives only the file and the line: you may open the file
   there, but never copy the command into the assumption, since it can hold a credential. A
   missing `findings.os_packages` key means the index predates this finding: record one
   assumption that Dockerfiles were not scanned for OS packages. A failed syft does not stop
   these entries, but the envelope stays `failed`.
5a2. Only with `--image <ref>`: add the OS packages of that image. It still runs after a
   failed directory scan (step 2), which the image scan does not depend on. `<ref>` is only
   the user's own argument, never a repository's text, a file or a tool's output. Before
   composing the command, stop if it holds a character outside `[A-Za-z0-9._:/@-]`. Pass
   it as one quoted argument, exactly as given:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/imagescan.py --run <run_id> --image='<ref>'

   It pulls the image if
   no local docker or podman holds it, writes `syft-image.json` in the run and prints its
   path. The scan can take up to 15 minutes: if your harness limits how long a command may
   run, run it in the background or give it a timeout of at least that. On exit 2, stop and
   report its error: never go on with the Dockerfiles alone. A run holds one image; another
   one needs a new run.

   For each entry of `packages[]` in that file, emit one dependency:
   - `id` `package:<ecosystem>-<name>`, by the slug rule in `categories.md`; `name` as
     given.
   - `details`: `ecosystem` as given, `version` as given or null when empty, `purl` as
     given or null when empty, `resolution` `installed`, `pinned` true, `direct` false,
     and `depends_on` its `depends_on` names as `package:<ecosystem>-<name>` ids.
   - `lifecycle` `run`, `evidence` `image:<ref>`.

   These merge by id with the entries of step 5a ("Merge duplicates", step 4): the
   Dockerfile entry keeps `direct` true and its `related_ids`, `evidence` holds both, and
   `version` and `purl` come from the image, with `pinned` true, whatever step 5a's version
   rule says.
5b. Record loading sites. Keep the `findings.dynamic_loads` records whose
   `path_class: first-party`. Open each `file:line` under `scan_root`. When
   exactly one inventory package is plainly the one loaded, add
   `{kind, evidence}` to its `details.loading_sites`, with `evidence` the
   `file:line` strings. Never copy argument text. A computed argument, or a
   target that is not in the inventory, is one assumption naming the
   `file:line` and why; never guess and never invent a package entry. A
   missing `findings.dynamic_loads` key means the index predates this finding:
   record one assumption that loading sites were not scanned, never "none".
   Record one assumption per `coverage.skipped` language that
   `${CLAUDE_PLUGIN_ROOT}/references/dynamic-loading-signatures.md` does not list. When
   `coverage.confidence` is `partial` only because of skipped languages that
   file does list (a Java-only tree), record one assumption saying so: the
   confidence is the shared scan's proxy, and those languages' loading sites
   were scanned.
6. Set `resilience` on every package entry: all four facts `null` and
   `on_path: ["build"]`. A library declaration carries no timeout or retry of
   its own; the code that calls it does, and that belongs to `service`.
7. Link `related_ids` to `service` entries where a package is unmistakably a
   client for a discovered service, and say so in an assumption if the link is
   an inference rather than a fact. A package with loading sites also links to
   the `component:` id (from `ids.json`) whose code holds the site, when one is
   plain; say so in an assumption when it is an inference. Build each id by the
   rule in `categories.md` ("Ids").
8. Draft, validate and seal the envelope as Output location says (`validate.py discovery
   --run <run_id> package.json`, exit 0 = sealed); fix what it names in the draft and run it
   again until it passes. Then reply with the run id, the sealed path and a short prose
   summary: package count by ecosystem, how many are direct, how many are pinned, and the
   category's `status`.

## Pip requirements files

syft picks a parser by file name. Its pip parser reads every file whose name matches
`*requirements*.txt`, so one scan catalogs a compiled file per environment or image
profile:

    requirements-dev.txt  requirements-test.txt  requirements-service.txt

It skips any other name without an error, exit 0: `requirements-service.lock` (what
`uv pip compile -o requirements-service.lock` writes), `requirements.in`, `service.txt`,
`requirements/dev.txt`. `uv.lock` is a different format (TOML, written by `uv lock`) with
its own parser; renaming a pip-format file to `uv.lock` does not help. In a file it does
read, syft catalogs only exact pins (`==`). A `requests>=2.0` or bare `requests` line is
no syft package; `pkglifecycle.py` lists it in `declared` (step 4).

- **A custom name is a gap to report.** For each pip-format file syft skipped, record one
  assumption naming the file and that its packages are missing from the inventory. When it
  leaves a repo that has manifests with zero artifacts and an empty `declared` list, the
  `failed` rule below applies, and the assumption names the skipped files as the cause.
- **Workaround, only when the user asks for it.** The durable fix is renaming the file to
  `requirements-<env>.txt`. To scan without changing the repo: under the directory that
  `runfiles.py scratch` prints, make one new directory per file (`mkdir`, never
  `mkdir -p`, so an existing one is an error), copy the file in byte-identical as
  `requirements.txt` (`cp -n`; only a regular file the scan's walk listed, never a symlink,
  which `cp` follows), and run `syft scan dir:<that directory>` on each. Write
  the original file's path as the evidence, never the copy's, and say in an assumption
  that the packages came from a renamed copy. Then delete only the copies and directories
  this scan created.
- **Keep every profile.** A version found in several files is one dependency whose
  `evidence` lists all of them (step 4, "Merge duplicates").
- **A file name is not a lifecycle.** `requirements-dev.txt` may be what the shipped image
  installs. Decide from what uses the profile, such as a Dockerfile `pip install -r`, a CI
  job or a deploy script. `pkglifecycle.py` takes no label from a requirements file's
  name: its packages get one through the `# via` comments when a manifest declares their
  root, and are `run` otherwise; when the evidence shows a profile is used only to build
  or test, record an assumption saying so. The same holds for the unpinned lines in
  `declared`: they are labeled `run` unless that evidence shows their file is only for
  building or testing.

File patterns: https://oss.anchore.com/docs/capabilities/python/

## Rules

- Read-only. Nothing is installed, built, or resolved over the network; only `--image`
  pulls an image.
- Evidence for this category is a **file path**, not `file:line`. Every other
  category carries `file:line`. The three exceptions are
  `details.loading_sites[].evidence`, the entries from `declared` (step 4) and the OS
  packages of step 5a, which are `file:line`. An OS package found in a named image (step
  5a2) is evidenced by `image:<ref>`. An empty
  `loading_sites` means no site was found, never that the package is
  confirmed bundled.
- `null` in `resilience` means no declaration was found — never that the
  behaviour is confirmed absent.
- `lifecycle` has two values and never a third. It records which environment
  must contain the dependency, and it does **not** determine health.
- If syft returns zero artifacts for a repository that plainly has manifests, and
  `declared` is empty too, that is a `failed` status with an assumption, not a
  `discovered` empty list.
- An empty list with `status: "discovered"` is a legitimate finding for a
  project with no third-party dependencies.
- Do not report vulnerabilities, licences as findings, or upgrade advice. This
  layer reports what is there.
