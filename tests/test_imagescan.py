"""imagescan.py writes the OS packages of a named image as the run's syft-image.json (#206)."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, call

import imagescan
import runfiles

REF = "registry.example:5000/base/shop:1.2"
DIGEST = "sha256:" + "a" * 64


def artifact(ident, name, kind="apk"):
    return {"id": ident, "name": name, "version": "1.0-r0", "type": kind, "purl": f"pkg:{kind}/demo/{name}@1.0-r0"}


SCAN = {
    "artifacts": [artifact("1", "libdemo"), artifact("2", "demo-shell"), artifact("3", "demo-tool", "binary")],
    "artifactRelationships": [
        {"parent": "1", "child": "2", "type": "dependency-of"},
        {"parent": "2", "child": "3", "type": "dependency-of"},
    ],
    "source": {"metadata": {"repoDigests": [f"base/shop@{DIGEST}"], "manifestDigest": "sha256:" + "b" * 64}},
}


@pytest.fixture
def syft(tmp_path, monkeypatch):
    """A fake `syft` first on PATH; returns a function that sets what it prints and gives the argument file."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv, out = tmp_path / "argv", tmp_path / "out"
    fake = bin_dir / "syft"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def answer(output=SCAN, code=0, error=""):
        out.write_text(output if isinstance(output, str) else json.dumps(output), encoding="utf-8")
        fake.write_text(
            f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{argv}'\ncat '{out}'\nprintf '{error}' >&2\nexit {code}\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        return argv

    return answer


def scan(ref):
    run = build_run()
    return run, call(imagescan, run.run_id, f"--image={ref}")


def written(run):
    return runfiles.sealed_path(run, "syft-image.json").exists()


def test_the_image_is_one_argument_and_its_packages_are_listed(syft):
    argv = syft()
    run, (code, out, err) = scan(REF)
    assert code == 0, err
    args = argv.read_text(encoding="utf-8").splitlines()
    assert args == ["scan", "--from", "docker,podman,registry", "--quiet", "--output", "syft-json", REF]
    path = str(runfiles.sealed_path(run, "syft-image.json"))
    assert json.loads(out) == {"path": path, "ref": REF, "digest": DIGEST, "packages": 2}
    document = runfiles.read_json(run, "syft-image.json")
    assert (document["ref"], document["digest"]) == (REF, DIGEST)
    assert [(p["ecosystem"], p["name"], p["depends_on"]) for p in document["packages"]] == [
        ("apk", "demo-shell", ["libdemo"]),
        ("apk", "libdemo", []),
    ]
    code, _, err = call(imagescan, run.run_id, f"--image={REF}")
    assert code == 2 and "start a new run" in json.loads(err)["error"]


def test_a_folder_scheme_is_not_scanned_as_a_folder(syft):
    argv = syft()
    _, (code, _, err) = scan("dir:foo")
    assert code == 0, err
    assert "--from" in argv.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("ref", ["-o=x", "--help", "dir:/etc", "a b", "alpine;id", "$(id)", ""])
def test_what_is_not_an_image_reference_is_refused(syft, ref):
    argv = syft()
    run, (code, _, err) = scan(ref)
    assert code == 2 and "not an image reference" in json.loads(err)["error"]
    assert not argv.exists() and not written(run)


@pytest.mark.parametrize(
    "answer",
    [
        {"code": 1, "error": "first\\n" + "x" * 600},
        {"output": "not json"},
        {"output": {**SCAN, "source": {"metadata": {"manifestDigest": "sha256:short"}}}},
        {"output": {**SCAN, "artifacts": [artifact("1", "n" * 1001)]}},
    ],
)
def test_a_failing_syft_writes_nothing(syft, answer):
    syft(**answer)
    run, (code, out, err) = scan(REF)
    assert (code, out) == (2, "") and not written(run)
    message = json.loads(err)["error"]
    if "error" in answer:
        assert message.endswith(" " + "x" * 500) and "first" not in message
