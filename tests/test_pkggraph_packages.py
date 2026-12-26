# tests/test_pkggraph_packages.py
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from inventorylib.manifests import LOCKFILE_PM
from pkggraphlib.packages import MAX_BYTES, pip_files_without_profile, read_profiles


def art(id_, type_, name, version, *paths):
    return {
        "id": id_,
        "type": type_,
        "name": name,
        "version": version,
        "purl": f"pkg:{type_}/{name}@{version}",
        "locations": [{"path": f"/{p}"} for p in paths],
    }


def rel(dependency, dependent):
    return {"type": "dependency-of", "parent": dependency, "child": dependent}


def read(root, artifacts, relationships=(), files=None):
    """Write `files` plus an empty file for every artifact location not among them, then read the profiles."""
    files = dict(files or {})
    for a in artifacts:
        for location in a["locations"]:
            files.setdefault(location["path"].lstrip("/"), "")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    syft = {"artifacts": artifacts, "artifactRelationships": list(relationships)}
    return read_profiles(syft, root, sorted(files))


def pairs(edges):
    def short(purl):
        return purl.split("/", 1)[1].split("@")[0]

    return {(short(e["from"]), short(e["to"])): e["evidence"] for e in edges}


def py(name, version="1.0", path="requirements.txt"):
    return art(name, "python", name, version, path)


def test_cataloger_edges_point_from_dependent_to_dependency(tmp_path):
    client = py("client", "1.2.3", "uv.lock")
    codec = py("codec", "4.5.6", "uv.lock")
    profiles, edges = read(tmp_path, [client, codec], [rel("codec", "client")])
    assert edges == [
        {
            "from": "pkg:python/client@1.2.3",
            "to": "pkg:python/codec@4.5.6",
            "kind": "depends_on",
            "profile": "uv.lock",
            "evidence": ["uv.lock"],
        }
    ]
    assert (profiles["uv.lock"].ecosystem, profiles["uv.lock"].relationships) == ("python", "cataloger")


def test_an_edge_between_two_lockfiles_is_dropped(tmp_path):
    _, edges = read(tmp_path, [py("client", path="a/uv.lock"), py("codec", path="b/uv.lock")], [rel("codec", "client")])
    assert edges == []


def test_only_known_lockfiles_are_profiles(tmp_path):
    known = ["go.mod", "requirements-dev.txt", *(f"sub/{name}" for name in LOCKFILE_PM)]
    artifacts = [art(p, "go-module", "m", "v1", p) for p in [*known, "server", "site/METADATA"]]
    artifacts.append(art("rpm", "rpm", "r", "1", "x/uv.lock"))
    profiles, _ = read(tmp_path, artifacts)
    assert list(profiles) == sorted(known)
    unlisted = {"artifacts": [art("a", "python", "a", "1", "uv.lock")]}
    assert read_profiles(unlisted, tmp_path, []) == ({}, [])


def test_the_projects_own_package_is_not_a_node(tmp_path):
    cases = [
        ("go/go.mod", "go-module", "go/go.mod", "module example.com/app\n", "example.com/app"),
        ("py/uv.lock", "python", "py/pyproject.toml", '[project]\nname = "Example_App"\n', "example-app"),
        ("js/yarn.lock", "npm", "js/package.json", '{"name": "example-app"}', "example-app"),
    ]
    for lock, type_, manifest, text, own in cases:
        artifacts = [art("own", type_, own, "1", lock), art("dep", type_, "dep", "1", lock)]
        profiles, edges = read(tmp_path, artifacts, [rel("dep", "own"), rel("own", "dep")], {manifest: text})
        assert list(profiles[lock].packages) == ["dep"], lock
        assert edges == [], lock


def test_a_manifest_that_does_not_parse_is_named(tmp_path):
    texts = {"bad": "{", "deep": '{"a":' + "[" * 100_000, "big": " " * (MAX_BYTES + 1), "unnamed": "{}"}
    artifacts = [art(name, "npm", "dep", "1", f"{name}/yarn.lock") for name in texts]
    profiles, _ = read(tmp_path, artifacts, files={f"{name}/package.json": text for name, text in texts.items()})
    assert {p.unreadable for p in profiles.values()} == {
        "bad/package.json",
        "deep/package.json",
        "big/package.json",
        None,
    }


def test_pip_files_syft_skips_are_found(tmp_path):
    files = {
        "requirements-service.lock": "# compiled\nclient==1.0 \\\n",
        "requirements/dev.txt": "codec[fast] == 2.0\n",
        "requirements.txt": "client==1.0\n",
        "uv.lock": "client==1.0\n",
        "notes.txt": "a == b\nsee client==1.0\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    assert pip_files_without_profile(tmp_path, sorted(files)) == ["requirements-service.lock", "requirements/dev.txt"]


VIA = """\
--index-url https://example.invalid/simple
client==1.0 \\
    --hash=sha256:aa \\
    --hash=sha256:bb
    # via
    #   -r requirements.in
    #   example-client
Example_Codec[fast]==1.0 ; python_version >= "3.8"  # via example-client
example-client==1.0
    # via -r requirements.in
idna==1.0 \\
    --hash=sha256:cc  # via client, Example.Codec
pinned-by-c==1.0
    # via -c constraints.txt
unpinned>=1
    # via client
# The following packages are unsafe:
#   client
""".replace("\n", "\r\n")


def test_via_edges_when_the_cataloger_gives_none(tmp_path):
    names = ["client", "example-codec", "example-client", "idna", "pinned-by-c"]
    profiles, edges = read(tmp_path, [py(n) for n in names], files={"requirements.txt": VIA})
    assert pairs(edges) == {
        ("example-client", "client"): ["requirements.txt:7"],
        ("example-client", "example-codec"): ["requirements.txt:8"],
        ("client", "idna"): ["requirements.txt:12"],
        ("example-codec", "idna"): ["requirements.txt:12"],
    }
    assert profiles["requirements.txt"].relationships == "pip-via"


def test_via_ignores_unknown_and_twice_pinned_names(tmp_path):
    text = "codec==1.0  # via nobody, twice\ntwice==1.0  # via codec\ntwice==2.0  # via codec\n"
    artifacts = [py("codec"), py("twice"), art("twice2", "python", "twice", "2.0", "requirements.txt")]
    profiles, edges = read(tmp_path, artifacts, files={"requirements.txt": text})
    assert edges == []
    assert profiles["requirements.txt"].relationships == "unavailable"


def test_cataloger_edges_win_over_via(tmp_path):
    text = "a==1.0\nb==1.0  # via a\nc==1.0\n"
    artifacts = [py("a"), py("b"), py("c")]
    profiles, edges = read(tmp_path, artifacts, [rel("c", "a")], {"requirements.txt": text})
    assert list(pairs(edges)) == [("a", "c")]
    assert profiles["requirements.txt"].relationships == "cataloger"


def test_no_edges_reads_as_unavailable(tmp_path):
    profiles, edges = read(tmp_path, [py("a")], files={"requirements.txt": "a==1.0\n"})
    assert edges == []
    assert profiles["requirements.txt"].relationships == "unavailable"


def test_two_versions_of_a_package_are_two_nodes_and_only_returns_none(tmp_path):
    lock = "package-lock.json"
    artifacts = [art(f"t{v}", "npm", "tslib", v, lock) for v in ("1", "2")]
    artifacts += [art(f"one{i}", "npm", "one", "1", lock) for i in (1, 2)]
    profiles, _ = read(tmp_path, artifacts)
    assert [p.version for p in profiles[lock].packages["tslib"]] == ["1", "2"]
    assert profiles[lock].only("tslib") is None
    assert profiles[lock].only("one").id == "pkg:npm/one@1"
    assert profiles[lock].only("absent") is None


def test_lockfile_links_replace_syfts(tmp_path):
    lock = "package-lock.json"
    text = json.dumps(
        {
            "lockfileVersion": 3,
            "packages": {
                "": {"dependencies": {"client": "1"}},
                "node_modules/client": {"version": "1", "dependencies": {"codec": "1"}},
                "node_modules/codec": {"version": "1"},
                "node_modules/other": {"version": "1"},
                "node_modules/@shop/web": {"resolved": "web", "link": True},
                "web": {"name": "@shop/web", "version": "1"},
            },
        }
    )
    artifacts = [art(n, "npm", n, "1", lock) for n in ("client", "codec", "other", "@shop/web")]
    profiles, edges = read(tmp_path, artifacts, [rel("other", "client")], {lock: text})
    assert pairs(edges) == {("client", "codec"): [lock]}
    profile = profiles[lock]
    assert (profile.relationships, profile.unread, profile.unlisted) == ("lockfile", False, 0)
    assert profile.direct == {"package.json": {"client": ("client", "1")}}
    assert profile.own == {"@shop/web"}
    assert sorted(profile.packages) == ["client", "codec", "other"]


@pytest.mark.parametrize("text", ["{", " " * (MAX_BYTES + 1)])
def test_an_unreadable_lockfile_keeps_syfts_links_and_is_flagged(tmp_path, text):
    lock = "package-lock.json"
    artifacts = [art(n, "npm", n, "1", lock) for n in ("client", "codec")]
    profiles, edges = read(tmp_path, artifacts, [rel("codec", "client")], {lock: text})
    assert list(pairs(edges)) == [("client", "codec")]
    assert (profiles[lock].relationships, profiles[lock].unread) == ("cataloger", True)


def test_a_link_to_a_package_syft_lacks_is_counted(tmp_path):
    lock = "poetry.lock"
    text = (
        '[[package]]\nname = "client"\nversion = "1.0"\n[package.dependencies]\ncodec = "*"\n'
        '[[package]]\nname = "codec"\nversion = "1.0"\n[metadata]\n'
    )
    profiles, edges = read(tmp_path, [py("client", path=lock)], files={lock: text})
    assert edges == []
    assert (profiles[lock].relationships, profiles[lock].unlisted) == ("lockfile", 1)
