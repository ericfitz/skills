# tests/test_pkglifecycle.py
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pkglifecycle
import runfiles
from pipeline_fixtures import open_run, script
from repobuilder import build_repo, git_commit_all, git_init
from runfiles_fixtures import install, new_run

PYPROJECT = """\
[project]
name = "x"
dependencies = ["pyyaml>=6.0", "requests"]

[project.optional-dependencies]
extra = ["rich"]

[dependency-groups]
dev = ["pytest>=8.0", "ruff>=0.12"]
"""

PACKAGE_JSON = """\
{"name": "x", "version": "1.0.0",
 "dependencies": {"left-pad": "1.3.0"},
 "devDependencies": {"is-odd": "3.0.1"}}
"""

CARGO = """\
[package]
name = "x"

[dependencies]
serde = "1"

[dev-dependencies]
criterion = "0.5"
"""

GO_MOD = """\
module example.com/x

go 1.23

require github.com/jackc/pgx/v5 v5.5.0
"""

POETRY_PYPROJECT = """\
[tool.poetry]
name = "x"
version = "1.0.0"

[tool.poetry.dependencies]
python = "^3.11"
pyyaml = "^6.0"

[tool.poetry.group.dev.dependencies]
pytest = "^8.0"
"""

LEGACY_POETRY_PYPROJECT = """\
[tool.poetry]
name = "x"
version = "1.0.0"

[tool.poetry.dependencies]
python = "^3.11"
requests = "^2.0"

[tool.poetry.dev-dependencies]
black = "^24.0"
"""

# Spec-invalid pyproject.toml shapes: valid TOML, but not a shape the poetry
# pass expects. classify_roots must return {} for these, not raise.
INVALID_POETRY_SHAPES = {
    "tool_is_a_string": 'tool = "x"\n',
    "poetry_is_a_string": '[tool]\npoetry = "x"\n',
    "group_dev_is_a_string": '[tool.poetry.group]\ndev = "x"\n',
    "dependencies_is_an_array_of_tables": ('[[tool.poetry.dependencies]]\nname = "requests"\n'),
}

# Same class of defect (I7), one pass above the poetry pass: PEP 621
# [project] shapes that are valid TOML but not what the pass expects.
# classify_roots must return {} for these, not raise or silently classify
# individual characters as package names.
INVALID_PEP621_SHAPES = {
    "project_is_a_string": 'project = "x"\n',
    "dependencies_is_an_int": '[project]\nname = "x"\ndependencies = 5\n',
}

PEP621_DEPENDENCIES_IS_A_BARE_STRING = '[project]\nname = "x"\ndependencies = "requests"\n'

# Same class of defect, two passes further: PEP 735 [dependency-groups].
# classify_roots must return {} for these, not raise.
INVALID_DEPENDENCY_GROUPS_SHAPES = {
    "dependency_groups_is_a_string": 'dependency-groups = "x"\n',
    "group_value_is_an_int": "[dependency-groups]\ndev = 5\n",
}

DEPENDENCY_GROUPS_DEV_IS_A_BARE_STRING = '[dependency-groups]\ndev = "pytest"\n'

# Same class of defect in _package_json: dependencies/devDependencies are
# JSON objects by spec, but a malformed package.json can put anything there.
INVALID_PACKAGE_JSON_SHAPES = {
    "dependencies_is_an_int": '{"name": "x", "dependencies": 5}',
    "dev_dependencies_is_an_int": '{"name": "x", "devDependencies": 5}',
}

PACKAGE_JSON_DEPENDENCIES_IS_A_BARE_STRING = '{"name": "x", "dependencies": "left-pad"}'

# Same class of defect in _cargo: [dependencies]/[dev-dependencies] are TOML
# tables by spec, but a malformed Cargo.toml can put anything there.
INVALID_CARGO_SHAPES = {
    "dependencies_is_an_int": "dependencies = 5\n",
    "dev_dependencies_is_an_int": "dev-dependencies = 5\n",
}

CARGO_DEPENDENCIES_IS_A_BARE_STRING = 'dependencies = "serde"\n'


class TestClassifyRoots(unittest.TestCase):
    def test_pyproject_splits_project_from_dev(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": PYPROJECT})
            roots = pkglifecycle.classify_roots(Path(root))["pyproject.toml"]
            self.assertEqual(roots["pyyaml"], "run")
            self.assertEqual(roots["requests"], "run")
            self.assertEqual(roots["pytest"], "build")
            self.assertEqual(roots["ruff"], "build")

    def test_optional_dependencies_are_run(self):
        """An extra ships when selected; it is not a dev tool."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": PYPROJECT})
            self.assertEqual(pkglifecycle.classify_roots(Path(root))["pyproject.toml"]["rich"], "run")

    def test_package_json_splits_dependencies_from_dev(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"package.json": PACKAGE_JSON})
            roots = pkglifecycle.classify_roots(Path(root))["package.json"]
            self.assertEqual(roots["left-pad"], "run")
            self.assertEqual(roots["is-odd"], "build")

    def test_cargo_splits_dependencies_from_dev(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"Cargo.toml": CARGO})
            roots = pkglifecycle.classify_roots(Path(root))["Cargo.toml"]
            self.assertEqual(roots["serde"], "run")
            self.assertEqual(roots["criterion"], "build")

    def test_go_mod_has_no_dev_concept_so_all_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"go.mod": GO_MOD})
            roots = pkglifecycle.classify_roots(Path(root))["go.mod"]
            self.assertEqual(roots["github.com/jackc/pgx/v5"], "run")

    def test_version_specifiers_are_stripped_from_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": PYPROJECT})
            roots = pkglifecycle.classify_roots(Path(root))["pyproject.toml"]
            self.assertIn("pyyaml", roots)
            self.assertNotIn("pyyaml>=6.0", roots)

    def test_malformed_manifest_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": "[project\nbroken"})
            self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_poetry_pyproject_splits_dependencies_from_dev_group(self):
        """Poetry predates PEP 621 and has no [project] table at all; a
        pyproject.toml can carry only [tool.poetry.*]. Since pyproject.toml is
        already claimed by MANIFESTS, unresolved_ecosystems can never flag
        this -- classify_roots must parse it directly or the gap is silent."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": POETRY_PYPROJECT})
            roots = pkglifecycle.classify_roots(Path(root))["pyproject.toml"]
            self.assertEqual(roots["pyyaml"], "run")
            self.assertEqual(roots["pytest"], "build")
            self.assertNotIn("python", roots)  # a version constraint, not a package

    def test_legacy_poetry_dev_dependencies_spelling_is_build(self):
        """Pre-1.2 Poetry used [tool.poetry.dev-dependencies], not
        [tool.poetry.group.dev.dependencies]. Missing this spelling is the
        same silent-miss class as F2, one spelling over: black would default
        to run end to end via propagate's unreachable-artifact fallback."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": LEGACY_POETRY_PYPROJECT})
            roots = pkglifecycle.classify_roots(Path(root))["pyproject.toml"]
            self.assertEqual(roots["requests"], "run")
            self.assertEqual(roots["black"], "build")

    def test_invalid_poetry_shapes_do_not_raise(self):
        """Spec-invalid but syntactically valid TOML must degrade to an empty
        result, not crash classify_roots. A crash is worse than an empty
        result -- nothing above classify_roots catches it."""
        for label, text in INVALID_POETRY_SHAPES.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = build_repo(tmp, {"pyproject.toml": text})
                self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_invalid_pep621_shapes_do_not_raise(self):
        """I7: the PEP 621 [project] pass sits directly above the poetry pass
        guarded in dcac573 for the identical reason -- leaving it unguarded
        while poetry is guarded is not defensible on any reading. One
        malformed manifest anywhere in the walked tree must not abort
        classification for the whole repository."""
        for label, text in INVALID_PEP621_SHAPES.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = build_repo(tmp, {"pyproject.toml": text})
                self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_pep621_dependencies_as_a_bare_string_is_not_silently_classified(self):
        """The worst of the three shapes: `dependencies = "requests"` never
        raises, so an unguarded pass silently classifies the characters
        r/e/q/u/s/t as individual `run` roots -- garbage rather than a loud
        failure. Guarded, the string is rejected as a non-list and the
        result is empty."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": PEP621_DEPENDENCIES_IS_A_BARE_STRING})
            self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_invalid_dependency_groups_shapes_do_not_raise(self):
        """R1: the PEP 735 [dependency-groups] pass has the identical hole as
        the [project] pass fixed for I7, one pass over. A spec-invalid shape
        must not abort classification for the whole repository."""
        for label, text in INVALID_DEPENDENCY_GROUPS_SHAPES.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = build_repo(tmp, {"pyproject.toml": text})
                self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_dependency_groups_dev_as_a_bare_string_is_not_silently_classified(self):
        """The worst of the shapes: `dev = "pytest"` never raises, so an
        unguarded pass silently classifies the characters p/y/t/e/s as
        individual `build` roots -- garbage rather than a loud failure.
        Guarded, the string is rejected as a non-list and the result is
        empty."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"pyproject.toml": DEPENDENCY_GROUPS_DEV_IS_A_BARE_STRING})
            self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_invalid_package_json_shapes_do_not_raise(self):
        """R1: _package_json iterates data.get("dependencies") / (...
        "devDependencies") directly, the identical hole as the [project]
        pass fixed for I7. A spec-invalid shape must not abort
        classification for the whole repository."""
        for label, text in INVALID_PACKAGE_JSON_SHAPES.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = build_repo(tmp, {"package.json": text})
                self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_package_json_dependencies_as_a_bare_string_is_not_silently_classified(self):
        """The worst of the shapes: a string `dependencies` value never
        raises, so an unguarded pass silently classifies the characters of
        the package name as individual `run` roots -- garbage rather than a
        loud failure. Guarded, the string is rejected as a non-dict and the
        result is empty."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"package.json": PACKAGE_JSON_DEPENDENCIES_IS_A_BARE_STRING})
            self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_invalid_cargo_shapes_do_not_raise(self):
        """R1: _cargo iterates data.get("dependencies") / ("dev-dependencies")
        directly, the identical hole as the [project] pass fixed for I7. A
        spec-invalid shape must not abort classification for the whole
        repository."""
        for label, text in INVALID_CARGO_SHAPES.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = build_repo(tmp, {"Cargo.toml": text})
                self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_cargo_dependencies_as_a_bare_string_is_not_silently_classified(self):
        """The worst of the shapes: a string `dependencies` value never
        raises, so an unguarded pass silently classifies the characters of
        the package name as individual `run` roots -- garbage rather than a
        loud failure. Guarded, the string is rejected as a non-dict and the
        result is empty."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"Cargo.toml": CARGO_DEPENDENCIES_IS_A_BARE_STRING})
            self.assertEqual(pkglifecycle.classify_roots(Path(root)), {})

    def test_repo_nested_under_a_skip_dir_name_is_still_walked(self):
        """repowalk's EXCLUDE_DIRS must be tested against the path relative to
        the scanned root, not the absolute path: a checkout under /build/ or
        /target/ (or any ancestor named like an EXCLUDE_DIRS entry) must not silently prune
        the whole walk and no-op the feature."""
        with tempfile.TemporaryDirectory() as tmp:
            nested = Path(tmp) / "build" / "myrepo"
            root = build_repo(nested, {"pyproject.toml": PYPROJECT})
            roots = pkglifecycle.classify_roots(Path(root))["pyproject.toml"]
            self.assertEqual(roots["pyyaml"], "run")
            self.assertEqual(roots["pytest"], "build")


class TestPropagate(unittest.TestCase):
    """Edge direction is load-bearing: {parent: A, child: B} means A is a
    dependency of B. Inverting it inverts every classification silently."""

    ARTIFACTS: ClassVar = [
        {"id": "a1", "name": "pytest"},
        {"id": "a2", "name": "pluggy"},
        {"id": "a3", "name": "pyyaml"},
        {"id": "a4", "name": "shared"},
    ]
    # pluggy is a dependency of pytest; shared is a dependency of pyyaml
    RELS: ClassVar = [
        {"parent": "a2", "child": "a1", "type": "dependency-of"},
        {"parent": "a4", "child": "a3", "type": "dependency-of"},
    ]

    @staticmethod
    def propagate(roots, artifacts, relationships):
        """Labels by artifact id, with no lockfile: every node is an artifact id."""
        nodes, links, _ = pkglifecycle.graph(artifacts, relationships, {}, [])
        seeds = {life: {a["id"] for a in artifacts if roots.get(a["name"]) == life} for life in ("build", "run")}
        return pkglifecycle.propagate(seeds, artifacts, nodes, links)[0]

    def test_roots_keep_their_own_label_and_pass_it_on(self):
        out = self.propagate({"pytest": "build", "pyyaml": "run"}, self.ARTIFACTS, self.RELS)
        self.assertEqual(out, {"a1": "build", "a2": "build", "a3": "run", "a4": "run"})

    def test_run_wins_when_reachable_from_both(self):
        """A package pulled in by both a dev tool and the app ships."""
        rels = [*self.RELS, {"parent": "a2", "child": "a3", "type": "dependency-of"}]
        out = self.propagate({"pytest": "build", "pyyaml": "run"}, self.ARTIFACTS, rels)
        self.assertEqual(out["a2"], "run")

    def test_unreachable_artifact_defaults_to_run(self):
        """A package syft found that no manifest declares is, absent evidence,
        installed. Guessing build would understate the runtime surface."""
        arts = [*self.ARTIFACTS, {"id": "a9", "name": "mystery"}]
        out = self.propagate({"pytest": "build"}, arts, self.RELS)
        self.assertEqual(out["a9"], "run")

    def test_actions_and_terraform_are_build_whatever_a_manifest_names(self):
        arts = [
            {"id": "g1", "name": "actions/checkout", "type": "github-action"},
            {"id": "g2", "name": "o/r/.github/workflows/x.yml", "type": "github-action-workflow"},
            {"id": "t1", "name": "aws", "type": "terraform"},
            {"id": "n1", "name": "aws", "type": "npm"},
        ]
        out = self.propagate({"aws": "run"}, arts, [])
        self.assertEqual(out, {"g1": "build", "g2": "build", "t1": "build", "n1": "run"})

    def test_non_dependency_of_relationships_are_ignored(self):
        rels = [{"parent": "a2", "child": "a1", "type": "contains"}]
        out = self.propagate({"pytest": "build"}, self.ARTIFACTS, rels)
        self.assertEqual(out["a2"], "run")

    def test_a_cycle_terminates(self):
        rels = [
            {"parent": "a1", "child": "a2", "type": "dependency-of"},
            {"parent": "a2", "child": "a1", "type": "dependency-of"},
        ]
        out = self.propagate({"pytest": "build"}, self.ARTIFACTS, rels)
        self.assertEqual(out["a1"], "build")


class TestWalkUsesRepowalk(unittest.TestCase):
    """_walk shares repowalk's exclusions and .gitignore handling (#116)."""

    PKG = '{"name": "x", "dependencies": {"%s": "1"}}'
    EXCLUDED = (".terraform", "Pods", ".tox", "env")

    def _files(self):
        files = {"package.json": self.PKG % "real"}
        for d in self.EXCLUDED:
            files[f"{d}/package.json"] = self.PKG % f"junk-{d.strip('.').lower()}"
        files["ignored/package.json"] = self.PKG % "junk-ignored"
        files[".gitignore"] = "ignored/\n"
        return files

    def _assert_only_real(self, root):
        self.assertEqual(pkglifecycle.classify_roots(root), {"package.json": {"real": "run"}})

    def test_excluded_and_ignored_dirs_not_classified_in_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, self._files())
            git_init(root)
            self._assert_only_real(root)

    def test_excluded_dirs_not_classified_without_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = self._files()
            del files["ignored/package.json"]
            self._assert_only_real(build_repo(tmp, files))

    def test_unresolved_ecosystems_skip_excluded_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"Pods/Gemfile": "", ".tox/pom.xml": "", "Gemfile": ""})
            self.assertEqual(pkglifecycle.unresolved_ecosystems(root), ["ruby"])


SYFT = {
    "artifacts": [
        {"id": "a1", "name": "pytest", "type": "python"},
        {"id": "a3", "name": "pyyaml", "type": "python"},
    ],
    "artifactRelationships": [],
}


def lifecycle_cli(run_id, *args):
    return script("discover", "pkglifecycle.py", "--run", run_id, *args, cwd=Path(tempfile.gettempdir()))


class TestCli(unittest.TestCase):
    def a_run(self, files, syft=SYFT):
        tmp = Path(tempfile.mkdtemp(prefix="pkglifecycle-"))
        root = build_repo(tmp / "repo", files)
        run = new_run(root)
        if syft is not None:
            install(run, "syft.json", syft)
        return run

    def test_emits_lifecycle_and_unresolved(self):
        run = self.a_run({"pyproject.toml": PYPROJECT, "Gemfile": ""})
        done = lifecycle_cli(run.run_id)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual(out["lifecycle"], {"a1": "build", "a3": "run"})
        self.assertEqual(out["unresolved"], ["ruby"])

    def test_the_path_and_syft_json_forms_are_gone(self):
        run = self.a_run({"pyproject.toml": PYPROJECT})
        for args in (("/tmp",), ("--syft-json", "x.json")):
            with self.subTest(args=args):
                done = lifecycle_cli(run.run_id, *args)
                self.assertEqual(done.returncode, 2)
                self.assertIn("error", json.loads(done.stderr))

    def test_a_run_without_a_sealed_syft_json_exits_2(self):
        run = self.a_run({"pyproject.toml": PYPROJECT}, syft=None)
        done = lifecycle_cli(run.run_id)
        self.assertEqual(done.returncode, 2)
        self.assertIn("syft", json.loads(done.stderr)["error"])

    def test_a_run_value_that_is_not_an_id_exits_2(self):
        for value in ("../x", "", "latest"):
            with self.subTest(value=value):
                self.assertEqual(lifecycle_cli(value).returncode, 2)

    def test_a_syft_json_of_a_tool_format_needs_no_run_id(self):
        run = self.a_run({"pyproject.toml": PYPROJECT})
        self.assertNotIn("run_id", json.loads(runfiles.sealed_path(run, "syft.json").read_text()))

    def test_pkglifecycle_reads_the_runs_syft_and_scan_root(self):
        tmp = Path(tempfile.mkdtemp(prefix="pkglifecycle-"))
        root = git_init(build_repo(tmp / "repo", {"pyproject.toml": PYPROJECT}))
        git_commit_all(root)
        # the working tree now says pytest is a runtime dependency; the commit says it is a dev tool
        (root / "pyproject.toml").write_text(PYPROJECT.replace('"requests"', '"requests", "pytest"'))
        opened = open_run(root, tmp, "--ref", "HEAD")
        scanned = script("discover", "depscan.py", "--run", opened["run_id"], cwd=tmp)
        self.assertEqual(scanned.returncode, 0, scanned.stderr)
        run = runfiles.load_run(opened["run_id"])
        install(run, "syft.json", SYFT)
        done = lifecycle_cli(run.run_id)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["lifecycle"]["a1"], "build")
        # without --ref the same repo reads its working tree
        live = new_run(root)
        install(live, "syft.json", SYFT)
        self.assertEqual(json.loads(lifecycle_cli(live.run_id).stdout)["lifecycle"]["a1"], "run")

    def test_a_ref_run_whose_snapshot_is_missing_exits_2(self):
        tmp = Path(tempfile.mkdtemp(prefix="pkglifecycle-"))
        root = git_init(build_repo(tmp / "repo", {"pyproject.toml": PYPROJECT}))
        git_commit_all(root)
        opened = open_run(root, tmp, "--ref", "HEAD")
        run = runfiles.load_run(opened["run_id"])
        install(run, "syft.json", SYFT)
        done = lifecycle_cli(run.run_id)
        self.assertEqual(done.returncode, 2)
        self.assertIn("depscan.py", json.loads(done.stderr)["error"])


def art(id_, name, path, version="1.0.0", type_="npm"):
    purl = f"pkg:{type_}/{name}@{version}"
    return {
        "id": id_,
        "name": name,
        "version": version,
        "type": type_,
        "purl": purl,
        "locations": [{"path": f"/{path}"}],
    }


def py(id_, name, path, version="1.0.0"):
    return art(id_, name, path, version, "python")


def needs(dependent, dependency):
    return {"parent": dependency, "child": dependent, "type": "dependency-of"}


def manifest(**groups):
    return json.dumps({"name": "example-app", **groups})


def pnpm(importer, snapshots):
    """`importer` is {group: {name: version}}; `snapshots` is {pin: {group: {name: version}}}."""
    lines = ["lockfileVersion: '9.0'", "", "importers:", "", "  .:"]
    for group, names in importer.items():
        lines.append(f"    {group}:")
        for name, version in names.items():
            lines += [f"      '{name}':", "        specifier: '*'", f"        version: {version}"]
    lines += ["", "snapshots:", ""]
    for pin, groups in snapshots.items():
        lines.append(f"  '{pin}':")
        for group, names in groups.items():
            lines.append(f"    {group}:")
            lines += [f"      '{name}': {version}" for name, version in names.items()]
    return "\n".join(lines) + "\n"


def npm(packages):
    return json.dumps({"lockfileVersion": 3, "packages": packages})


def lifecycle_of(files, artifacts, relationships=()):
    run = TestCli().a_run(files, {"artifacts": artifacts, "artifactRelationships": list(relationships)})
    done = lifecycle_cli(run.run_id)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_build_tools_optional_binary_is_build():
    lock = "pnpm-lock.yaml"
    binary = "@esbuild/linux-x64"
    out = lifecycle_of(
        {
            "package.json": manifest(devDependencies={"esbuild": "1"}),
            lock: pnpm(
                {"devDependencies": {"esbuild": "1.0.0"}},
                {"esbuild@1.0.0": {"optionalDependencies": {binary: "1.0.0"}}, f"{binary}@1.0.0": {}},
            ),
        },
        [art("tool", "esbuild", lock), art("bin", binary, lock)],
    )
    assert out["lifecycle"] == {"tool": "build", "bin": "build"}
    assert out["depends_on"] == {"tool": ["bin"]}
    assert (out["declared"], out["first_party"], out["unreached"]) == ([], [], 0)


def test_only_the_resolved_version_is_run():
    lock = "package-lock.json"
    out = lifecycle_of(
        {
            "package.json": manifest(dependencies={"site": "1"}, devDependencies={"JSONStream": "1"}),
            lock: npm(
                {
                    "": {"dependencies": {"site": "1"}, "devDependencies": {"JSONStream": "1"}},
                    "node_modules/site": {"version": "1.0.0", "dependencies": {"css": "6"}},
                    "node_modules/site/node_modules/css": {"version": "6.0.0"},
                    "node_modules/JSONStream": {"version": "1.0.0", "dependencies": {"css": "7"}},
                    "node_modules/css": {"version": "7.0.0"},
                }
            ),
        },
        [
            art("site", "site", lock),
            art("json", "JSONStream", lock),
            art("css6", "css", lock, "6.0.0"),
            art("css7", "css", lock, "7.0.0"),
        ],
    )
    assert out["lifecycle"] == {"site": "run", "json": "build", "css6": "run", "css7": "build"}
    assert out["unreached"] == 0


def test_two_lockfiles_do_not_share_links():
    web, api = "web/package-lock.json", "api/package-lock.json"

    def lock(group, lib_needs):
        return npm(
            {
                "": {group: {"lib": "1"}},
                "node_modules/lib": {"version": "1.0.0", "dependencies": dict.fromkeys(lib_needs, "1")},
                "node_modules/child": {"version": "1.0.0"},
                "node_modules/helper": {"version": "1.0.0"},
            }
        )

    child = art("child", "child", web)
    child["locations"].append({"path": f"/{api}"})
    out = lifecycle_of(
        {
            "web/package.json": manifest(devDependencies={"lib": "1"}),
            web: lock("devDependencies", ["child", "helper"]),
            "api/package.json": manifest(dependencies={"lib": "1"}),
            api: lock("dependencies", ["child"]),
        },
        [
            art("web-lib", "lib", web),
            art("api-lib", "lib", api),
            art("web-helper", "helper", web),
            art("api-helper", "helper", api),
            child,
        ],
    )
    # api's lib does not need helper, so web's link does not reach api's helper and api's does not reach web's
    assert out["lifecycle"] == {
        "web-lib": "build",
        "api-lib": "run",
        "web-helper": "build",
        "api-helper": "run",
        "child": "run",
    }
    assert out["depends_on"] == {"api-lib": ["child"], "web-lib": ["child", "web-helper"]}
    assert out["unreached"] == 1  # api-helper


def test_a_manifest_never_labels_another_projects_lockfile():
    out = lifecycle_of(
        {
            "api/pyproject.toml": '[project]\nname = "api"\ndependencies = ["requests"]\n',
            "tools/pyproject.toml": '[project]\nname = "tools"\n[dependency-groups]\ndev = ["requests"]\n',
            "tools/uv.lock": "",
        },
        [py("r", "requests", "tools/uv.lock")],
    )
    assert out["lifecycle"] == {"r": "build"}
    assert out["declared"] == [
        {"name": "requests", "lifecycle": "run", "ecosystem": "python", "evidence": "api/pyproject.toml:3"}
    ]


def test_only_the_pinned_version_is_direct():
    lock = "package-lock.json"
    wanted = {"site": "1", "css": "7"}
    out = lifecycle_of(
        {
            "package.json": manifest(dependencies=wanted),
            lock: npm(
                {
                    "": {"dependencies": wanted},
                    "node_modules/site": {"version": "1.0.0", "dependencies": {"css": "6"}},
                    "node_modules/site/node_modules/css": {"version": "6.0.0"},
                    "node_modules/css": {"version": "7.0.0"},
                }
            ),
        },
        [art("site", "site", lock), art("css6", "css", lock, "6.0.0"), art("css7", "css", lock, "7.0.0")],
    )
    assert out["direct"] == ["css7", "site"]


def test_an_indirect_go_requirement_is_not_direct():
    text = "module example.com/app\nrequire (\n\texample.com/a v1.0.0\n\texample.com/b v1.0.0 // indirect\n)\n"
    arts = [art(i, f"example.com/{i}", "go.mod", type_="go-module") for i in ("a", "b")]
    assert lifecycle_of({"go.mod": text}, arts)["direct"] == ["a"]


def test_a_requirements_file_pin_is_direct():
    reqs = "requirements.txt"
    out = lifecycle_of({reqs: "aa==1.0\nbb==1.0\n"}, [py("a", "aa", reqs), py("b", "bb", reqs)])
    assert out["direct"] == ["a", "b"]


def test_only_package_names_are_declared():
    long = "x" * 215
    requirements = [
        "https://user:hunter@example.com/x.whl",
        "https://example.com/y.whl",
        "see the docs",
        "hunter@example.com",
        "ok>=1",
        "named @ https://user:hunter@example.com/n",
    ]
    pyproject = f'[project]\nname = "x"\ndependencies = {json.dumps(requirements)}\n'
    pyproject += '[dependency-groups]\ndev = [{include-group = "other"}]\n'
    out = lifecycle_of(
        {
            "py/pyproject.toml": pyproject,
            "web/package.json": manifest(dependencies={"hunter@example.com": "1"}),
            "req/requirements.txt": f"hunter@example.com\n{long}\nfine\n",
        },
        [],
    )
    assert [d["name"] for d in out["declared"]] == ["named", "ok", "fine"]
    assert out["declared_left_out"] == 6
    assert "hunter" not in json.dumps(out)


def test_python_manifests_that_are_not_read_are_named():
    lone = {"lib/setup.py": "", "lib/setup.cfg": ""}
    described = {
        "api/setup.py": "",
        "api/pyproject.toml": '[project]\nname = "api"\ndependencies = ["aa"]\n',
        "web/Pipfile": "",
        "web/Pipfile.lock": "{}",
        "job/setup.cfg": "",
        "job/requirements.txt": "",
    }
    assert lifecycle_of(described, [])["unresolved"] == []
    assert lifecycle_of({**described, **lone}, [])["unresolved"] == ["setup.cfg", "setup.py"]


@pytest.mark.parametrize("lock", ["uv.lock", "requirements.txt"])
def test_a_development_extra_is_build_only(lock):
    pyproject = """[project]
name = "x"
dependencies = ["core"]
[project.optional-dependencies]
dev = ["linter", "core", "both"]
Tests = ["runner"]
postgres = ["driver", "both"]
"""
    names = ["core", "linter", "runner", "driver", "both"]
    pins = "".join(f"{name}==1.0\n" for name in names) if lock == "requirements.txt" else ""
    out = lifecycle_of({"pyproject.toml": pyproject, lock: pins}, [py(name, name, lock) for name in names])
    assert out["lifecycle"] == {"core": "run", "linter": "build", "runner": "build", "driver": "run", "both": "run"}
    unpinned = lifecycle_of({"pyproject.toml": pyproject}, [])["declared"]
    assert {d["name"]: d["lifecycle"] for d in unpinned} == out["lifecycle"]


def test_requirements_via_links_carry_labels():
    reqs = "requirements.txt"
    out = lifecycle_of(
        {
            "pyproject.toml": '[project]\nname = "x"\n[dependency-groups]\ndev = ["Test_Runner"]\n',
            reqs: "plugin-base==1.0.0\n    # via test-runner\ntest-runner==1.0.0\n",
        },
        [py("t", "test-runner", reqs), py("p", "plugin-base", reqs)],
    )
    assert out["lifecycle"] == {"t": "build", "p": "build"}
    assert out["depends_on"] == {"t": ["p"]}
    assert out["declared"] == []


def test_optional_peers_and_sibling_packages_are_not_declared_libraries():
    out = lifecycle_of(
        {
            "a/package.json": json.dumps(
                {
                    "name": "@shop/a",
                    "dependencies": {"@shop/b": "workspace:*"},
                    "devDependencies": {"Linter": "1"},
                    "peerDependencies": {"wanted": "1", "extra": "1"},
                    "peerDependenciesMeta": {"extra": {"optional": True}},
                }
            ),
            "b/package.json": json.dumps({"name": "@shop/b"}),
            "go.mod": GO_MOD,
            "Cargo.toml": CARGO,
        },
        [],
    )
    # go.mod and Cargo.toml are syft's to list
    assert [(d["name"], d["lifecycle"], d["ecosystem"], d["evidence"]) for d in out["declared"]] == [
        ("Linter", "build", "npm", "a/package.json:1"),
        ("wanted", "run", "npm", "a/package.json:1"),
    ]


def test_an_aliased_dependency_labels_the_package_it_names():
    lock = "pnpm-lock.yaml"
    out = lifecycle_of(
        {
            "package.json": manifest(
                dependencies={"site": "1", "gone": "npm:unlisted@1"}, devDependencies={"codec": "npm:fastcodec@^2"}
            ),
            lock: pnpm(
                {
                    "dependencies": {"site": "1.0.0", "gone": "unlisted@1.0.0"},
                    "devDependencies": {"codec": "fastcodec@2.0.0"},
                },
                {"site@1.0.0": {"dependencies": {"codec": "1.0.0"}}, "codec@1.0.0": {}, "fastcodec@2.0.0": {}},
            ),
        },
        [art("site", "site", lock), art("codec", "codec", lock), art("fast", "fastcodec", lock, "2.0.0")],
    )
    assert out["lifecycle"] == {"site": "run", "codec": "run", "fast": "build"}
    assert (out["declared"], out["unreached"]) == ([], 0)


def test_unreached_counts_what_no_manifest_leads_to():
    lock = "package-lock.json"
    out = lifecycle_of(
        {
            "package.json": manifest(),
            lock: npm({"": {}, "node_modules/stray": {"version": "1.0.0"}}),
        },
        [art("s", "stray", lock), {"id": "g", "name": "actions/checkout", "type": "github-action"}],
    )
    assert out["lifecycle"] == {"s": "run", "g": "build"}
    assert out["unreached"] == 1


def test_the_projects_own_packages_are_first_party():
    uv, lock = "api/uv.lock", "web/package-lock.json"
    out = lifecycle_of(
        {
            "api/pyproject.toml": '[project]\nname = "My_Api"\ndependencies = ["requests"]\n',
            uv: "",
            "web/package.json": manifest(),
            lock: npm(
                {
                    "": {"name": "example-app", "workspaces": ["core"]},
                    "node_modules/@shop/core": {"resolved": "core", "link": True},
                    "core": {"name": "@shop/core", "version": "1.0.0"},
                }
            ),
        },
        [py("api", "my-api", uv), py("r", "requests", uv), art("core", "@shop/core", lock)],
        [needs("api", "r")],
    )
    assert out["first_party"] == ["api", "core"]
    assert out["depends_on"] == {}
    assert out["unreached"] == 0


def test_a_manifest_labels_only_artifacts_of_its_own_ecosystem():
    crate = art("crate", "uuid", "Cargo.lock", type_="rust-crate")
    out = lifecycle_of({"web/package.json": manifest(devDependencies={"uuid": "1"})}, [crate])
    assert out["lifecycle"] == {"crate": "run"}
    assert [d["name"] for d in out["declared"]] == ["uuid"]


def test_declared_names_are_the_packages_they_name():
    out = lifecycle_of(
        {
            "package.json": json.dumps({"dependencies": {"codec": "npm:fastcodec@^2", "@shop/x": "npm:@shop/y@1"}}),
            "py/pyproject.toml": '[project]\nname = "x"\ndependencies = ["aa@ https://example.com/a", "bb(>=1)"]\n',
        },
        [],
    )
    assert [d["name"] for d in out["declared"]] == ["@shop/y", "fastcodec", "aa", "bb"]


def test_unpinned_requirements_are_declared():
    text = """\
# a comment
-r base.txt
--index-url https://example.com/simple

Flask>=2.0  # trailing comment
requests
pinned==1.0 \\
    --hash=sha256:00
codec[fast] @ https://example.com/codec.tar.gz
https://example.com/other.tar.gz
git+https://example.com/repo.git
./local/dir
vendor/thing
thing-1.0-py3-none-any.whl
"""
    out = lifecycle_of({"requirements.txt": text}, [])
    assert [(d["name"], d["lifecycle"], d["ecosystem"], d["evidence"]) for d in out["declared"]] == [
        ("Flask", "run", "python", "requirements.txt:5"),
        ("requests", "run", "python", "requirements.txt:6"),
        ("codec", "run", "python", "requirements.txt:9"),
    ]


def test_a_requirement_already_listed_elsewhere_is_not_declared_again():
    lock = "requirements-lock-requirements.txt"
    out = lifecycle_of(
        {
            "pyproject.toml": '[project]\nname = "My_App"\ndependencies = ["requests"]\n',
            "requirements.txt": "Requests\nmy-app\nlocked_one\nextra\n",
            lock: "locked-one==1.0\n",
        },
        [py("l", "locked-one", lock)],
    )
    assert [(d["name"], d["evidence"]) for d in out["declared"]] == [
        ("requests", "pyproject.toml:3"),
        ("extra", "requirements.txt:4"),
    ]


def test_a_compiled_pin_only_other_pins_ask_for_is_not_direct():
    reqs = "requirements.txt"
    text = """\
asked==1.0
    # via -r requirements.in
both==1.0
    # via
    #   asked
    #   my-app (pyproject.toml)
needed==1.0
    # via
    #   -c constraints.txt
    #   asked
plain==1.0
"""
    names = ["asked", "both", "needed", "plain"]
    out = lifecycle_of({reqs: text}, [py(name, name, reqs) for name in names])
    assert out["direct"] == ["asked", "both", "plain"]


def test_a_pipfile_says_what_is_direct_and_what_is_build():
    pipfile = '[packages]\nweb = "*"\nhere = {path = ".", editable = true}\n\n[dev-packages]\n"Test.Runner" = "==1"\n'
    lock = "Pipfile.lock"
    arts = [py("w", "web", lock), py("d", "deep", lock)]  # syft lists only the `default` section
    out = lifecycle_of({"Pipfile": pipfile, lock: "{}"}, arts)
    assert (out["direct"], out["lifecycle"]) == (["w"], {"w": "run", "d": "run"})
    assert [(d["name"], d["lifecycle"]) for d in out["declared"]] == [("Test.Runner", "build")]
    unlocked = lifecycle_of({"Pipfile": pipfile}, [])
    assert [(d["name"], d["lifecycle"], d["evidence"]) for d in unlocked["declared"]] == [
        ("web", "run", "Pipfile:2"),
        ("Test.Runner", "build", "Pipfile:6"),
    ]
    assert unlocked["unresolved"] == []


def test_a_wildcard_is_declared_and_a_continued_pin_is_not():
    text = "Django==4.2.*\nflask \\\n    ==2.0\nrequests== \\\n 2.0\nloose \\\n  >=1\n"
    out = lifecycle_of({"requirements.txt": text}, [])
    assert [(d["name"], d["evidence"]) for d in out["declared"]] == [
        ("Django", "requirements.txt:1"),
        ("loose", "requirements.txt:6"),
    ]


def test_uv_workspace_members_are_first_party():
    lock = "uv.lock"
    out = lifecycle_of(
        {lock: '[manifest]\nmembers = ["app", "core_lib"]\n'},
        [py("a", "app", lock), py("c", "core-lib", lock), py("r", "requests", lock)],
    )
    assert out["first_party"] == ["a", "c"]


def test_only_the_crate_version_the_lock_resolved_is_direct():
    cargo = '[package]\nname = "app"\n\n[dependencies]\nrand = "0.8"\nserde = "1"\n'
    lock = '[[package]]\nname = "app"\nversion = "0.1.0"\ndependencies = ["rand 0.8.5", "serde"]\n'
    crates = [("rand", "0.8.5"), ("rand", "0.7.3"), ("serde", "1.0.0")]
    for name, version in crates:
        lock += f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = "registry"\n'
    arts = [art(f"{n} {v}", n, "Cargo.lock", v, "rust-crate") for n, v in crates]
    out = lifecycle_of({"Cargo.toml": cargo, "Cargo.lock": lock}, arts)
    assert out["direct"] == ["rand 0.8.5", "serde 1.0.0"]


if __name__ == "__main__":
    unittest.main()
