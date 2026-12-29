# Bump Adapter Contracts

This document defines the JSON shapes that all bump adapters emit. Every adapter verb returns one of these shapes as a JSON value to stdout.

## Adapter Output Rule

All adapters follow this strict contract:
- **Exactly one JSON value per invocation** — the shape specified in the verb table below (a dict, array, or the exact empty-contract shapes for `none` adapters)
- **Warnings to stderr + `warnings` field** — adapter-specific warnings go to stderr; a tool that ran and failed raises `RuntimeError` and malformed input or an unknown verb raises `ValueError`; `bump.py` exits 1 on either. Some verbs (notably `cache-clear`) return a dict with a `warnings` field for structured output
- **Never mix formats** — always emit valid JSON for the specific verb, never mix JSON with warnings or multiple values

The CLI (`bump.py`) parses the result via `contracts.dump()` (JSON with sorted keys) and ensures all fields serialize correctly. Parsers like the orchestrator and skill read only the exact shape for the requested verb; extra fields are preserved but optional.

---

## Data Classes

### UpdateRecord

Represents a dependency update opportunity.

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `name` | string | yes | Package name (e.g., "requests", "lodash", "github.com/foo/bar") |
| `current` | string | yes | Currently installed/locked version |
| `latest` | string | yes | Latest available version |
| `wanted` | string | yes | Desired version to upgrade to (often same as `latest`) |
| `bump` | string | yes | Semver bump class: "major", "minor", "patch", or "none" (from `classify_bump`); "unknown" on a record `categorize` synthesized from an advisory with no known current version |
| `kind` | string | yes | Dependency kind: "direct", "transitive", or other ecosystem-specific value |
| `location` | string | yes | File where the dependency is declared or locked, repo-relative POSIX (e.g., "uv.lock", "go.mod", "package.json", "writing/skills/boring/uv.lock"). Python/uv: the owning project's `uv.lock` |
| `pinned` | boolean | no | (default: false) Whether the package is pinned and cannot be upgraded |
| `ecosystem` | string | no | (default: "") Ecosystem name for context (e.g., "python", "go", "node") |
| `meta` | dict | no | (default: {}) Ecosystem-specific metadata (e.g., `{"dependencyType": "dev"}` for Node) |

For Python/uv, `outdated` reads each project's lockfile, so `location` is that project's `uv.lock` and `kind` is `"direct"` for a package at depth 1 of `uv tree` (a package seen at several depths takes its shallowest) and `"transitive"` below it.

For Node, `location` is the workspace manifest that actually declares the package (e.g.
`packages/viewer/package.json`), `kind` is `"transitive"` for anything no manifest declares, and
Go records may carry `meta.renamedTo` (the module path the latest version's `go.mod` declares, when it differs from `name`) and `meta.lastVersionWithPath` (the highest version above `current` whose `go.mod` still declares `name`, or `""`); both are absent when the lookup finds no rename or fails. Categorize routes a record with `meta.renamedTo` to `needsPlan`.

`meta` additionally carries `declaredRange` (the specifier as written, e.g. `"^0.184.0"`) and
`dependent` (the workspace npm attributed the entry to). `declaredRange` is what lets `apply`
tell an in-range target from one that needs the manifest widened.

**Example UpdateRecord (JSON):**
```json
{
  "bump": "minor",
  "current": "2.28.0",
  "ecosystem": "python",
  "kind": "direct",
  "latest": "2.31.0",
  "location": "uv.lock",
  "meta": {},
  "name": "requests",
  "pinned": false,
  "wanted": "2.31.0"
}
```

### Advisory

Represents a security vulnerability found by audit tools.

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `package` | string | yes | Package name affected by the vulnerability |
| `ecosystem` | string | yes | Ecosystem name (e.g., "python", "go", "node") |
| `severity` | string | yes | Severity level (often "CRITICAL", "HIGH", "MEDIUM", "LOW", or empty if unknown) |
| `current` | string | yes | Currently installed version (may be empty if unknown) |
| `fixed` | string | yes | The version that fixes it; empty when the source names none (see `meta.fixNote`) |
| `ids` | list | no | (default: []) List of CVE/advisory IDs (e.g., ["CVE-2024-1234", "GHSA-xxxx-yyyy-zzzz"]) |
| `summary` | string | no | (default: "") Human-readable description of the vulnerability |
| `source` | string | no | (default: "") Source of the advisory (e.g., "pip-audit", "govulncheck", "dependabot", "audit") |
| `location` | string | no | (default: "") Manifest or lockfile the advisory was found in, relative to the repo root (Python/uv audit: the project's `uv.lock`, e.g. `writing/skills/boring/uv.lock`; Dependabot: the alert's `manifest_path`). A path whose directory no detected project covers marks a separate project the run does not cover |
| `meta` | dict | no | (default: {}) Adapter notes, all keys optional. `needsPlan` (string, Go): the advisory cannot be resolved by applying a version, and the value is the reason (standard library and toolchain findings). `fixNote` (string, Node npm and Python): what is known about a fix when `fixed` is empty, such as `fix available; npm audit does not name the version` or `pip-audit lists no fix at or above <current>; highest listed fix <version>`. `level` (string, Go): `symbol`, `package` or `module`, the highest level at which govulncheck reported the module. `fixVia` (string, Node npm): `name@version` of the direct dependency npm proposes to change to resolve the advisory, which can be a downgrade. `categorize` reads `needsPlan` and `fixNote`; `level` and `fixVia` travel in the item's `advisory` for the report. When advisories merge, the first advisory's value is kept for a key set more than once. Advisories for one package merge apart in three groups (plain fixed first, then `needsPlan` ones with a fix, then those with no fix), and `fixNote` is kept only where `fixed` is empty |

**Example Advisory (JSON):**
```json
{
  "current": "0.2.8",
  "ecosystem": "python",
  "fixed": "0.3.0",
  "ids": ["CVE-2024-1234"],
  "package": "jinja2",
  "severity": "HIGH",
  "source": "pip-audit",
  "summary": "Cross-site scripting (XSS) vulnerability in template rendering"
}
```

### Context

Represents a collection of issues or pull requests in the code-host or issue-tracker.

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `issues` | list | no | (default: []) List of issue dicts from the tracker; each has `id`, `title`, `url`, `labels` |
| `pullRequests` | list | no | (default: []) List of PR dicts from the code host; each has `id`, `title`, `head`, `url` |

**Example Context (JSON):**
```json
{
  "issues": [
    {
      "id": "#42",
      "labels": ["dependencies", "bug"],
      "title": "Upgrade requests to 2.31.0",
      "url": "https://github.com/org/repo/issues/42"
    }
  ],
  "pullRequests": [
    {
      "head": "bump/requests-2.31.0",
      "id": "#137",
      "title": "chore: bump requests to 2.31.0",
      "url": "https://github.com/org/repo/pull/137"
    }
  ]
}
```

### Projects

An independently locked unit of a repository: `{"dir": <repo-relative POSIX dir, "." for the root>, "members": [<dirs whose manifests belong to it>]}`. Each ecosystem's `detect` reports its own list (`projects`), and `categorize` takes their union, merged by `dir`, as the optional payload key `projects` (default `[{"dir": ".", "members": ["."]}]`). A location belongs to the project whose `dir` equals its parent directory, else whose `members` list it; an advisory with no such project is "a separate project this run does not cover" and goes to Needs Plan.

### Categories

Represents the outcome of the categorization pass: buckets for security fixes, safe updates, updates needing a plan, and skipped updates. Every item is an UpdateRecord plus `reason`, `advisory` (or null) and `project` (the owning project's `dir`, which the skill groups `apply`/`validate` on).

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `securityFixes` | list | no | (default: []) List of UpdateRecord objects addressing known vulnerabilities |
| `safe` | list | no | (default: []) List of UpdateRecord objects classified as safe (patch/minor from stable source) |
| `needsPlan` | list | no | (default: []) List of UpdateRecord objects requiring review (major bump, transitive, etc.) |
| `skipped` | list | no | (default: []) List of UpdateRecord objects that cannot or should not be updated; a replaced module is Skipped without its advisory, which goes to `needsPlan` as a replaced module |

**Example Categories (JSON):**
```json
{
  "needsPlan": [
    {
      "bump": "major",
      "current": "1.5.0",
      "ecosystem": "node",
      "kind": "direct",
      "latest": "2.0.0",
      "location": "package.json",
      "meta": {"dependencyType": ""},
      "name": "webpack",
      "pinned": false,
      "wanted": "2.0.0"
    }
  ],
  "safe": [
    {
      "bump": "patch",
      "current": "3.9.1",
      "ecosystem": "node",
      "kind": "direct",
      "latest": "3.9.2",
      "location": "package.json",
      "meta": {"dependencyType": "dev"},
      "name": "eslint",
      "pinned": false,
      "wanted": "3.9.2"
    }
  ],
  "securityFixes": [],
  "skipped": []
}
```

---

## Verb → Output-Shape Mappings

Each axis (ecosystem, codeHost, issueTracker) supports a specific set of verbs. Below is the authoritative table from the implementation.

### Ecosystem Axis (`ecosystems/<name>.py`)

Adapters: `python`, `go`, `node`, or `none` (special case).

| Verb | Return Shape | Notes |
|------|--------------|-------|
| `detect` | dict | Detects if the ecosystem is present. When `present: true`, includes `ecosystem`, `packageManager` (string, may be empty for Go) and `projects` (see Projects: Python/uv one per tracked `uv.lock`, Python/pip, Go and Node the root; Go and Node list their workspace directories as `members`). When `present: false`, returns only `{"present": false, "ecosystem": "<name>"}` (packageManager omitted). Optional `workspace` field for Go (indicates go.work). For `none`: `{"present": false}` |
| `cache-clear` | dict | `{"warnings": []}` — clears package manager cache (no-op for some managers like Go) |
| `outdated` | list | `[UpdateRecord, ...]` — list of available updates; empty if no updates or if ecosystem not detected. Python/uv: runs `uv tree --outdated --frozen --all-groups` in every project and parses its text output (uv 0.13 marks `--format json` experimental). It reads the lockfile and the index, never an environment, so it needs no venv, cannot be fooled by the PEP 723 ephemeral env or a venv that drifted from the lock, and never rewrites `uv.lock`. A failing `uv tree` is warned on stderr and yields no records for that project only. For every ecosystem, a missing package manager (Node) or a tool that exits non-zero with no output (`npm`/`pnpm outdated`, `go list -mod=readonly -m -u all`, `pip list --outdated`) returns `[]` with a `warning: ` line on stderr; a non-zero exit with output is parsed (npm and pnpm exit 1 when updates exist) |
| `audit` | list | `[Advisory, ...]` — list of security vulnerabilities; empty if no vulns were found, or if the tool is not installed (a `warning: <tool> not found; <ecosystem> audit skipped` line on stderr says so, for example `warning: govulncheck not found; go audit skipped`). A tool that ran and failed is never empty: `bump.py` exits 1. Python/uv audits every project's **lockfile**, not the installed environment, and sets each advisory's `location` to that project's `uv.lock`: it exports `uv.lock` to a throwaway PEP 751 `pylock.toml` and runs `pip-audit --locked` on that. Environment mode cannot be trusted here — pip enumerates nothing inside a uv-created venv, so pip-audit scans an empty set and reports success. A project with no current `uv.lock` is an error (`uv export failed in <project> (exit N): <tail>`; `--frozen` never re-resolves to audit), as is unusable `pip-audit` output on either the uv path or the direct path (`pip-audit failed in <project> (exit N): <reason>: <tail>`; a report whose `dependencies` or `vulns` is not a list of objects is rejected the same way). Every uv project is tried before the failures are raised together. pip-audit's `fixed` is the lowest fix at or above the installed version, else `""` with `meta.fixNote` when every listed fix is below it. Go reports govulncheck `finding` records only (an `osv` entry alone yields nothing; it supplies the summary and severity), one advisory per module and advisory id with `current`, `fixed` and `meta.level`; a govulncheck that exits non-zero with no findings, prints a finding without a module or a non-string field, prints a value that is not an object, prints no `config`, `progress`, `osv` or `finding` message (including no output at exit 0), or ends in a truncated stream is an error: `bump.py` exits 1 with a JSON error on stderr (`govulncheck failed with no findings (exit N): <tail>`, or `govulncheck output is unusable (<reason>) (exit N): <tail>`), the tail with URL credentials masked. A govulncheck that exits non-zero after reporting findings returns them with a `warning: govulncheck reported N finding(s); the scan may be incomplete (exit N): <tail>` line on stderr, the `: <tail>` left out when it printed no error text. A pip-audit dependency it could not audit (`skip_reason`) is not an error: it prints `warning: pip-audit skipped <name>: <reason>` and yields no advisory (above 3, one `warning: pip-audit skipped N dependencies (first 3: a, b, c)` line instead). Node: an `npm audit` or `pnpm audit` that printed nothing, an error object, or an error object beside no vulnerabilities is an error (`<mgr> audit failed: <reason> (exit N): <tail>`, the tool's own error text masked). Node/npm reads `package-lock.json` for `current` and leaves it `""` when the lockfile is missing or unreadable. Never commit the exported `pylock.toml`: uv treats it as an output only, and given one in place of `uv.lock` it silently re-resolves from `pyproject.toml`. |
| `apply` | dict | `{"applied": [spec, ...], "filesModified": [path, ...]}` on success. Takes `--project DIR` (default `.`; repo-relative): Python/uv runs `uv lock` and `uv sync` with `--project DIR` and reports `filesModified` repo-relative (e.g. `writing/skills/boring/uv.lock`); a `DIR` that `detect` did not list is a `ValueError`, and Go/Node accept only `.`. `filesModified` is verified against `git status` and lists only files that actually changed. Python/uv: when `filesModified` is empty (the lockfile already held every target) `applied` is `[]` too, so a commit message built from `applied` never claims a bump that did not happen. On any underlying package-manager command failing, returns `{"applied": [], "filesModified": [path, ...], "error": "<failed command>: <output tail>"}`, where an `error` result's `filesModified` lists the files the failed batch left changed (git-verified, from the same candidates a success would use; Go adds `vendor/` for a vendored module, and in a workspace `go.work`, `go.work.sum` and the `go.mod` and `go.sum` of each member inside the repository; a member outside it is not a candidate), so a caller can reset exactly those. If git itself cannot report the changed files (`git status` fails inside a repository), `apply` raises `RuntimeError` and `bump.py` exits 1: the working tree may already hold the package manager's edits, and the message names the candidate files and, when a step had failed, that step's error. Go also adds `"renamed": [{"required": "<path in go.mod>", "declared": "<path the module declares>"}]` when `go get` failed with `module declares its path as ... but was required as ...`. The working tree may hold partial changes from earlier commands in the batch; callers must treat `error` as "nothing durably applied" and revert those files before retrying. Pass fully-qualified specs (`name@X.Y.Z`); a bare name still works but only permits a within-range move. Node honors the version: a declared dependency whose target is provably outside its range is installed into its own workspace so the manifest range widens, while bare names, transitive packages and unrecognized range forms stay on `update` and touch only the lockfile (with pnpm, transitive names get their own `update` call, because pnpm 10 does not move them when one call also names a declared package). Every adapter then reads the result back and returns `"notApplied": [{"spec", "installed": [version, ...], "reason"}]` beside `applied`: a spec with a version target is `applied` only when that version was reached (landed or exceeded; Node uses the release line, below), and otherwise is in `notApplied` with reason `below target`, `not installed`, or `installed versions unreadable` (Go also has `replaced`: a `replace` directive, whose path or version is in `installed`, overrides the module, so the target cannot take effect). A spec with no version target (a bare name, a Go non-semver query such as `m@latest`, or a form that is not `name==X.Y.Z`) has nothing to check and stays in `applied`. The error return above carries no `notApplied` key. Go reads `go list -mod=readonly -m -e -json` for the build list after the last step: `go mod tidy`, then `go work sync` in a workspace, then for a vendored module `go mod vendor` (`go work vendor` in a workspace). A Go `below target` has two causes: a later spec in the same batch pulling the module down, or `go mod tidy` dropping a requirement nothing imports (possible in a single-spec batch). Python: uv reads `uv.lock` before and after; pip reads `pip list --format json` after the install; uv is given `--upgrade-package name` for each target (a name-only form: uv moves the package as far as its constraints allow, and a capped target is reported `below target`, not as an error), and a uv target that was already locked lands in neither list, because nothing changed and a commit message must not name it. Node reads the installed tree back (`pnpm ls -r --json` / `npm ls --all --json`; npm reads the whole tree) and counts an alias copy under its real name (pnpm `from`, npm `resolved`); in a pnpm workspace the update step runs `pnpm -r update`. A Node versioned spec is `applied` only when its target's release line (caret rules: `7.x`, `0.185.x`) is installed and no copy on that line is below the target. |
| `validate` | dict | Returns `{"<step>": "pass"/"fail"/"skipped", "<step>_output": "..."}` for each step. Takes `--project DIR` like `apply`. Python/uv runs pytest only when the project's `pyproject.toml` names pytest (a dependency, extra, group or `[tool.pytest...]` table) and ruff only when it names ruff; an undeclared step is `"skipped"` with the output saying none is declared, and `"skipped"` never triggers bisect. **Per-ecosystem shapes differ:** Go and Node include `build`, `test`, `lint` (all three); Python includes only `test` and `lint` (no build step). Output keys are literally `build_output`, `test_output`, `lint_output` for applicable steps. |

**Example invocation & output:**
```bash
python3 bump.py ecosystem python outdated
# -> [{"name": "requests", "current": "2.28.0", "latest": "2.31.0", ...}]
```

### Code Host Axis (`codehosts/<name>.py`)

Adapters: `github`, or `none` (special case).

| Verb | Return Shape | Notes |
|------|--------------|-------|
| `detect` | dict | `{"present": bool}` — detects if the repository is hosted on this code host (e.g., GitHub via `git remote get-url origin`). For `none`: `{"present": false}` |
| `alerts` | list | `[Advisory, ...]` — list of security alerts from the code host (e.g., Dependabot alerts); empty if code host not detected or no alerts. Reads every open alert (`gh api --paginate`, `state=open`, every page). Returns `[]` with a `warning: gh not found; alerts skipped` line on stderr if `gh` is not installed; a non-zero `gh api` exit is an error (`RuntimeError`, `bump.py` exits 1, even when earlier pages were printed), and so is no output at exit 0 (`gh api dependabot alerts printed nothing (exit 0)`); a page that is not a list, or an element that is not an object, raises `ValueError` and `bump.py` exits 1. Dependabot's ecosystem names map to the contract's (`pip`→`python`, `npm`→`node`, `go`→`go`; others lowercased); `ids` holds the GHSA id then CVE ids; `current` is always `""` because an alert names the vulnerable range, not the installed version |
| `prs` | Context | `Context(pullRequests=[...])` — dependency-related PRs; empty list if no PRs. If `gh` is not installed it returns an empty Context with a `warning: gh not found; prs skipped` line on stderr; a non-zero `gh pr list` exit is an error (`RuntimeError`, `bump.py` exits 1), never "no PRs"; so is no output at exit 0, and output that is not a list of PR objects raises `ValueError` |
| `default-branch` | dict | `{"ok": true, "branch": str, "source": str}` resolved from `origin/HEAD`, else `gh repo view`; `{"ok": false, "output": str}` naming each attempt if unresolvable (never defaults to `main`). argv: `[]` |
| `open-pr` | dict | `{"ok": bool, "output": str}` — creates a new PR; `ok` is true if successful. argv: `[branch, base, title, body]`; `base` is the resolved default branch and is required |
| `pr-status` | dict | PR status information; shape depends on code host. GitHub returns `{"state": ..., "mergeable": ..., "mergeStateStatus": ..., "reviewDecision": ...}` on success. On error (tool missing or command fails): `{"error": "error message"}`. argv: `[pr_number]` |
| `merge-pr` | dict | `{"ok": bool, "output": str}` — merges and deletes the PR. argv: `[pr_number]` |

**Example invocation & output:**
```bash
python3 bump.py codeHost github prs
# -> {"issues": [], "pullRequests": [{"id": "#42", "title": "bump requests", ...}]}
```

### Issue Tracker Axis (`trackers/<name>.py`)

Adapters: `github`, or `none` (special case).

| Verb | Return Shape | Notes |
|------|--------------|-------|
| `issues` | Context | `Context(issues=[...])` — dependency-related issues; empty list if none. Returns an empty Context with a `warning: gh not found; issues skipped` line on stderr if `gh` is not installed; a non-zero `gh issue list` exit is an error (`RuntimeError`, `bump.py` exits 1); so is no output at exit 0, and output that is not a list of issue objects raises `ValueError`. Required verb — all trackers must implement. |
| `advisories` | list | `[Advisory, ...]` — *optional* verb; not all trackers implement it. GitHub tracker does NOT support this verb and raises `ValueError` for it. |

**Example invocation & output:**
```bash
python3 bump.py issueTracker github issues
# -> {"issues": [{"id": "#42", "title": "Upgrade requests", ...}], "pullRequests": []}
```

### None Provider (Special Case)

The `none` adapter is a no-op for all axes. It returns fixed empty shapes:

| Verb | Return Shape |
|------|--------------|
| `detect` | `{"present": false}` |
| `outdated` | `[]` |
| `audit` | `[]` |
| `alerts` | `[]` |
| `prs` | `Context()` (empty) |
| `issues` | `Context()` (empty) |

Any verb not listed raises `ValueError: 'none' adapter has no verb '<verb>' on axis <axis>`.

---

## Notes for Adapter Implementers

1. **Subprocess Safety** — See `adding-adapters.md` for detailed rules.
2. **Missing Tools** — When an external tool is required (e.g., `pip-audit`, `gh`, `govulncheck`), use `shutil.which(tool_name)` to check if it's installed. If not, return the empty contract shape for that verb (usually `[]` or an empty dict) rather than raising an error, and print one `warning: <tool> not found; <what> skipped` line to stderr with `failures.warn` (`<what>` is `go audit`, `alerts`, `prs` and so on) so the final report can say the check did not run. A tool that is installed and fails is a different case: raise `RuntimeError` with `failures.exit_note(result)` (`(exit N)`, then `: <masked tail>` when there is one), never return the empty shape; pass any other tool-provided text through `failures.mask`. This ensures graceful degradation without a failed check reading as clean.
3. **Warnings** — Use stderr for non-fatal warnings; they're not part of the JSON contract. Raise `RuntimeError` for a tool that ran and failed and `ValueError` for malformed input.
4. **Field Preservation** — Adapters should populate only the required fields for a shape. Extra fields in the dataclass (with defaults) are preserved during serialization but not required in output.
5. **Error Handling** — If a verb fails (e.g., subprocess crashes), raise `RuntimeError` (`ValueError` for malformed input) with a clear message. The orchestrator will catch and handle it appropriately.

