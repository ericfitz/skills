# Dependency graph rework Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correct library links and build/run labels, add OS packages and build tools as their own categories, and make the dependency page's graph readable.

**Architecture:** One reader (`pkggraphlib/lockfiles.py`) gives exact links from lockfiles; `read_profiles` uses it, and both `pkggraph.py` and `pkglifecycle.py` use `read_profiles`. The new categories are page types derived from `package` entries by `ecosystem`; no contract category is added. The graph in `deppagelib/app.js` is ported from the approved prototype.

**Tech Stack:** Python 3.11+ standard library only, plain JavaScript with the vendored cytoscape 3.35.1 and cytoscape-dagre 4.1.0, syft 1.58, pytest.

**Spec:** `docs/superpowers/specs/2026-12-26-dependency-graph-design.md`. Prototype: `docs/superpowers/specs/2026-12-26-dependency-graph-prototype.html` (840 KB: never read it whole; its graph code starts at the line matching `THROWAWAY PROTOTYPE OVERLAY`).

## Global Constraints

- Scripts under `discover/scripts/` are standard library only (`dependencies = []`), and must run under bare `python3` 3.11.
- `uv run` everything. Done gate, all five: `uv run ruff check .`; `uv run ruff format --check .`; `uv run pytest -q -n auto --dist worksteal`; `uv run scripts/gen_codex_manifests.py --check`; `bash scripts/verify-marketplace.sh`.
- No plugin or contract version changes. No pull request; commits stay on branch `design/206-dependency-graph`.
- Every file read from the scanned repository goes through `read_capped` or `repowalk.read_text`, and only when the walk listed it.
- `scripts/runfiles.py` is the source of its copies: after editing it run `uv run scripts/gen_runfiles.py` and commit every copy.
- Tests use made-up names; nothing from Eric's repositories goes into a fixture. American English. New tests are plain pytest functions beside the existing ones.
- Page wording is exact where quoted here.
- A new module or script may need a row in the tables of `tests/runfiles_structure.py` (`LIBRARY_MODULES` and the argument table); the gate names it.

## Review Focus

- A lockfile that is damaged, too large or of an unsupported version: links fall back to syft's, the run does not fail, and the assumption names the file (Task 1).
- One repository with several lockfiles that pin the same library: a label or link from one never leaks into the other, and `run` in any of them wins (Task 2).
- A hostile package name (`</script>`, quotes) in a Dockerfile or lockfile stays inert on the page: add one to the existing hostile test's data (Task 3).
- A run made before this change (no `os_packages`, no `lockfile` profiles, no `scanned_image`) still renders (Task 3).
- Opening a T whose tree contains a cycle, or a library already shown elsewhere in the box: each is drawn once and closing the T hides only what nothing else shows (Task 5).

---

### Task 1: Exact links from lockfiles

**Files:**
- Create: `discover/scripts/pkggraphlib/lockfiles.py`, `tests/test_pkggraph_lockfiles.py`
- Modify: `discover/scripts/pkggraphlib/packages.py`, `discover/scripts/pkggraphlib/sources.py`, `discover/scripts/pkggraph.py`, `discover/references/contracts/synthesis.schema.json`, `docs/ARCHITECTURE.md`
- Test: also `tests/test_pkggraph_packages.py`, `tests/test_pkggraph_sources.py`

**Interfaces:**
- Produces, in `lockfiles.py`:

```python
Pin = tuple[str, str]  # (name, version), as the lockfile writes them

class Lock(NamedTuple):
    links: frozenset[tuple[Pin, Pin]]    # (dependent, dependency)
    direct: dict[str, dict[str, str]]    # manifest path in the repo -> {name: resolved version}
    own: frozenset[str]                  # names of the repository's own workspace packages

READS = frozenset({"pnpm-lock.yaml", "package-lock.json", "poetry.lock"})

def parse_lock(path: str, text: str) -> Lock | None: ...  # None: unsupported version or does not parse
```

- Produces, in `packages.py`: `Profile` gains `direct: dict[str, dict[str, str]]` (default empty), `unlisted: int = 0` (links with an end that syft does not list) `unread: bool = False` (a file in `READS` that gave no `Lock`) and `own: frozenset[str]` (the names left out as the project's own: `own_name` and `Lock.own`, as `match_key` gives them), and

```python
def resolve(self, path: str, name: str) -> Package | None:
    """The package `name` means to the file at `path`: what the nearest manifest at or above it resolved, else only()."""
```

  `read_profiles(syft, root, paths)` keeps its signature and return value.

Rules:

- **pnpm 9** (`lockfileVersion: '9.0'`): line by line. `importers:` gives `direct` (key `.` is the lockfile's own directory; `dependencies`, `devDependencies`, `optionalDependencies`; value from `version:`). `snapshots:` gives `links` from `dependencies` and `optionalDependencies`. A key or value may be quoted. Cut a version at its first `(`. A `link:` value is a workspace package: no link, no direct entry. Any other `lockfileVersion` is None.
- **package-lock 2 and 3**: `packages` keys. A key's name is what follows its last `node_modules/`, or the entry's `name` if it has one. A dependency of the entry at key K is looked up at `K/node_modules/<name>`, then with K cut back one `node_modules` level at a time, to `node_modules/<name>`. Read `dependencies` and `optionalDependencies` for links; for keys without `node_modules/` (the root `""` and workspaces) read those plus `devDependencies` for `direct`. `link: true` entries go to `own`. A missing optional dependency is skipped. Version 1 is None.
- **poetry.lock**: `tomllib`; links from each package's `dependencies` table only, never `extras`; a name pinned more than once links to each version; compare names with `match_key("python", ...)`. `direct` is empty.
- In `read_profiles`: when a `Lock` exists, its links replace syft's for that profile, evidence is the lockfile path, `relationships` is `"lockfile"`, and packages named in `own` are left out of the profile as the project's own name is today. Otherwise nothing changes.
- `sources.py` line 262 and line 293 call `resolve(path, name)` in place of `only(name)`. `_via_edges` keeps `only`.
- `pkggraph.py` summary gains `"links_unlisted": {profile id: count}` (nonzero only) and `"lockfiles_not_read": [profile ids]`; `_gaps` gains the phrases `"links to packages that syft does not list: {}"` (the sum) and `"links come from syft, which misses some, because these lockfiles could not be read: {}"`.
- Schema: `relationships` enum gains `"lockfile"`; its description says `lockfile: read from the lockfile itself`.

- [ ] **Step 1: Write the failing tests** in `tests/test_pkggraph_lockfiles.py`, one inline lockfile string each:

```python
def test_pnpm_links_use_exact_versions_and_keep_optional_ones():
    # app@1.0.0 needs css@6.0.0 (css@7.0.0 is also pinned) and optionally bin@2.0.0; css key has a peer suffix
    assert lock.links == {(("app", "1.0.0"), ("css", "6.0.0")), (("app", "1.0.0"), ("bin", "2.0.0"))}
def test_pnpm_direct_versions_per_manifest():
    # importers "." and "packages/web"; web has a link: dependency on the workspace package
    assert lock.direct == {"front/package.json": {"app": "1.0.0"}, "front/packages/web/package.json": {"css": "7.0.0"}}
def test_npm_finds_the_nested_version_first():
    # node_modules/a/node_modules/b is 1.0.0, node_modules/b is 2.0.0
    assert (("a", "1.0.0"), ("b", "1.0.0")) in lock.links and (("a", "1.0.0"), ("b", "2.0.0")) not in lock.links
def test_npm_workspaces_are_the_projects_own(): ...   # own == {"@shop/web"}; no link has it at either end
def test_poetry_extras_are_not_links(): ...           # idna has extras all = ["pytest"]: no idna -> pytest link
@pytest.mark.parametrize(...)                         # pnpm '6.0', npm lockfileVersion 1, "{", "\x00"
def test_what_it_cannot_read_is_none(path, text): assert parse_lock(path, text) is None
```

  In `tests/test_pkggraph_packages.py`: `test_lockfile_links_replace_syfts` (syft gives a false link and misses one; result has only the lockfile's, `relationships == "lockfile"`), `test_an_unreadable_lockfile_keeps_syfts_links_and_is_flagged` (`relationships == "cataloger"`, `unread is True`), and `test_a_link_to_a_package_syft_lacks_is_counted` (`unlisted == 1`). In `tests/test_pkggraph_sources.py`: `test_a_direct_library_pinned_twice_resolves_to_the_manifests_version`, for one `declares` and one `imports` edge.
- [ ] **Step 2: Run them and see them fail**: `uv run pytest -q tests/test_pkggraph_lockfiles.py tests/test_pkggraph_packages.py tests/test_pkggraph_sources.py`. Expected: import error or assertion failures.
- [ ] **Step 3: Implement `lockfiles.py`, then the changes to `packages.py`, `sources.py`, `pkggraph.py` and the schema.**
- [ ] **Step 4: Update `docs/ARCHITECTURE.md`** where it describes `package_graph`: links come from the lockfile for pnpm 9, npm and Poetry, from syft or `# via` otherwise.
- [ ] **Step 5: Run the done gate.** Expected: all five pass.
- [ ] **Step 6: Commit**: `fix(discover): read library links from the lockfile (#206)`.

---

### Task 2: Correct build and run labels, and libraries with no lockfile

**Files:**
- Create: `discover/scripts/pkggraphlib/manifests.py` (moved code)
- Modify: `discover/scripts/pkglifecycle.py`, `discover/scripts/pkggraphlib/packages.py`, `discover/scripts/pkggraphlib/sources.py`, `discover/skills/package/SKILL.md`, `discover/references/contracts/package.schema.json`
- Test: `tests/test_pkglifecycle.py`

**Interfaces:**
- Consumes: `read_profiles`, `Profile.resolve`, `Profile.packages` (Task 1); `governing(path, profiles, ecosystem)` in `sources.py`.
- Produces: `pkglifecycle.py --run RUN_ID` prints

```json
{"lifecycle": {"<artifact id>": "build|run"}, "unresolved": ["ruby"],
 "depends_on": {"<artifact id>": ["<artifact id>"]},
 "declared": [{"name": "requests", "lifecycle": "run", "ecosystem": "python", "evidence": "pyproject.toml:7"}],
 "first_party": ["<artifact id>"], "unreached": 0}
```

Rules:

- Move the manifest parsers (`_name`, `_as_dict`, `_as_list`, `_load_toml`, `_pyproject`, `_package_json`, `_cargo`, `_go_mod`, `_GO_REQUIRE`, `BUILD`, `RUN`) to `manifests.py` so `pkglifecycle.py` can import `pkggraphlib` without a cycle. They now take the file's text instead of opening it, and the callers read it with `read_capped`. Nothing else about them changes; no re-exports, update the importers.
- Propagation walks nodes. An artifact at a profile's path is the node `(profile id, purl)`, one per profile that holds it; any other artifact is the node `artifact id`. Links are `read_profiles`' edges between the first kind, and syft's `dependency-of` where either end is of the second kind.
- Seeds, per manifest: each declared name goes to `resolve(manifest, name)` in the governing profiles. A name that resolves in none of them seeds the nodes of that name in the governing profiles (a name pinned at several versions) and the artifacts of that name that are in no profile (Cargo and the like). It never seeds a node of a profile that does not govern the manifest.
- `run` beats `build` across nodes and across an artifact's nodes. `_BUILD_TYPES` stay `build`. A node nothing reached is `run`; `unreached` counts artifacts all of whose nodes were unreached, `_BUILD_TYPES` and `first_party` aside.
- `depends_on` holds the same links by artifact id. `first_party` holds every artifact whose name is in `Profile.own` of the profile it sits in, the root project included (syft lists a uv project itself).
- `declared`: names a manifest declares that no governing profile pins and no artifact outside the profiles has, sorted by evidence. The repository's own packages are not listed. Not for `Cargo.toml` or `go.mod`, which syft reads itself.
- Labels and seeds come from the parsers in `manifests.py`. `_declarations` in `sources.py` supplies only the line of a `declared` entry; without one, `evidence` is the bare path.
- `classify_roots(root)` returns `{manifest path: {name: build|run}}`; its tests change to that form.

- [ ] **Step 1: Write the failing tests** in `tests/test_pkglifecycle.py` through the CLI fixture `a_run`:

```python
test_a_build_tools_optional_binary_is_build        # pnpm lock; dev "esbuild" optionally needs "@esbuild/linux-x64" -> "build"
test_only_the_resolved_version_is_run              # css 6.0.0 under a run root, css 7.0.0 under a dev root -> run, build
test_two_lockfiles_do_not_share_links              # the same library: dev in web/, run in api/, its child pinned in both -> run
test_a_manifest_never_labels_another_projects_lockfile
    # api/pyproject.toml (no lockfile) declares requests; tools/uv.lock pins it for dev -> tools' is "build", api's is in declared
test_requirements_via_links_carry_labels           # requirements.txt `# via` and a pyproject dev group -> child "build"
test_a_manifest_without_a_lockfile_lists_its_libraries
    # pyproject only: declared == [{"name": "requests", "lifecycle": "run", "ecosystem": "python", "evidence": "pyproject.toml:4"}]
test_unreached_counts_what_no_manifest_leads_to    # one stray npm package -> "run", unreached == 1
test_the_projects_own_packages_are_first_party     # a uv root project and an npm workspace package; unreached == 0
```

- [ ] **Step 2: Run them and see them fail**: `uv run pytest -q tests/test_pkglifecycle.py`.
- [ ] **Step 3: Move the parsers, then implement.** Rewrite `TestPropagate` to the new node form only where its signature changed; keep each case it covers.
- [ ] **Step 4: Update `discover/skills/package/SKILL.md`:**
  - Step 2: run syft with `SYFT_JAVASCRIPT_INCLUDE_DEV_DEPENDENCIES=true` in its environment, because npm lockfiles otherwise lose every development library (one real repository: 37 packages without it, 237 with it). Correct the step 3 sentence saying syft drops them.
  - Step 3: describe the new output. `unreached` above zero is one assumption: "N libraries are not reached from any declared dependency and are labeled run".
  - Step 4: skip `first_party` artifacts. For each `declared` entry emit `package:<name>`, version null, `resolution` `declared`, `pinned` false, `direct` true, `lifecycle` and `evidence` as given, purl null, and `related_ids` holding the `component:` id whose code the manifest belongs to (`ids.json`), when one is plain. One assumption says "N libraries are declared but pinned by no lockfile, from <manifests>; what they need is unknown".
  - The rule that zero artifacts in a repository with manifests is `failed` now applies only when `declared` is empty too; fix the matching sentence under "Pip requirements files".
  - Step 5: `depends_on` is the script's map with artifact ids replaced by `package:` ids; never read `artifactRelationships` by hand.
  - "A file name is not a lifecycle": requirements packages now get labels through `# via` when a manifest declares their root.
  - `package.schema.json`: `depends_on` description says "from pkglifecycle.py", not syft's relationships.
- [ ] **Step 5: Run the done gate.** Expected: all five pass.
- [ ] **Step 6: Commit**: `fix(discover): label libraries by the lockfile's links, and list ones without a lockfile (#206)`.

---

### Task 3: Three library categories and one stage per library

**Files:**
- Modify: `discover/scripts/deppagelib/model.py`, `discover/scripts/deppagelib/app.js`, `discover/scripts/deppagelib/app.css`, `discover/scripts/dependency_report.py`, `discover/skills/dependency-report/SKILL.md`, `discover/references/categories.md`
- Test: `tests/test_dependency_page_model.py`, `tests/test_dependency_report.py`

**Interfaces:**
- Produces page data: an item's `type` is one of `package`, `ospkg`, `buildtool`, `service`, `config`, `security`, `network`, `platform` (that order in `TYPES`); each item has `needs_unknown: bool`; `types` has one entry per page type.

Rules:

- Page type of a `package` entry, by `details.ecosystem`: `apk`, `deb`, `rpm` give `ospkg`; `github-actions`, `terraform` give `buildtool`; everything else `package`. Contract logic (`stands_alone`, links, `_checks`) stays keyed on the contract category; only what the page receives uses the page type, including the keys of `checks_left_out`. The two new types take the `package` category's `state` and `confidence`.
- `_stages` for a `package` entry: `["build"]` when its lifecycle is `build` or it is a `buildtool`, else `["runtime"]`. Never `startup`.
- `_libraries`: package items that no profile pins take their links from `graph.edges` through the unnamed profile `""`, as all do when there is no `package_graph`. Links between two pinned items never come from `graph.edges` when there is a `package_graph`.
- `needs_unknown`: true for every service. For a package entry of any type but `buildtool` with no library in `needs`: true when every profile that pins it has `relationships` `unavailable`, or when none pins it and its `details.purl` is null. Otherwise false.
- `app.js`: `CATS` gets

```js
package: { label: "App libraries", one: "Library", q: "Code written by others that your code is built with." },
ospkg: { label: "OS packages", one: "OS package", q: "Packages the operating system image must have installed." },
buildtool: { label: "Build and deploy tools", one: "Build or deploy tool", q: "Automation that builds, tests or deploys the system. Never part of the running app." },
```

  `isLib` is true for all three. Every other `type === "package"` test on an item becomes `isLib`. `scanText` tests a type id: it treats the three page types alike. In the gaps section, an assumption of the `package` category is labeled "Libraries, OS packages and tools". Wording: `describe` says "An operating system package" and "A build or deploy tool" for the new types. "Code loads it by name." follows `it.can_fail`, not the stage.
- `app.css`: light `--k-ospkg:#5f7012; --k-buildtool:#56635f`, dark `--k-ospkg:#b8cf5a; --k-buildtool:#a9b8b3`.
- `dependency_report.py`: heading "Eight types of condition".
- `dependency-report/SKILL.md`, Inventory summary: the `package` category is rendered as three subsections, "App libraries", "OS packages" and "Build and deploy tools", split by `ecosystem` as above; the confidence sentences stay with the category. `categories.md`: under `package`, say what belongs in each of the three and that an OS package's id is `package:<ecosystem>-<name>` with no version.

- [ ] **Step 1: Write the failing tests.** Model: `test_page_types_come_from_the_ecosystem` (one of each), `test_a_library_has_one_stage` (parametrized: build, run, run with `loading_sites`, `github-actions` with lifecycle run), `test_an_unpinned_package_takes_its_links_from_the_graph` (with a `package_graph` that pins another library; the OS package's part appears in `parts` and `part_needs`), `test_needs_unknown` (parametrized: service; unavailable profile; lockfile profile; no profile and no purl; no profile with purl; build tool), and `test_a_run_without_the_new_fields_still_builds`. Report: add an OS package named `</script><b>x` and a `github-actions` entry to `system()`; the browser test asserts both cards' counts and `out.undefinedIn == []`.
- [ ] **Step 2: Run them and see them fail**: `uv run pytest -q tests/test_dependency_page_model.py tests/test_dependency_report.py`.
- [ ] **Step 3: Implement.** Update existing expectations that name "Libraries", six types or a library's `startup` stage.
- [ ] **Step 4: Run the done gate.** Expected: all five pass.
- [ ] **Step 5: Commit**: `feat(discover): separate app libraries, OS packages and build tools (#206)`.

---

### Task 4: OS packages from Dockerfiles

**Files:**
- Create: `discover/scripts/depscanlib/ospackages.py`, `tests/test_depscan_ospackages.py`
- Modify: `discover/scripts/depscanlib/report.py`, `discover/scripts/deppagelib/app.js`, `discover/skills/package/SKILL.md`, `discover/references/contracts/package.schema.json`, `tests/test_depscan_cli.py`, `docs/ARCHITECTURE.md`

**Interfaces:**
- Produces: `scan_os_packages(root, paths) -> dict[str, list[dict]]` with the finding lists `os_packages` (`{"name", "version", "ecosystem", "stage", "lifecycle", "file", "line"}`, `version` null when not given, `stage` the alias or index as text) and `os_package_gaps` (`{"file", "line", "text"}`: an install argument that is not a plain package name). Both join `EMPTY_FINDINGS`.

Rules:

- Dockerfiles are the files `resources._is_dockerfile_name` accepts. Join lines that end in a backslash; drop comment and blank lines inside a continued instruction; keep each word's own line number.
- In a `RUN`, split commands at `&&`, `||`, `;` and `|`. A command installs when it has an installer word followed, options aside, by its verb: `apt-get`/`apt` `install` (`deb`), `apk` `add` (`apk`), `dnf`/`microdnf`/`yum`/`tdnf` `install` (`rpm`).
- Words starting with `-` are options. These take the next word as their value unless written with `=`: apt `-t --target-release -o -c`; apk `-t --virtual -X --repository -p --root`; rpm tools `--enablerepo --disablerepo --installroot --releasever --setopt -c`.
- `name=version` splits for `deb` and `apk`, and `apk`'s `name~version` too; a `deb` `:arch` suffix is dropped. An `rpm` name stays whole.
- After the version and architecture are split off, a word is a package only if it fully matches `[A-Za-z0-9][A-Za-z0-9+._-]*`; every other word is a gap. A redirection (`>`, `<`, `2>`) ends the command's packages and is not a gap. A `RUN` with a here-document (`<<`) that mentions an installer is one gap.
- `lifecycle` is `run` in the final stage and every stage it is built `FROM`, directly or through others; else `build`.
- The page's OS packages card shows the chip "Dockerfile installs only" (Task 6 makes it conditional).
- `# shortcut: a package installed and removed in the same RUN still counts; upgrade when a report misleads because of it.`

- [ ] **Step 1: Write the failing tests:**

```python
def test_a_continued_install_with_comments_and_flags():
    # RUN dnf -y update && \ / dnf -y install \ / # Development tools \n gcc \ / gcc-c++ && \ / dnf clean all
    assert names == [("gcc", "rpm", 4), ("gcc-c++", "rpm", 5)]
def test_each_package_manager(line, expected): ...
    # "apt-get install -y --no-install-recommends curl=8.5.0-2 libssl3:arm64" -> curl 8.5.0-2, libssl3 None, deb
    # "apk add --no-cache --virtual .build-deps gcc musl-dev~1.2" -> gcc None, musl-dev 1.2, apk
    # "DEBIAN_FRONTEND=noninteractive apt install -y -t stable tzdata" -> tzdata; "microdnf install tar"; "yum install -y zip"; "tdnf install -y jq"
def test_stages_decide_the_lifecycle():
    # base (tar), build FROM base (gcc), final FROM base (curl) -> tar run, gcc build, curl run
def test_what_is_not_a_plain_name_is_a_gap(): ...  # $PKGS, https://x/y.rpm, ./a.deb, @development, RUN <<EOF
def test_commands_that_install_nothing(): ...      # "apt-get update", "rm -rf /var/lib/apt/lists", "pip install x" -> []
def test_a_redirection_ends_the_list(): ...        # "apt-get install -y curl >out 2>&1" -> curl only, no gap
```

- [ ] **Step 2: Run them and see them fail**: `uv run pytest -q tests/test_depscan_ospackages.py`.
- [ ] **Step 3: Implement `ospackages.py` and wire it into `build_scan`.**
- [ ] **Step 4: Update `package/SKILL.md`** with a step after step 5: for each `findings.os_packages` record whose `path_class` is `first-party`, emit `package:<ecosystem>-<name>` (slug rule in `categories.md`), `version` or null, `purl` null, `resolution` `declared`, `pinned` true only with a version, `direct` true, `lifecycle` as given, `evidence` `file:line`, and `related_ids` holding the `component:` id whose evidence cites that Dockerfile. Equal ids merge by the existing rule. All gaps together are one assumption that names each `file:line`. A failed syft does not stop these entries, but the envelope stays `failed`. `package.schema.json`'s description: an OS package's evidence has a line. `docs/ARCHITECTURE.md`: the scan's new findings.
- [ ] **Step 5: Run the done gate.** Expected: all five pass.
- [ ] **Step 6: Commit**: `feat(discover): list OS packages that Dockerfiles install (#206)`.

---

### Task 5: The graph

**Files:**
- Modify: `discover/scripts/deppagelib/app.js` (the `/* graph */` section, and the inspector where named), `discover/scripts/dependency_report.py` (key and tools text)
- Test: `tests/test_dependency_report.py`

**Interfaces:**
- Consumes: item fields `type`, `stages`, `needs`, `needs_unknown` (Task 3).

Port the prototype's overlay into `elements`, `graphStyle`, `mark`, `drawGraph`, `toggleLib` and `initGraph`, replacing what it overrides. No wrapper functions (`baseMark` and the like), no `P`, no `COLUMNS_ABOVE`, no prototype banner. Where the prototype and this list differ, this list wins:

- One layout: parts at the left, boxes in one stack in `PIV[G].keys` order, items in columns by name, dagre only for a box's opened trees. Boxes keep their order whatever is open.
- Counted arrows run from each part to every box that holds something it relies on, open or closed. Each ends at its own point on the box's edge, 17 px apart, with its number beside the arrowhead. A box is at least `(arrows + 1) * 17` high.
- Arrows to single items show only for the chosen item or part, plus its highlighted route.
- A T follows an item's label: solid when it has libraries in `needs` that match the filters, dashed when `needs_unknown`, none otherwise. Clicking a solid T toggles its tree; the T is filled while open. A dashed T opens the inspector on that item, and its hover text is `<name> has dependencies of its own, but this report cannot see what they are.` for a service and `This report cannot see what <name> depends on.` for the rest. A solid T's hover text is `Show the N libraries <name> needs` or `Hide ...`.
- A library's arrows to libraries are drawn only while its T is open.
- `package` items: filled circle for Runtime, hollow for Build. Other types stay filled.
- The button reads "Open every box" and opens boxes only. Remove `OPEN_LIMIT`, the `ghost` and `ghostedge` elements, "+N", "+?" and the service button in the inspector. The library button in the inspector stays and does what the T does. For a `needs_unknown` package the inspector says the dashed T's sentence.
- `openNote`, while any box is open: "An arrow to a box counts what is inside it. Choose a part or an item to see its own arrows. Libraries you open through a T are drawn as a tree."
- Zoom: at least 0.7 after drawing; an opened tree is fitted between 0.7 and 1.1. `fit` and `boundingBox` take `cy.nodes()`, never edges or `undefined`, also in the Fit button and `zoomToSelection`; keep the prototype's comment saying why.
- `showEdge` for a counted arrow says "Arrow to a box", and its button follows the box's state.
- Key text in `dependency_report.py`: "A number on an arrow counts what the part relies on in that box"; "T after a library: it needs other libraries. Click it to show them, click again to hide them."; "Dashed T: this report cannot see what the item depends on."; "Filled circle: a library used while running. Hollow circle: a library used only to build and test." Remove the two "+" sentences.

- [ ] **Step 1: Write the failing test.** Extend `system()` with a library cycle and a shared library if it has none, and `DRIVER` with:

```js
click("#gOpen");
out.order = cy.nodes('[t="box"],[t="type"]').sort((a, b) => a.position("y") - b.position("y")).map(n => n.data("g"));
out.counted = cy.edges('[t="agg"]').map(e => e.target().data("t")).includes("box");
out.ends = cy.edges('[t="agg"]').map(e => e.data("target") + e.data("tp"));   // all different
out.quiet = cy.edges('[t="needs"]').filter(e => e.style("display") !== "none").length;   // 0 with nothing chosen
const tee = id => cy.getElementById("T:" + id), has = id => cy.getElementById(id).length;
out.before = has("package:b@1.0.0"); tee("package:a@1.0.0").emit("tap");
out.shown = has("package:b@1.0.0"); tee("package:a@1.0.0").emit("tap"); out.hidden = has("package:b@1.0.0");
out.blind = [tee("service:pg").hasClass("blind"), (tee("service:pg").emit("tap"), text("#detail").includes("cannot see"))];
out.floor = cy.zoom() >= 0.7;
```

  Assert `order` equals the type order with items, `counted` true, `ends` without duplicates, `quiet` 0, `(before, shown, hidden) == (0, 1, 0)`, `blind == [True, True]`, `floor` true. Keep every existing assertion that still describes the page; `out.errors == []` stays.
- [ ] **Step 2: Run it and see it fail**: `uv run pytest -q tests/test_dependency_report.py`.
- [ ] **Step 3: Implement.** Confirm by eye with a headless Chrome screenshot of the report rendered from the test's `system()`: arrows from parts are visible, numbers do not overlap.
- [ ] **Step 4: Run the done gate.** Expected: all five pass.
- [ ] **Step 5: Commit**: `feat(discover): redraw the dependency graph with T circles and one stack of boxes (#206)`.

---

### Task 6: OS packages from an image, on request

**Files:**
- Create: `discover/scripts/imagescan.py`, `tests/test_imagescan.py`
- Modify: `scripts/runfiles.py` and its copies, `discover/scripts/pkggraph.py`, `discover/scripts/deppagelib/model.py`, `discover/scripts/deppagelib/app.js`, `discover/scripts/dependency_report.py`, `discover/references/contracts/synthesis.schema.json`, `discover/skills/{dependency-model,synthesize,package,dependency-report}/SKILL.md`, `docs/ARCHITECTURE.md`, `README.md`, `SCRIPTS` in `scripts/verify-marketplace.sh` if it lists this plugin's scripts
- Test: also `tests/runfiles_structure.py`, `tests/test_runfiles_pipeline.py` (`NO_RUN_FILE_READS`), `tests/test_runfiles_table.py`, `tests/test_pkggraph_run.py`, `tests/test_dependency_page_model.py`

**Interfaces:**
- Produces: `imagescan.py --run RUN_ID --image REF`: writes `syft-image.json` with `runfiles.write_json` (row: `_row("syft-image.json", "run", "index", "discover:package")`) and prints

```json
{"path": "...", "ref": "alpine:3.20", "digest": "sha256:...",
 "packages": 14}
```

- The file is a reduced form, not syft's raw output: `{"ref", "digest", "packages": [{"name", "version", "ecosystem", "purl", "depends_on"}]}`, plus the `run_id` that `write_json` adds.

- Produces: `synthesis.json` optional field `scanned_image: {ref, digest}` (both required strings, no other keys), set by `pkggraph.py` from the run's `syft-image.json`, also when the run has no `syft.json`; a rerun without that file removes the field. Its docstring lists the field among what it sets. Page data: `system.image` is that object or null.

Rules:

- `REF` must fully match an image reference: optional registry host with port, path components of `[a-z0-9._-]`, optional `:tag`, optional `@sha256:<64 hex>`, first character `[a-z0-9]`. Anything else, a leading `-` included, exits 2 before syft runs.
- Run `["syft", "scan", "--from", "docker,podman,registry", "--quiet", "--output", "syft-json", REF]` with `subprocess.run` and no shell. `--from` keeps syft from reading `dir:x` as a folder.
- syft missing, failing or printing something that is not JSON: exit 2 with syft's last stderr line, nothing written.
- `packages` holds artifacts of type `apk`, `deb` and `rpm`, one per ecosystem and name, `depends_on` names of the same ecosystem. `digest` is the part after `@` of the first `repoDigests` entry, else `manifestDigest`.
- Second run in the same run id: `write_json` refuses because the file exists; the error says to start a new run.
- Skills: `--image <ref>` is passed on by `dependency-model` and `synthesize` to `package`, quoted as one argument. `package` runs the script after the Dockerfile step, reads `syft-image.json` from the run, and emits `resolution` `installed`, `pinned` true, `lifecycle` `run`, `direct` false, `evidence` `image:<ref>`; merging by id joins a Dockerfile entry (its `direct` true and part stay; version and purl come from the image). On exit 2 the skill stops and reports; it does not continue with Dockerfiles only. Without `--image` no image is ever pulled.
- Page: with `system.image`, the provenance line adds the ref and digest, "Nothing was started or contacted" becomes "Nothing was started; the image was read", and the OS packages card's "Dockerfile installs only" chip is gone. `dependencies.md` says the same in its provenance line.
- `# shortcut: one image per run; upgrade when a repository needs several in one report.`

- [ ] **Step 1: Write the failing tests** with a fake `syft` executable on `PATH` that records its arguments and prints a small fixture:

```python
def test_the_image_is_one_argument_and_its_packages_are_listed(): ...  # argv ends with the ref; --from present; 2 apk packages, link by name
@pytest.mark.parametrize("ref", ["-o=x", "--help", "dir:/etc", "a b", "alpine;id", "$(id)", ""])
def test_what_is_not_an_image_reference_is_refused(ref): ...           # exit 2, syft never ran
def test_a_failing_syft_writes_nothing(): ...                          # exit 2, no syft-image.json
```

  `dir:foo` matches the reference form, so also `test_a_folder_scheme_is_not_scanned_as_a_folder`: argv contains `--from`. In `test_pkggraph_run.py`: `scanned_image` is set with and without `syft.json`, and absent without `syft-image.json`. In the model test: `system.image` is passed through or null.
- [ ] **Step 2: Run them and see them fail**: `uv run pytest -q tests/test_imagescan.py tests/test_pkggraph_run.py tests/test_dependency_page_model.py`.
- [ ] **Step 3: Implement; run `uv run scripts/gen_runfiles.py`; update the skills, `docs/ARCHITECTURE.md` (run-file table, contract field) and `README.md` (the option).**
- [ ] **Step 4: Run it once for real**: open a run on this repository, `imagescan.py --run <id> --image alpine:3.20`. Expected: 14 apk packages in `syft-image.json`, with links between them.
- [ ] **Step 5: Run the done gate.** Expected: all five pass.
- [ ] **Step 6: Commit**: `feat(discover): scan a named image for OS packages (#206)`.

---

### Task 7: Check against real repositories

Done by the main session, not a subagent. Nothing from it is committed except fixes.

- [ ] **Step 1:** Run syft (with the new setting), `pkglifecycle.py` and `pkggraph.py`'s `build` on tmi-ux at commit `884943d5`, from a `--ref` run. Expected: 1,300 links, 59 direct libraries, 201 `run` and 645 `build` npm libraries, `unreached` 0.
- [ ] **Step 2:** Run `depscan.py` on tmi and list `os_packages` for `Dockerfile.server-oracle`. Expected: every package its `dnf` lines install, no comment words.
- [ ] **Step 3:** Run `pkglifecycle.py` on one project without a lockfile. Expected: its declared libraries in `declared`.
- [ ] **Step 4:** Render the page for tmi-ux and open it in Eric's browser for his check.
