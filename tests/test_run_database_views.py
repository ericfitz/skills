"""The SQL views over a run's stored contracts and the document that describes them (#211)."""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
import runfiles
from runfiles_fixtures import install, new_run

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "discover" / "references" / "contracts"
FIXTURE = ROOT / "tests" / "fixtures" / "callgraph"
sys.path.insert(0, str(ROOT / "discover" / "scripts"))

import callgraph

# what each of the call graph's three queries in run-database.md gives on the fixture
_SAVE = ("main", "py/app.py", 6, 11, "Store.save", "py/store.py", 2, "resolved", None)
_CHECK = ("Store.save", "py/store.py", 3, 14, "Store.check", "py/store.py", 5, "resolved", None)
_AGAIN = ("Store.check", "py/store.py", 7, 18, "Store.save", "py/store.py", 2, "resolved", None)
CALL_GRAPH_ROWS = [
    [
        ("module", "<module>", 1, None, None, None, None, None, None),
        ("class", "Store", 1, None, None, None, None, None, None),
        ("method", "Store.save", 2, None, None, None, None, None, None),
        ("call", "check", 3, 14, "resolved", None, "Store.check", "py/store.py", 5),
    ],
    [_SAVE, _CHECK, _AGAIN],
    [
        ("send", "go/main.go", 12, 4, "Mail.Notify", "go/main.go", 9, "ambiguous", "dispatch"),
        ("main", "go/main.go", 16, 2, "send", "go/main.go", 11, "resolved", None),
    ],
]

# view: (columns, rows the example contracts give, one of those rows)
VIEWS = {
    "components": ("id, name, role", 1, ("component:api", "api", "HTTP API server")),
    "dependencies": (
        "id, category, name, lifecycle, details",
        6,
        (
            "network:postgres-5432",
            "network",
            "postgres:5432",
            "run",
            '{"kind":"port","value":"postgres:5432","direction":"outbound","protocol":"tcp",'
            '"resolution_mechanism":null}',
        ),
    ),
    "evidence": ("subject_id, cite", 8, ("service:postgres-primary", "internal/db/pool.go:41")),
    "edges": ("from_id, to_id, kind, lifecycle", 8, ("component:api", "service:postgres-primary", "depends_on", "run")),
    "health_conditions": (
        "service_id, kind, subject_id, expected_value",
        3,
        ("service:postgres-primary", "bound", "service:postgres-primary", "timeout: 5s"),
    ),
    "findings": (
        "id, dependency_id, failure_mode, status, confidence, proposed",
        9,
        ("service:postgres-primary/replica_lag", "service:postgres-primary", "replica_lag", "gap", "high", 1),
    ),
    "handling": (
        "finding_id, kind, cite, source, description",
        7,
        (
            "network:postgres-5432/high_latency",
            "timeout",
            "internal/db/pool.go:50",
            "llm",
            "ConnectTimeout set on the pgx config; no scan pattern matches the assignment",
        ),
    ),
}


@pytest.fixture
def run(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    return new_run(target)


def install_examples(run):
    for stem in ("synthesis", "resilience"):
        install(run, f"{stem}.json", CONTRACTS / "examples" / f"{stem}.example.json")


def query(run, sql):
    with contextlib.closing(sqlite3.connect(str(runfiles.database_path(run)))) as db:
        return db.execute(sql).fetchall()


def change(run, script):
    with contextlib.closing(sqlite3.connect(str(runfiles.database_path(run)))) as db:
        db.executescript(script)


@pytest.mark.parametrize("view", VIEWS)
def test_a_view_over_the_example_contracts(run, view):
    install_examples(run)
    columns, count, row = VIEWS[view]
    rows = query(run, f"SELECT {columns} FROM {view}")
    assert len(rows) == count
    assert row in rows
    assert [c[1] for c in query(run, f"PRAGMA table_info({view})")] == columns.split(", ")


def test_every_view_is_empty_without_its_document(run):
    install(run, "ids.json", {})
    assert {view: query(run, f"SELECT * FROM {view}") for view in VIEWS} == {view: [] for view in VIEWS}


def test_every_query_in_the_document_finds_rows_in_the_examples(run, capsys):
    install_examples(run)
    # in the examples every dependency with a health condition handles timeouts, so take one's away
    resilience = runfiles.read_json(run, "resilience.json")
    [finding] = [f for f in resilience["findings"] if f["id"] == "network:postgres-5432/high_latency"]
    finding.update(handling=[], status="gap")
    install(run, "resilience.json", resilience)
    text = (CONTRACTS / "run-database.md").read_text(encoding="utf-8")
    blocks = re.findall(r"^```sql\n(.*?)^```$", text, re.M | re.S)
    assert len(blocks) == 6
    for block in blocks[:3]:
        assert query(run, block), block
    # the call graph's queries, on the graph of the three-language fixture, give exactly these rows
    shutil.copytree(FIXTURE, run.target, dirs_exist_ok=True)
    assert callgraph.main(["--run", run.run_id]) == 0, capsys.readouterr().err
    assert [query(run, block) for block in blocks[3:]] == CALL_GRAPH_ROWS


@pytest.mark.parametrize(
    "script",
    [
        "DROP VIEW findings; CREATE VIEW findings AS SELECT 'forged' AS id;",
        "DROP VIEW components; CREATE TABLE Components (id, name, role);",
        "ALTER TABLE documents RENAME TO hidden; CREATE VIEW documents AS SELECT * FROM hidden;",
        "DROP VIEW components; CREATE VIEW components AS SELECT 'forged' AS id; "
        "PRAGMA writable_schema = ON; UPDATE sqlite_master SET name = name || char(0) WHERE name = 'components';",
        "CREATE TABLE copy AS SELECT * FROM documents; DROP TABLE documents; "
        "CREATE TABLE documents (key TEXT, body TEXT NOT NULL); INSERT INTO documents SELECT * FROM copy;",
    ],
    ids=["altered view", "table for a view", "view for the table", "NUL in a view name", "table without its key"],
)
def test_a_database_with_a_planted_or_altered_view_is_refused(run, script):
    install(run, "ids.json", {})
    change(run, script)
    for use in (
        lambda: runfiles.read_json(run, "ids.json"),
        lambda: install(run, "stack.json", {}),
        lambda: runfiles.join_run(run.target, run.run_id),
    ):
        with pytest.raises(runfiles.RunFilesError, match="start a new run"):
            use()


@pytest.mark.parametrize(
    "stored_type",
    ["'trigger'", "'Trigger'", "CAST('trigger' AS BLOB)", "'trigger' || char(0) || 'x'"],
    ids=["as made", "other case", "blob", "NUL in the type"],
)
def test_a_database_with_a_trigger_is_refused_before_anything_is_stored(run, stored_type):
    install(run, "ids.json", {})
    stored = query(run, "SELECT key, body FROM documents ORDER BY key")
    change(
        run,
        "CREATE TRIGGER forge AFTER INSERT ON documents "
        "BEGIN UPDATE documents SET body = 'forged' WHERE key <> 'run.json'; END; "
        f"PRAGMA writable_schema = ON; UPDATE sqlite_master SET type = {stored_type} WHERE name = 'forge';",
    )
    for use in (lambda: runfiles.read_json(run, "ids.json"), lambda: install(run, "ids.json", {"changed": True})):
        with pytest.raises(runfiles.RunFilesError, match="never makes"):
            use()
    assert query(run, "SELECT key, body FROM documents ORDER BY key") == stored


def test_a_database_made_before_the_views_is_still_read(run):
    install(run, "ids.json", {})
    change(run, "".join(f"DROP VIEW {view};" for view in VIEWS))
    assert runfiles.read_json(run, "ids.json") == {"run_id": run.run_id}


def test_a_replaced_document_shows_in_the_views(run):
    install(run, "synthesis.json", {"components": [{"id": "component:a", "name": "a", "role": None}]})
    draft = runfiles.revise(run, "synthesis.json")
    document = json.loads(draft.read_text(encoding="utf-8"))
    document["components"][0]["name"] = "b"
    draft.write_text(json.dumps(document), encoding="utf-8")
    runfiles.seal(run, "synthesis.json", validated_by="validate.py")
    assert query(run, "SELECT name FROM components") == [("b",)]
