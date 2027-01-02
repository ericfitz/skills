"""The run database's contract tables give back the documents they were given (#212)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name / "scripts") for name in ("discover", "test-integration", "test-api-workflows")]

import arazzo_lint
import idmap
import imagescan
import runfiles
import runtables
from chaoslib.inputs import read_profile
from depscanlib.report import build_scan

RUN_ID = runfiles.EXAMPLE_RUN_ID


def example(key: str) -> dict:
    row = runfiles.TABLE[key]
    name = key[: -len(".json")] if row.schema == "discovery" else row.schema
    path = ROOT / row.owner.split(":")[0] / "references" / "contracts" / "examples" / f"{name}.example.json"
    return json.loads(path.read_text(encoding="utf-8"))


CONTRACTS = [key for key, row in runfiles.TABLE.items() if runfiles.is_stored(row) and row.schema]


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    for statement in runtables.SCHEMA:
        connection.execute(statement)
    yield connection
    connection.close()


def same(stored, rebuilt, path="$"):
    """Equal, but for the nulls of nullable fields that were missing."""
    assert type(rebuilt) is type(stored), path
    if isinstance(stored, dict):
        assert set(stored) <= set(rebuilt), path
        assert all(rebuilt[name] is None for name in set(rebuilt) - set(stored)), path
        for name, value in stored.items():
            same(value, rebuilt[name], f"{path}.{name}")
    elif isinstance(stored, list):
        assert len(rebuilt) == len(stored), path
        for at, value in enumerate(stored):
            same(value, rebuilt[at], f"{path}[{at}]")
    else:
        assert rebuilt == stored, path


def round_trip(db, key: str, document: dict) -> dict:
    runtables.load(db, key, document)
    rebuilt = runtables.rebuild(db, key)
    same(document, rebuilt)
    runtables.load(db, key, rebuilt)  # a second store replaces the first
    assert runtables.rebuild(db, key) == rebuilt
    return rebuilt


def test_every_create_statement_makes_its_own_name(db):
    names = [name.lower() for (name,) in db.execute("SELECT name FROM sqlite_master WHERE sql IS NOT NULL")]
    assert len(names) == len(set(names)) == len(runtables.SCHEMA)
    assert not {"components", "dependencies", "evidence", "edges", "findings", "handling", "calls"} & set(names)


@pytest.mark.parametrize("key", CONTRACTS)
def test_each_example_contract_is_rebuilt_as_stored(db, key):
    assert not runtables.has(db, key)
    assert runtables.rebuild(db, key) is None
    round_trip(db, key, example(key))
    assert runtables.has(db, key)


def test_the_examples_together_have_no_dangling_reference(db):
    for key in CONTRACTS:
        runtables.load(db, key, example(key))
    assert runtables.dangling(db) is None


SCANNED = {
    ".env": "DATABASE_URL=postgres://u:p@db.local:5432/x\nCACHE=cache:6379\n",
    "main.go": 'package main\ntype C struct { P string `env:"PORT"` }\nfunc f() {\n'
    "\tctx, c := context.WithTimeout(ctx, 1)\n\tlog.Errorf(err)\n\thystrix.Do(x)\n\tplugin.Open(p)\n}\n",
    "Dockerfile": "FROM --platform=linux/amd64 python:3.12\nRUN apt-get install -y curl=1.2 jq\nRUN apk add $PKG\n",
    "compose.yaml": "services:\n  db:\n    image: postgres\n    mem_limit: 1g\n    healthcheck:\n      test: ok\n",
    "k8s/app.yaml": "apiVersion: v1\nkind: Service\nmetadata:\n  name: web\nspec:\n  ports:\n    - port: 80\n---\n"
    "apiVersion: networking.k8s.io/v1\nkind: Ingress\nmetadata:\n  name: in\nspec:\n  rules:\n    - host: a.example.com\n"
    "---\napiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: d\nspec:\n      containers:\n"
    "        - name: app\n          image: x\n          ports:\n            - containerPort: 8080\n"
    "          env:\n            - name: K\n              valueFrom:\n                secretKeyRef:\n"
    "                  name: s\n                  key: k\n"
    "          resources:\n            limits:\n              cpu: 1\n",
    "k8s/rules.yaml": "apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata:\n  name: r\n"
    "spec:\n  groups:\n    - rules:\n        - alert: Down\n",
    "alarm.tf": 'resource "aws_cloudwatch_metric_alarm" "cpu" {\n}\n',
    "lib.rs": "fn main() {}\n",
}


def scan(tmp_path: Path) -> dict:
    for name, text in SCANNED.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return build_scan(tmp_path, ref={"name": "main", "commit": "0" * 40}, run_id=RUN_ID)


def test_the_scan_of_a_repository_is_rebuilt_as_stored(db, tmp_path):
    document = scan(tmp_path)
    assert [name for name, found in document["findings"].items() if not found] == []
    round_trip(db, "depscan.json", document)


def test_the_other_indexes_are_rebuilt_as_their_scripts_write_them(db, tmp_path):
    ids = {"run_id": RUN_ID, **idmap.build_document(example("topology.json"))}
    digest, packages = imagescan.reduce(
        {
            "source": {"metadata": {"manifestDigest": "sha256:" + "a" * 64}},
            "artifacts": [
                {"id": "1", "type": "apk", "name": "musl", "version": "1.2", "purl": "pkg:apk/alpine/musl@1.2"}
            ],
        }
    )
    image = {"run_id": RUN_ID, "ref": "alpine:3.20", "digest": digest, "packages": packages}
    finding = {"code": "c", "severity": 0, "message": "m", "path": ["workflows", 0], "source": "a.yaml"}
    lint = {"run_id": RUN_ID, **arazzo_lint._detail([(finding, "bearer", "Authorization")], [finding])}
    for key, document in (("ids.json", ids), ("syft-image.json", image), ("arazzo.lint.json", lint)):
        round_trip(db, key, document)

    profile = {"run_id": RUN_ID, "name": "lab", "addressing": [], "do_not_touch": [{"resource": "db"}]}
    rebuilt = round_trip(db, "profile.json", profile)
    assert read_profile(rebuilt, stamped=True) == read_profile(profile, stamped=True)

    (tmp_path / "target").mkdir()
    run = runfiles.open_run(tmp_path / "target", skill="discover:stack", root=tmp_path / "root")
    manifest = run.directory / f"run.{run.run_id}.json"
    round_trip(db, "run.json", json.loads(manifest.read_text(encoding="utf-8")))


def test_a_missing_list_is_not_an_empty_one(db):
    document = example("resilience.json")
    del document["errors"]
    assert "errors" not in round_trip(db, "resilience.json", document)
    assert round_trip(db, "resilience.json", {**document, "errors": []})["errors"] == []


def test_an_unknown_field_is_refused_by_its_path_and_nothing_changes(db):
    document = example("synthesis.json")
    runtables.load(db, "synthesis.json", document)
    stored = runtables.rebuild(db, "synthesis.json")
    document["graph"]["nodes"][1]["note"] = "would be lost"
    with pytest.raises(ValueError, match=r"^\$\.graph\.nodes\[1\]\.note: unknown field"):
        runtables.load(db, "synthesis.json", document)
    assert runtables.rebuild(db, "synthesis.json") == stored


def test_a_dangling_reference_is_reported_by_its_path(db):
    synthesis = example("synthesis.json")
    synthesis["graph"]["edges"][0]["to"] = "service:none"
    runtables.load(db, "synthesis.json", synthesis)
    assert runtables.dangling(db).startswith("synthesis.json $.graph.edges[0].to: 'service:none' is not the id")
