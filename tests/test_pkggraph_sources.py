# tests/test_pkggraph_sources.py
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from pkggraphlib.packages import MAX_BYTES, Package, Profile, match_key
from pkggraphlib.sources import contain, read_imports, trace


def profile(id_, ecosystem, *pins, own=None):
    """A profile pinning `pins`, each `name` or `name@version`."""
    packages = {}
    for pin in pins:
        name, _, version = pin.rpartition("@") if "@" in pin[1:] else (pin, "", "1")
        package = Package(f"pkg:{ecosystem}/{name}@{version}", name, version)
        packages.setdefault(match_key(ecosystem, name), []).append(package)
    return Profile(id_, ecosystem, packages, "unavailable", own=frozenset([own] if own else ()))


def run(root, files, *profiles):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    return trace(root, sorted(files), {p.id: p for p in profiles})


def found(edges):
    """(file, package name, profile) -> evidence."""
    return {
        (e["from"].removeprefix("file:"), e["to"].split("/", 1)[1].rsplit("@", 1)[0], e["profile"]): e["evidence"]
        for e in edges
    }


def test_python_imports(tmp_path):
    text = "import a.b\nfrom c import d\nfrom . import x\nimport json\nfrom .y import z\n\ndef f():\n    import e\n"
    assert read_imports(text, "python") == [("a.b", 1), ("c", 2), ("e", 8)]
    source = "\ufeffimport a.b\nimport example_client\n"
    edges, counts = run(tmp_path, {"m.py": source}, profile("uv.lock", "python", "a", "Example.Client"))
    assert found(edges) == {("m.py", "a", "uv.lock"): ["m.py:1"], ("m.py", "Example.Client", "uv.lock"): ["m.py:2"]}
    assert edges[0] == {
        "from": "file:m.py",
        "to": "pkg:python/Example.Client@1",
        "kind": "imports",
        "profile": "uv.lock",
        "evidence": ["m.py:2"],
    }
    assert counts == {}


def test_a_python_module_that_may_be_first_party_gives_no_edge(tmp_path):
    files = {
        "app/main.py": "import beside\nimport rooted\nimport sourced\nimport far\nimport local\nimport pkg.sub\n",
        "app/beside.py": "",
        "rooted/__init__.py": "",
        "src/sourced.py": "",
        "other/far.py": "",
        "other/local.py": "",
        "tools/pkg/sub.py": "",
    }
    edges, counts = run(tmp_path, files, profile("uv.lock", "python", "beside", "rooted", "sourced", "far"))
    assert list(found(edges)) == [("app/main.py", "far", "uv.lock")]
    # The three shadowed pins are ambiguous and counted; unpinned modules of the repo are first-party and are not.
    assert counts == {"unmatched:python": 3}


def test_go_imports(tmp_path):
    text = (
        'package x\nimport "example.com/a/v2/x"\nimport al "example.com/b"\nimport _ "example.com/c/d"\n'
        'import (\n\t"fmt"\n\t// "example.com/commented"\n\t. "example.com/e"\n\t"example.com/ab"\n'
        '\t"example.com/app/internal"\n)\nvar s = "example.com/notimport"\n'
    )
    assert read_imports(text, "go") == [
        ("example.com/a/v2/x", 2),
        ("example.com/b", 3),
        ("example.com/c/d", 4),
        ("example.com/e", 8),
        ("example.com/ab", 9),
        ("example.com/app/internal", 10),
    ]
    pins = [f"example.com/{n}" for n in ("a", "a/v2", "b", "c", "e", "app")]
    main = profile("go.mod", "go", "example.com/a", own="example.com/app")
    nested = profile("test/integration/go.mod", "go", *pins, own="example.com/app/test/integration")
    edges, counts = run(tmp_path, {"test/integration/x.go": text}, main, nested)
    assert [name for _, name, _ in found(edges)] == [f"example.com/{n}" for n in ("a/v2", "b", "c", "e")]
    # example.com/ab only: the main module's own path is not counted.
    assert counts == {"unmatched:go": 1}


def test_go_import_forms_and_text_that_only_looks_like_one(tmp_path):
    text = (
        '// Doc: import "example.com/doc"\n/* import "example.com/c"\n*/\npackage x // import "example.com/x"\n'
        'import ("example.com/a")\nimport (\n\tb "example.com/b"\n\t`example.com/raw`)\n'
        'var s = `\nimport "example.com/no"\n`\nimport "example.com/late"\n'
    )
    assert read_imports("\ufeff" + text, "go") == [("example.com/a", 5), ("example.com/b", 7), ("example.com/raw", 8)]


def test_an_alias_and_a_builtin_are_not_unmatched_and_an_alias_is_first_party(tmp_path):
    config = (
        '{ // comment with "quotes"\n"compilerOptions": {"baseUrl": "https://x", /* c */ "paths": {\n'
        '"@app/*": ["./src/app/*"], "exact": ["./e.ts"], "dep": ["./node_modules/dep"], "*": ["types/*"],},},}'
    )
    files = {
        "web/tsconfig.base.json": config,
        "web/a.ts": "import '@app/x'\nimport 'exact'\nimport 'dep'\nimport 'fs/promises'\nimport 'gone'\n",
        "b.ts": "import '@app/x'\n",
        "bad/tsconfig.json": "{",
        "slow/tsconfig.json": '{"a": "' + '\\"' * 200_000,  # hours when each quote restarts the scan
    }
    edges, counts = run(tmp_path, files, profile("yarn.lock", "node", "dep", "exact"))
    assert list(found(edges)) == [("web/a.ts", "dep", "yarn.lock")]
    # gone, and @app outside the config's directory; the bad and the slow config do not parse
    assert counts == {"unmatched:ts": 2, "unparsed": 2}


def test_a_tsconfig_over_the_size_limit_is_counted(tmp_path):
    _, counts = run(tmp_path, {"tsconfig.json": " " * MAX_BYTES + "{}"}, profile("yarn.lock", "node", "dep"))
    assert counts == {"unparsed": 1}


def test_a_name_only_another_profile_pins_is_counted_apart(tmp_path):
    files = {"a.py": "import dep\nimport gone\n", "x/b.go": 'import "example.com/m/sub"\n'}
    profiles = [
        profile("uv.lock", "python", "other"),
        profile("svc/uv.lock", "python", "dep"),
        profile("y/go.mod", "go", "example.com/m"),
    ]
    edges, counts = run(tmp_path, files, *profiles)
    assert edges == []
    assert counts == {"elsewhere:python": 1, "unmatched:python": 1, "elsewhere:go": 1}


def test_js_imports(tmp_path):
    text = (
        "import a from 'a'\n"
        'import type { B } from "b";\n'
        "export * from 'c'\n"
        "import {\n  x,\n} from 'd'\n"
        "import 'e'\n"
        "const f = await import('f')\n"
        'const g = require("g")\n'
        "import s from '@scope/pkg/deep'\n"
        "import p from 'pkg/deep'\n"
        "import r from './rel'\n"
        "import up from '../up'\n"
        "import n from 'node:fs'\n"
        "// import no from 'no'\n"
        " * require('no')\n"
        "export const from = 'no'\n"
    )
    specifiers = [("a", 1), ("b", 2), ("c", 3), ("d", 6), ("e", 7), ("f", 8), ("g", 9)]
    assert read_imports(text, "ts") == [*specifiers, ("@scope/pkg/deep", 10), ("pkg/deep", 11)]
    lock = profile("pnpm-lock.yaml", "node", "a", "@scope/pkg", "pkg")
    edges, counts = run(tmp_path, {"m.ts": text}, lock)
    assert [(name, e) for (_, name, _), e in found(edges).items()] == [
        ("@scope/pkg", ["m.ts:10"]),
        ("a", ["m.ts:1"]),
        ("pkg", ["m.ts:11"]),
    ]
    assert counts == {"unmatched:ts": 6}


def test_the_nearest_directory_with_a_profile_governs(tmp_path):
    files = {"svc/a.py": "import dep\n", "b.py": "import dep\n", "go/c.py": "import dep\n"}
    profiles = [
        profile("uv.lock", "python", "dep@1"),
        profile("svc/uv.lock", "python", "dep@2"),
        profile("go/go.mod", "go", "dep@3"),
    ]
    edges, _ = run(tmp_path, files, *profiles)
    assert [(e["from"], e["to"], e["profile"]) for e in edges] == [
        ("file:b.py", "pkg:python/dep@1", "uv.lock"),
        ("file:go/c.py", "pkg:python/dep@1", "uv.lock"),
        ("file:svc/a.py", "pkg:python/dep@2", "svc/uv.lock"),
    ]
    both = [profile(f"requirements-{n}.txt", "python", "dep") for n in ("dev", "service")]
    edges, counts = run(tmp_path, {"b.py": "import dep\n"}, *both)
    assert [e["profile"] for e in edges] == ["requirements-dev.txt", "requirements-service.txt"]
    assert counts == {}


def test_several_versions_give_no_edge(tmp_path):
    files = {"m.ts": "import t from 'tslib'\n", "package.json": '{"dependencies": {"tslib": "1"}}'}
    edges, counts = run(tmp_path, files, profile("package-lock.json", "node", "tslib@1", "tslib@2"))
    assert edges == []
    assert counts == {"unmatched:ts": 1}


def test_declarations_cite_their_line(tmp_path):
    package_json = (
        '{\n  "scripts": {"vitest": "vitest"},\n  "devDependencies": {\n    "vitest": "1",\n'
        '    "JSONStream": "1"\n  },\n  "resolutions": {"opt": "1"},\n'
        '  "optionalDependencies": {"opt": "1"},\n  "peerDependencies": {"peer": "1"}\n}\n'
    )
    pyproject = (
        '[dependency-groups]\ndev = ["x; extra == \'late\'", {include-group = "late"}]  # "late"\nmore = ["late"]\n'
        '[project]\nkeywords = ["example-client"]\ndependencies = [\n  "example-client-extra>=1",\n  "Example-Client[fast]>=1",\n]\n'
        '[tool.poetry.dependencies]\nidna = "*"\n'
    )
    go_mod = (
        "module example.com/app\n\nrequire example.com/One v1.0.0\n\nrequire (\n\texample.com/two v1.0.0\n"
        "\texample.com/three v1.0.0 // indirect\n)\n\nexclude (\n\texample.com/four v0.1.0\n)\n"
    )
    files = {
        "web/package.json": package_json,
        "pyproject.toml": pyproject,
        "go.mod": go_mod,
        "test/package.json": '{"dependencies": {"vitest": "1"}}',
        "vendor/go.mod": go_mod,
        "gen.go": '// Code generated by x. DO NOT EDIT.\nimport "example.com/two"\n',
        "vendor/v.go": 'import "example.com/two"\n',
    }
    go_pins = [f"example.com/{n}" for n in ("One", "two", "three", "four")]
    edges, counts = run(
        tmp_path,
        files,
        profile("web/pnpm-lock.yaml", "node", "vitest", "JSONStream", "opt", "peer"),
        profile("test/yarn.lock", "node", "vitest"),
        profile("uv.lock", "python", "example-client", "idna", "late"),
        profile("go.mod", "go", *go_pins),
    )
    assert {e["kind"] for e in edges} == {"declares"}
    assert found(edges) == {
        ("go.mod", "example.com/One", "go.mod"): ["go.mod:3"],
        ("go.mod", "example.com/two", "go.mod"): ["go.mod:6"],
        ("pyproject.toml", "example-client", "uv.lock"): ["pyproject.toml:8"],
        ("pyproject.toml", "late", "uv.lock"): ["pyproject.toml:3"],
        ("pyproject.toml", "idna", "uv.lock"): ["pyproject.toml"],
        ("test/package.json", "vitest", "test/yarn.lock"): ["test/package.json:1"],
        ("web/package.json", "JSONStream", "web/pnpm-lock.yaml"): ["web/package.json:5"],
        ("web/package.json", "opt", "web/pnpm-lock.yaml"): ["web/package.json:8"],
        ("web/package.json", "peer", "web/pnpm-lock.yaml"): ["web/package.json:9"],
        ("web/package.json", "vitest", "web/pnpm-lock.yaml"): ["web/package.json:4"],
    }
    assert counts == {}


def test_repeated_imports_are_one_edge_with_every_line(tmp_path):
    text = "import dep\n" + "\n" * 8 + "from dep import x\nimport gone\nfrom gone import y\n"
    edges, counts = run(tmp_path, {"m.py": text}, profile("uv.lock", "python", "dep"))
    assert found(edges) == {("m.py", "dep", "uv.lock"): ["m.py:1", "m.py:10"]}
    assert counts == {"unmatched:python": 1}


def test_unparsable_python_is_counted_not_fatal(tmp_path):
    files = {"bad.py": "import dep\ndef (:\n", "null.py": "import dep\n\x00\n", "ok.py": "import dep\n"}
    files["deep.py"] = "x = " + "-" * 100_000 + "1\n"
    files["big.py"] = "#" * MAX_BYTES + "\nimport dep\n"
    edges, counts = run(tmp_path, files, profile("uv.lock", "python", "dep"))
    assert [e["from"] for e in edges] == ["file:ok.py"]
    assert counts == {"unparsed": 4}


def test_contain_picks_the_nearest_components_and_a_shared_directory_counts_for_each():
    components = [
        {"id": "component:api", "evidence": ["cmd/api/main.go:10", "cmd/api/main.go:9"]},
        {"id": "component:app", "evidence": ["README.md"]},
        {"id": "component:one", "evidence": ["web/a.ts:1"]},
        {"id": "component:two", "evidence": ["web/b.ts:1"]},
    ]
    edges, outside, shared = contain(["README.md", "cmd/api/x.go", "cmd/y.go", "web/deep/z.ts"], components)
    assert edges == [
        {
            "from": "component:api",
            "to": "file:cmd/api/x.go",
            "kind": "contains",
            "evidence": ["cmd/api/main.go:10", "cmd/api/main.go:9"],
        },
        {"from": "component:app", "to": "file:README.md", "kind": "contains", "evidence": ["README.md"]},
        {"from": "component:one", "to": "file:web/deep/z.ts", "kind": "contains", "evidence": ["web/a.ts:1"]},
        {"from": "component:two", "to": "file:web/deep/z.ts", "kind": "contains", "evidence": ["web/b.ts:1"]},
    ]
    assert shared == 1  # web/deep/z.ts
    assert outside == 1  # evidence at the root does not hold cmd/y.go
    assert contain(["cmd/y.go"], components[1:2])[1] == 0  # unless it is the only component
    assert contain(["x.go"], []) == ([], 1, 0)


def test_a_direct_library_pinned_twice_resolves_to_the_manifests_version(tmp_path):
    lock = profile("pnpm-lock.yaml", "node", "tslib@1", "tslib@2")
    lock.direct = {"package.json": {"tslib": ("tslib", "1")}, "web/package.json": {"tslib": ("tslib", "2")}}
    files = {
        "package.json": '{"dependencies": {"tslib": "^1"}}',
        "web/package.json": "{}",
        "web/src/m.ts": "import x from 'tslib'\n",
        "lib/m.ts": "import x from 'tslib'\n",
    }
    edges, counts = run(tmp_path, files, lock)
    assert {(e["from"], e["to"], e["kind"]) for e in edges} == {
        ("file:package.json", "pkg:node/tslib@1", "declares"),
        ("file:web/src/m.ts", "pkg:node/tslib@2", "imports"),
        ("file:lib/m.ts", "pkg:node/tslib@1", "imports"),
    }
    assert counts == {}


def test_an_aliased_name_resolves_to_the_package_it_names_and_never_to_a_namesake(tmp_path):
    lock = profile("pnpm-lock.yaml", "node", "codec@1", "fastcodec@2")
    lock.direct = {"package.json": {"codec": ("fastcodec", "2")}}
    assert lock.resolve("src/m.ts", "codec").name == "fastcodec"
    lock.direct = {"package.json": {"codec": ("unlisted", "2")}}
    assert lock.resolve("src/m.ts", "codec") is None


def test_an_import_of_a_workspace_package_is_first_party(tmp_path):
    lock = profile("package-lock.json", "node")
    lock.own = frozenset({"@shop/core"})
    edges, counts = run(tmp_path, {"web/m.ts": "import x from '@shop/core/util'\n"}, lock)
    assert (edges, counts) == ([], {})
