"""imagescan.py writes the OS packages of a named image as the run's syft-image.json (#206)."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, call

import imagescan
import runfiles
from validate import CONTRACTS, validate

CONTRACT = CONTRACTS / "synthesis.schema.json"
SCRIPT = Path(__file__).resolve().parents[1] / "discover" / "scripts" / "imagescan.py"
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
    argv, out, cwd = tmp_path / "argv", tmp_path / "out", tmp_path / "cwd"
    fake = bin_dir / "syft"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def answer(output=SCAN, code=0, error=""):
        out.write_text(output if isinstance(output, str) else json.dumps(output), encoding="utf-8")
        fake.write_text(
            f"#!/bin/sh\npwd -P > '{cwd}'\nprintf '%s\\n' \"$@\" > '{argv}'\n"
            f"cat '{out}'\nprintf '{error}' >&2\nexit {code}\n",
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
    assert args == ["scan", "--from", "docker,podman,registry", "--output", "syft-json", REF]
    path = str(runfiles.sealed_path(run, "syft-image.json"))
    assert json.loads(out) == {"path": path, "ref": REF, "digest": DIGEST, "packages": 2}
    document = runfiles.read_json(run, "syft-image.json")
    assert (document["ref"], document["digest"]) == (REF, DIGEST)
    assert [(p["ecosystem"], p["name"], p["depends_on"]) for p in document["packages"]] == [
        ("apk", "demo-shell", ["libdemo"]),
        ("apk", "libdemo", []),
    ]


def test_syft_runs_in_the_runs_scratch_not_where_the_script_was_started(syft):
    argv = syft()
    run, (code, _, err) = scan(REF)
    assert code == 0, err
    started_in = Path(argv.with_name("cwd").read_text(encoding="utf-8").strip())
    assert started_in == runfiles.scratch(run, "package").resolve()


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (
            "GET https://bob:hunter@reg.example/v2/ and http://hunter@b.example/: denied",
            "GET https://reg.example/v2/ and http://b.example/: denied",
        ),
        ("GET https://bob:hun/ter@reg.example/v2/: denied", "[redacted]@reg.example/v2/: denied"),
        ("GET https://bob:hun@ter@reg.example/v2/: denied", "[redacted]@reg.example/v2/: denied"),
        ("pull bob:hun ter@reg.example/x: denied", "[redacted]@reg.example/x: denied"),
        ("Get //bob:hunter@reg.example/v2/: EOF", "[redacted]@reg.example/v2/: EOF"),
        (
            "Get http://r.example/t?token=hunter&sig=hunter: 401",
            "Get http://r.example/t?token=[redacted]&sig=[redacted] 401",
        ),
        ('got {"access_token": "hunter two"}', 'got {"access_token": [redacted]}'),
        ("Authorization: Bearer hunter.x; password : hunter", "Authorization: [redacted] password : [redacted]"),
        (f"no base/shop@{DIGEST} here", f"no base/shop@{DIGEST} here"),
    ],
)
def test_no_password_or_token_is_repeated(syft, line, shown):
    syft(code=1, error=line)
    _, (code, _, err) = scan(REF)
    assert code == 2 and json.loads(err)["error"] == f"syft exited 1: {shown}"


@pytest.mark.parametrize(
    ("kind", "name", "version"),
    [
        ("apk", "libstdc++", "14.2.0-r4"),
        ("apk", ".build-deps", "20240101.120000"),
        ("deb", "g++-12", "1:2.3-4+deb12u1~bpo"),
        ("rpm", "perl-Foo_bar", "0:1.2-3.el9"),
        ("rpm", "libdemo", "1.0^20200101git1a2b-1.fc40"),
    ],
)
def test_real_name_and_version_forms_are_listed(syft, kind, name, version):
    syft(output={**SCAN, "artifacts": [{**artifact("1", name, kind), "version": version}]})
    run, (code, _, err) = scan(REF)
    assert code == 0, err
    assert [(p["name"], p["version"]) for p in runfiles.read_json(run, "syft-image.json")["packages"]] == [
        (name, version)
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "lib;demo"),
        ("name", ".hidden-deb"),
        ("version", "1.0,--x"),
        ("purl", ""),
        ("purl", 'pkg:apk/demo/libdemo@1.0"><b>'),
        ("purl", "pkg:deb/demo/libdemo@1.0"),
    ],
)
def test_what_is_no_os_package_is_refused(syft, field, value):
    kind = "deb" if value == ".hidden-deb" else "apk"
    syft(output={**SCAN, "artifacts": [{**artifact("1", "libdemo", kind), field: value}]})
    run, (code, _, err) = scan(REF)
    assert code == 2 and "syft output" in json.loads(err)["error"] and not written(run)


def test_too_many_packages_are_refused(syft, monkeypatch):
    syft()
    monkeypatch.setattr(imagescan, "MAX_PACKAGES", 1)
    run, (code, _, err) = scan(REF)
    assert code == 2 and "more than 1 packages" in json.loads(err)["error"] and not written(run)


def test_a_link_never_joins_two_ecosystems(syft):
    syft(output={**SCAN, "artifacts": [artifact("1", "libdemo", "apk"), artifact("2", "demo-shell", "deb")]})
    run, (code, _, err) = scan(REF)
    assert code == 0, err
    assert [p["depends_on"] for p in runfiles.read_json(run, "syft-image.json")["packages"]] == [[], []]


@pytest.mark.parametrize(
    ("field", "value"), [("ref", "-o=x"), ("ref", "a b"), ("ref", "demo:1\n"), ("digest", "sha256:short")]
)
def test_the_contract_takes_only_what_the_script_takes(field, value):
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))["properties"]["scanned_image"]
    image = {"ref": REF, "digest": DIGEST}
    assert validate(image, schema) == []
    assert validate({**image, field: value}, schema) != []


def test_a_second_scan_in_a_run_is_refused_before_syft_runs(syft):
    argv = syft()
    run, (code, _, err) = scan(REF)
    assert code == 0, err
    argv.unlink()
    code, _, err = call(imagescan, run.run_id, f"--image={REF}")
    message = json.loads(err)["error"]
    assert code == 2 and "start a new run" in message and "force" not in message
    assert not argv.exists()


def test_a_scan_whose_copy_cannot_be_written_keeps_the_reason_and_the_remedy(syft):
    syft()
    run = build_run()
    runfiles.load_run(run.run_id, script=SCRIPT)  # what a scan writes in the run directory before its document
    runfiles.scratch(run, "package")
    run.directory.chmod(0o500)
    try:
        code, _, err = call(imagescan, run.run_id, f"--image={REF}")
    finally:
        run.directory.chmod(0o700)
    message = json.loads(err)["error"]
    assert code == 2 and "start a new run" not in message
    assert "is not stored" in message and "could not be written" in message and "retry" in message


def test_a_scan_that_starts_while_another_runs_never_mixes_their_images(syft, tmp_path):
    syft()
    run = build_run()
    docs = {name: json.dumps({**SCAN, "artifacts": [artifact("1", name)]}) for name in ("first", "second")}
    fake = tmp_path / "bin" / "syft"
    # `second` is mid-scan when `first` starts, and prints after `first` has printed and before it has been read.
    fake.write_text(
        f"""#!{sys.executable}
import pathlib, sys, time
here, ref = pathlib.Path({str(tmp_path)!r}), sys.argv[-1]

def wait(name):
    for _ in range(500):
        if (here / name).exists():
            return
        time.sleep(0.01)

if ref == "second":
    (here / "started").touch()
    wait("release")
print({docs!r}[ref], flush=True)
if ref == "second":
    (here / "printed").touch()
    wait("finish")
else:
    (here / "release").touch()
    wait("printed")
""",
        encoding="utf-8",
    )
    command = [sys.executable, str(SCRIPT), "--run", run.run_id, "--image=second"]
    other = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(500):
        if (tmp_path / "started").exists():
            break
        other.poll()
        time.sleep(0.01)
    code, _, err = call(imagescan, run.run_id, "--image=first")
    (tmp_path / "finish").touch()
    _, other_err = other.communicate(timeout=10)
    assert code == 0, err
    document = runfiles.read_json(run, "syft-image.json")
    assert (document["ref"], [p["name"] for p in document["packages"]]) == ("first", ["first"])
    message = json.loads(other_err)["error"]
    assert other.returncode == 2 and "start a new run" in message and "force" not in message
    assert not list(runfiles.scratch(run, "package").iterdir())


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (
            "WARN old\\n[0001] ERROR \\033[31mcould not determine source:\\n  - docker: not found\\033[0m\\n",
            "[0001] ERROR could not determine source: - docker: not found",
        ),
        ("token=" + "h" * imagescan.STDERR_TAIL, "it printed no error"),  # the cut removed the secret's name
    ],
)
def test_the_reason_syft_gives_is_shown(syft, error, shown):
    syft(code=1, error=error)
    _, (code, _, err) = scan(REF)
    assert code == 2 and json.loads(err)["error"] == f"syft exited 1: {shown}"


def gone(pid):
    for _ in range(500):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.01)
    return False


@pytest.mark.parametrize("stopped_by", ["timeout", signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_what_syft_started_does_not_outlive_the_scan(syft, tmp_path, monkeypatch, stopped_by):
    syft()
    child = tmp_path / "child"
    (tmp_path / "bin" / "syft").write_text(
        f"#!/bin/sh\nsleep 60 &\necho $! > '{child}.new'\nmv '{child}.new' '{child}'\nwait\n", encoding="utf-8"
    )
    if stopped_by == "timeout":
        monkeypatch.setattr(imagescan, "TIMEOUT", 2)
        _, (code, _, err) = scan(REF)
        assert code == 2 and "did not finish" in json.loads(err)["error"]
    else:
        command = [sys.executable, str(SCRIPT), "--run", build_run().run_id, f"--image={REF}"]
        script = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # a shell's background job ignores SIGINT, and a child would inherit that
            preexec_fn=lambda: signal.signal(stopped_by, signal.SIG_DFL),
        )
        for _ in range(1000):
            if child.exists():
                break
            time.sleep(0.01)
        script.send_signal(stopped_by)
        assert script.wait(timeout=30) != 0
    assert gone(int(child.read_text(encoding="utf-8")))


def test_a_syft_that_does_not_finish_is_killed_and_nothing_is_written(syft, tmp_path, monkeypatch):
    syft()
    (tmp_path / "bin" / "syft").write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    monkeypatch.setattr(imagescan, "TIMEOUT", 0.2)
    run, (code, _, err) = scan(REF)
    assert code == 2 and "did not finish" in json.loads(err)["error"] and not written(run)


@pytest.mark.parametrize(("field", "value"), [("name", "a b"), ("version", "1\n2"), ("purl", "pkg:apk/a\x1b[2J")])
def test_whitespace_and_control_characters_are_refused(syft, field, value):
    syft(output={**SCAN, "artifacts": [{**artifact("1", "libdemo"), field: value}]})
    run, (code, _, err) = scan(REF)
    assert code == 2 and "syft output" in json.loads(err)["error"] and not written(run)


@pytest.mark.parametrize("ref", ["-o=x", "--help", "dir:/etc", "a b", "alpine;id", "$(id)", ""])
def test_what_is_not_an_image_reference_is_refused(syft, ref):
    argv = syft()
    run, (code, _, err) = scan(ref)
    assert code == 2 and "not an image reference" in json.loads(err)["error"]
    assert not argv.exists() and not written(run)


@pytest.mark.parametrize(
    "answer",
    [
        {"code": 1, "error": "x" * 5000},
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
        assert message == "syft exited 1: " + "x" * imagescan.MAX_REASON
