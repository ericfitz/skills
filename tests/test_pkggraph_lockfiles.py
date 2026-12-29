# tests/test_pkggraph_lockfiles.py
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from pkggraphlib.lockfiles import parse_lock

PNPM = """\
lockfileVersion: '9.0'

importers:

  .:
    dependencies:
      app:
        specifier: ^1.0.0
        version: 1.0.0
      string-width-cjs:
        specifier: npm:string-width@^4
        version: string-width@4.2.3

  packages/web:
    dependencies:
      '@shop/core':
        specifier: workspace:*
        version: link:../core
    devDependencies:
      'css':
        specifier: ^7.0.0
        version: 7.0.0(app@1.0.0)

packages:

  app@1.0.0:
    resolution: {integrity: sha512-aa}

snapshots:

  app@1.0.0:
    dependencies:
      css: 6.0.0(app@1.0.0)
      string-width-cjs: string-width@4.2.3
      other: '@acme/real@1.0.0(app@1.0.0)'
    optionalDependencies:
      'bin': 2.0.0
    transitivePeerDependencies:
      - css

  'css@6.0.0(app@1.0.0)': {}

  css@7.0.0(app@1.0.0): {}

  bin@2.0.0: {}
"""


def test_pnpm_links_use_exact_versions_and_keep_optional_ones():
    lock = parse_lock("pnpm-lock.yaml", PNPM)
    # An alias links to the real package it names.
    needs = (("css", "6.0.0"), ("bin", "2.0.0"), ("string-width", "4.2.3"), ("@acme/real", "1.0.0"))
    assert lock.links == {(("app", "1.0.0"), pin) for pin in needs}


def test_pnpm_direct_versions_per_manifest():
    lock = parse_lock("front/pnpm-lock.yaml", PNPM)
    assert lock.direct == {
        "front/package.json": {"app": ("app", "1.0.0"), "string-width-cjs": ("string-width", "4.2.3")},
        "front/packages/web/package.json": {"css": ("css", "7.0.0")},
    }
    assert lock.own == {"@shop/core"}


def npm(packages, version=3):
    return parse_lock("package-lock.json", json.dumps({"lockfileVersion": version, "packages": packages}))


def test_npm_finds_the_nested_version_first():
    lock = npm(
        {
            "": {"name": "example-app", "dependencies": {"a": "^1"}, "devDependencies": {"b": "^2"}},
            "node_modules/a": {"version": "1.0.0", "dependencies": {"b": "^1"}, "optionalDependencies": {"gone": "*"}},
            "node_modules/a/node_modules/b": {"version": "1.0.0", "dependencies": {"c": "^1", "alias": "*"}},
            "node_modules/b": {"version": "2.0.0"},
            "node_modules/c": {"version": "1.0.0"},
            "node_modules/alias": {"name": "real", "version": "3.0.0"},
        }
    )
    assert lock.links == {
        (("a", "1.0.0"), ("b", "1.0.0")),
        (("b", "1.0.0"), ("c", "1.0.0")),
        (("b", "1.0.0"), ("real", "3.0.0")),
    }
    assert lock.direct == {"package.json": {"a": ("a", "1.0.0"), "b": ("b", "2.0.0")}}


def test_npm_workspaces_are_the_projects_own():
    lock = npm(
        {
            "": {"workspaces": ["packages/*"]},
            "node_modules/@shop/web": {"resolved": "packages/web", "link": True},
            "node_modules/a": {"version": "1.0.0", "dependencies": {"@shop/web": "*"}},
            "node_modules/b": {"version": "2.0.0"},
            "packages/web": {"name": "@shop/web", "version": "0.1.0", "devDependencies": {"b": "*"}},
            "packages/web/node_modules/b": {"version": "1.0.0"},
        }
    )
    assert lock.own == {"@shop/web"}
    assert lock.links == set()
    assert lock.direct["packages/web/package.json"] == {"b": ("b", "1.0.0")}


POETRY = """\
[[package]]
name = "idna"
version = "3.0"

[package.extras]
all = ["pytest"]

[[package]]
name = "pytest"
version = "8.0"

[[package]]
name = "client"
version = "1.0"

[package.dependencies]
Example_Codec = ">=1"

[[package]]
name = "example-codec"
version = "1.0"

[[package]]
name = "example-codec"
version = "2.0"

[metadata]
lock-version = "2.1"
"""


def test_poetry_extras_are_not_links():
    lock = parse_lock("poetry.lock", POETRY)
    assert lock.links == {(("client", "1.0"), ("example-codec", v)) for v in ("1.0", "2.0")}
    assert lock.direct == {}


def test_npm_peers_are_links_when_installed():
    lock = npm(
        {
            "": {"peerDependencies": {"a": "1"}},
            "node_modules/a": {"version": "1.0.0", "peerDependencies": {"b": "1", "absent": "1"}},
            "node_modules/b": {"version": "1.0.0"},
        }
    )
    assert lock.links == {(("a", "1.0.0"), ("b", "1.0.0"))}
    assert lock.direct == {"package.json": {"a": ("a", "1.0.0")}}


OPTIONAL = """\
[[package]]
name = "client"
version = "1.0"

[package.dependencies]
socks = {version = "*", optional = true}
tls = {version = "*", optional = true}

[package.extras]
Proxy = ["Socks (>=1)"]
secure = ["tls"]

[[package]]
name = "socks"
version = "1.0"

[[package]]
name = "tls"
version = "1.0"

[metadata]
"""


@pytest.mark.parametrize(
    ("project", "asked"),
    [
        ("", []),
        ('[project]\ndependencies = ["client[proxy]>=1"]\n', ["socks"]),
        ('[tool.poetry.dependencies]\nclient = {version = "*", extras = ["secure"]}\n', ["tls"]),
    ],
)
def test_poetry_optional_dependencies_are_links_only_when_an_extra_is_asked_for(project, asked):
    lock = parse_lock("poetry.lock", OPTIONAL, project)
    assert lock.links == {(("client", "1.0"), (name, "1.0")) for name in asked}


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("pnpm-lock.yaml", "lockfileVersion: '6.0'\n\nimporters:\n\n  .: {}\n"),
        ("pnpm-lock.yaml", "lockfileVersion: '9.0'\n"),
        ("pnpm-lock.yaml", PNPM.replace("snapshots:", "<<<<<<< HEAD\nsnapshots:")),
        ("package-lock.json", '{"lockfileVersion": 1, "dependencies": {}}'),
        ("package-lock.json", '{"lockfileVersion": 3, "packages": {"node_modules/a": []}}'),
        ("package-lock.json", "[" * 100_000),
        ("poetry.lock", '[[package]]\nname = "a"\n'),
        *((path, text) for path in ("pnpm-lock.yaml", "package-lock.json", "poetry.lock") for text in ("{", "\x00")),
    ],
)
def test_what_it_cannot_read_is_none(path, text):
    assert parse_lock(path, text) is None


def _hostile_pnpm():
    """One very long snapshot key with many dependencies."""
    deps = "".join(f"      d{i}: 1\n" for i in range(2000))
    head = "lockfileVersion: '9.0'\nimporters:\nsnapshots:\n  "
    return head + "a" * 200_000 + "@1:\n    dependencies:\n" + deps


def _hostile_npm():
    """Many node_modules levels in one key."""
    entry = {"dependencies": {f"d{i}": "1" for i in range(400)}}
    return json.dumps({"lockfileVersion": 3, "packages": {"node_modules/a/" * 8000 + "node_modules/z": entry}})


def _hostile_poetry():
    """One name pinned many times, each needed by many packages."""
    pins = "".join(f'[[package]]\nname = "x"\nversion = "{i}"\n' for i in range(2000))
    needs = "".join(
        f'[[package]]\nname = "p{i}"\nversion = "1"\n[package.dependencies]\nx = "*"\n' for i in range(2000)
    )
    return pins + needs + "[metadata]\n"


@pytest.mark.parametrize(
    ("path", "build"),
    [("pnpm-lock.yaml", _hostile_pnpm), ("package-lock.json", _hostile_npm), ("poetry.lock", _hostile_poetry)],
)
def test_what_is_past_the_limits_is_none(path, build):
    assert parse_lock(path, build()) is None
