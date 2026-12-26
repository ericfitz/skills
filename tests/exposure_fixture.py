"""Fixture repository, labeled gate input and test doubles for the exposure feasibility gate."""

import json
import shutil
import sys
from collections import deque
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import runfiles
from depscanlib.tree import tree_digest
from repowalk import walk_repo

RECORDED_GRAPH = Path(__file__).resolve().parent / "fixtures" / "exposure" / "fixture_graph.json"
RECORDED_WIDE_GRAPH = Path(__file__).resolve().parent / "fixtures" / "exposure" / "wide_graph.json"

FIXTURE_FILES: dict[str, str] = {
    "app/__init__.py": "",
    "app/providers/__init__.py": "",
    "app/router.py": """\
ROUTES = {}


def route(method, path):
    def register(handler):
        ROUTES[(method, path)] = handler
        return handler

    return register


def add(method, path, handler):
    ROUTES[(method, path)] = handler
""",
    "app/routes.py": """\
from app import orders
from app.router import route


@route("POST", "/orders")
def create_order(request):
    return orders.place(request)


@route("POST", "/orders/{id}/cancel")
def cancel_order(request, order_id):
    return orders.cancel(order_id)


@route("GET", "/healthz")
def healthz(request):
    return {"ok": True}
""",
    "app/admin.py": """\
from app import db, router


def export_report(request):
    return db.connect().execute("select 1")


def register():
    router.add("GET", "/admin/report", export_report)
""",
    "app/orders.py": """\
from app import cache, db, metrics, payments


def place(request):
    conn = db.connect()
    store = cache.client()
    payments.charge(request["provider"], request["amount"])
    metrics.incr("orders.placed")
    store.set("last", request["id"])
    return conn.execute("insert into orders values (1)")


def cancel(order_id):
    conn = db.connect()
    return conn.execute("delete from orders where id = 1")
""",
    "app/db.py": """\
import psycopg

DSN = "postgresql://db/orders"


def connect():
    return psycopg.connect(DSN, connect_timeout=5)
""",
    "app/cache.py": """\
import redis


def client():
    return redis.Redis(host="cache", port=6379)
""",
    "app/payments.py": """\
import importlib


def charge(provider, amount):
    module = importlib.import_module(f"app.providers.{provider}")
    return module.submit(amount)
""",
    "app/providers/stripe.py": """\
import requests


def submit(amount):
    return requests.post("https://api.stripe.com/v1/charges", data={"amount": amount})
""",
    "app/metrics.py": """\
import statsd

CLIENT = statsd.StatsClient("statsd", 8125)


def incr(name):
    CLIENT.incr(name)
""",
    "cli.py": """\
import argparse

from app import db


def export(args):
    return db.connect().execute("select * from orders")


def build_parser():
    parser = argparse.ArgumentParser(prog="orders-cli")
    sub = parser.add_subparsers()
    p_export = sub.add_parser("export")
    p_export.set_defaults(func=export)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
""",
    "docker-compose.yml": """\
services:
  db:
    image: postgres:16
  smtp:
    image: mailhog/mailhog
""",
}


WIDE_FILES: dict[str, str] = {
    "shop/store.py": """\
import subprocess

import redis
import statsd


class Base:
    def ping(self):
        return self.backend()

    def backend(self):
        return statsd.StatsClient("statsd", 8125).incr("ping")


class Store(Base):
    def __init__(self, url):
        self.client = redis.Redis.from_url(url)

    def read(self, key):
        return key.upper()

    def write(self, key, value):
        return self.client.set(key, value)

    def export(self):
        return subprocess.run(["pg_dump"], check=True)
""",
    "shop/handlers.py": """\
from shop.store import Store


def show(key):
    store = Store("redis://cache")
    return store.read(key)


def save(key, value):
    store = Store("redis://cache")
    return store.write(key, value)


def dump():
    store = Store("redis://cache")
    return store.export()


def describe(store: Store):
    return "store"
""",
    "web/store.js": """\
const { createClient } = require("redis");

class Store {
  constructor(url) {
    this.client = createClient({ url });
  }

  read(key) {
    return key.toUpperCase();
  }

  write(key, value) {
    return this.client.set(key, value);
  }
}

module.exports = { Store };
""",
    "web/server.js": """\
const express = require("express");
const { Store } = require("./store");

const app = express();

function showItem(req, res) {
  const store = new Store("redis://sessions");
  res.send(store.read(req.params.key));
}

function saveItem(req, res) {
  const store = new Store("redis://sessions");
  res.send(store.write(req.body.key, req.body.value));
}

app.get("/items/:key", showItem);
app.post("/items", saveItem);

module.exports = { app };
""",
    "svc/main.go": """\
package main

import (
\t"net/http"
\t"os/exec"
)

func runDump() ([]byte, error) {
\treturn exec.Command("pg_dump").Output()
}

func exportData(w http.ResponseWriter, r *http.Request) {
\tout, _ := runDump()
\tw.Write(out)
}

func health(w http.ResponseWriter, r *http.Request) {
\tw.Write([]byte("ok"))
}

func main() {
\thttp.HandleFunc("/export", exportData)
\thttp.HandleFunc("/healthz", health)
\thttp.ListenAndServe(":8080", nil)
}
""",
}


def make_run(
    repo: Path, *, synthesis: dict | None = None, journeys: dict | bool | None = True, ref=None, open_ref=None
):
    """Open a run for the directory `repo` (created) and seal what `exposure.py resolve` reads in it.

    That is depscan.json, the fixture synthesis (or `synthesis`) and, unless `journeys` is None or False, the fixture
    journeys (or `journeys`). `ref` is recorded in the scan's content; `open_ref` is the git ref the run is opened for (the repo must be one).
    """
    repo.mkdir(parents=True, exist_ok=True)
    run = runfiles.open_run(repo, skill="discover:exposure", ref=open_ref)
    digest = tree_digest(repo, walk_repo(repo)[0])
    runfiles.write_json(run, "depscan.json", {"ref": ref, "tree_digest": digest})
    runfiles.write_json(run, "synthesis.json", fixture_synthesis() if synthesis is None else synthesis)
    if journeys:
        runfiles.write_json(run, "journeys.json", fixture_journeys() if journeys is True else journeys)
    return run


def plant(run, key: str, text: str):
    """Write `text` as the sealed `key` of `run` as it is, with no run id stamped, for tests of a malformed file."""
    path = runfiles.sealed_path(run, key)
    path.write_text(text, encoding="utf-8")
    return path


def line_of(rel: str, needle: str, files: dict[str, str] | None = None) -> int:
    """1-based line of the only line in files[rel] (FIXTURE_FILES by default) containing needle."""
    files = FIXTURE_FILES if files is None else files
    hits = [i for i, text in enumerate(files[rel].splitlines(), 1) if needle in text]
    if len(hits) != 1:
        raise ValueError(f"{rel}: {needle!r} matches {len(hits)} lines, expected exactly 1")
    return hits[0]


def fixture_gate() -> dict:
    """Labeled gate input for the fixture repository, same shape as gate_skills.json."""

    def journey(jid, entry, evidence, file, name):
        return {
            "id": jid,
            "entry_point": entry,
            "evidence": evidence,
            "expect_resolved": file is not None,
            "expect_node": {"file": file, "name": name} if file else None,
            "expect_text": None,
        }

    def site(text, file=None, name=None):
        return {"site": text, "expect_node": {"file": file, "name": name} if file else None, "expect_text": None}

    return {
        "journeys": [
            journey("J1", "POST /orders", [], "app/routes.py", "create_order"),
            journey("J2", "POST /orders/{id}/cancel", [], "app/routes.py", "cancel_order"),
            journey("J3", "GET /healthz", [], "app/routes.py", "healthz"),
            journey("J4", "GET /admin/report", [], "app/admin.py", "export_report"),
            journey(
                "J5",
                "orders-cli export",
                ["README.md:3", f"cli.py:{line_of('cli.py', 'set_defaults')}"],
                "cli.py",
                "export",
            ),
            journey("J6", "Settings page > Export button", [], None, None),
        ],
        "dependencies": [
            {
                "id": "service:postgres",
                "sites": [
                    site(f"docker-compose.yml:{line_of('docker-compose.yml', 'postgres:16')}"),
                    site(f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}", "app/db.py", "connect"),
                ],
            },
            {
                "id": "service:redis",
                "sites": [site(f"app/cache.py:{line_of('app/cache.py', 'redis.Redis')}", "app/cache.py", "client")],
            },
            {
                "id": "service:stripe-api",
                "sites": [
                    site(
                        f"app/providers/stripe.py:{line_of('app/providers/stripe.py', 'requests.post')}",
                        "app/providers/stripe.py",
                        "submit",
                    )
                ],
            },
            {
                "id": "service:statsd",
                "sites": [
                    site(f"app/metrics.py:{line_of('app/metrics.py', 'StatsClient')}", "app/metrics.py", "metrics.py")
                ],
            },
        ],
        "reachable": [
            {"journey": "J1", "dependency": "service:postgres", "blind_spot": None},
            {"journey": "J1", "dependency": "service:redis", "blind_spot": None},
            {"journey": "J1", "dependency": "service:stripe-api", "blind_spot": "dynamic-import"},
            {"journey": "J1", "dependency": "service:statsd", "blind_spot": "module-level"},
            {"journey": "J2", "dependency": "service:postgres", "blind_spot": None},
            {"journey": "J4", "dependency": "service:postgres", "blind_spot": None},
            {"journey": "J5", "dependency": "service:postgres", "blind_spot": None},
        ],
    }


def wide_gate() -> dict:
    """Labeled gate input for WIDE_FILES, same shape as fixture_gate(); labels are read off the source, not a graph."""

    def journey(jid, entry, file, name):
        return {
            "id": jid,
            "entry_point": entry,
            "evidence": [],
            "expect_resolved": True,
            "expect_node": {"file": file, "name": name},
            "expect_text": None,
        }

    def dep(dep_id, file, needle, name):
        node = {"file": file, "name": name}
        site = f"{file}:{line_of(file, needle, WIDE_FILES)}"
        return {"id": dep_id, "sites": [{"site": site, "expect_node": node, "expect_text": None}]}

    reachable = [
        ("W1", "service:redis"),
        ("W2", "service:redis"),
        ("W3", "service:redis"),
        ("W3", "service:pg-dump"),
        ("W5", "service:session-cache"),
        ("W6", "service:session-cache"),
        ("W7", "service:report-db"),
    ]
    return {
        "journeys": [
            journey("W1", "shop/handlers.py::show", "shop/handlers.py", "show"),
            journey("W2", "shop/handlers.py::save", "shop/handlers.py", "save"),
            journey("W3", "shop/handlers.py::dump", "shop/handlers.py", "dump"),
            journey("W4", "shop/handlers.py::describe", "shop/handlers.py", "describe"),
            journey("W5", "GET /items/:key", "web/server.js", "showItem"),
            journey("W6", "POST /items", "web/server.js", "saveItem"),
            journey("W7", "GET /export", "svc/main.go", "exportData"),
            journey("W8", "GET /healthz", "svc/main.go", "health"),
        ],
        "dependencies": [
            dep("service:redis", "shop/store.py", "redis.Redis.from_url", "__init__"),
            dep("service:pg-dump", "shop/store.py", "subprocess.run", "export"),
            dep("service:statsd", "shop/store.py", "statsd.StatsClient", "backend"),
            dep("service:session-cache", "web/store.js", "createClient({", "constructor"),
            dep("service:report-db", "svc/main.go", "exec.Command", "runDump"),
        ],
        "reachable": [{"journey": j, "dependency": d, "blind_spot": None} for j, d in reachable],
    }


def fixture_journeys() -> dict:
    """J1 to J6 in the discover:journeys contract shape, entry points and anchors as in fixture_gate()."""

    def j(jid, name, criticality, entry, evidence, rank):
        return {
            "id": jid,
            "name": name,
            "actor": "customer",
            "narrative": f"{name}.",
            "entry_point": entry,
            "evidence": evidence,
            "business_criticality": criticality,
            "rank": rank,
            "rationale": "fixture",
            "depends_on": [],
        }

    cli = f"cli.py:{line_of('cli.py', 'set_defaults')}"
    return {
        "contract_version": "1.0.0",
        "candidates": [
            j("J1", "Place an order", "critical", "POST /orders", [], 1),
            j("J2", "Cancel an order", "high", "POST /orders/{id}/cancel", [], 2),
            j("J3", "Check health", "low", "GET /healthz", [], 6),
            j("J4", "Export the admin report", "medium", "GET /admin/report", [], 4),
            j("J5", "Export orders from the CLI", "medium", "orders-cli export", ["README.md:3", cli], 5),
            j("J6", "Export from the settings page", "low", "Settings page > Export button", [], 3),
        ],
        "sources_read": ["README.md"],
        "surface_coverage": None,
    }


def fixture_journeys_md() -> str:
    """docs/journeys.md text: prose, an earlier json block that must be ignored, then the confirmed json block."""

    earlier = '```json\n{"candidates": "not the confirmed set"}\n```'
    return (
        "# Customer journeys\n\nConfirmed by the product owner.\n\n"
        f"Example payload shape:\n\n{earlier}\n\n## Machine-readable set\n\n"
        f"```json\n{json.dumps(fixture_journeys(), indent=2)}\n```\n"
    )


def fixture_synthesis() -> dict:
    """A discover:synthesis document over the fixture repository."""
    resilience = {"timeout": None, "retry": None, "fallback": None, "health_check": None, "on_path": ["request"]}

    def dep(dep_id, name, lifecycle, evidence, details, related=()):
        return {
            "id": dep_id,
            "name": name,
            "lifecycle": lifecycle,
            "evidence": evidence,
            "related_ids": list(related),
            "resilience": resilience,
            "details": details,
        }

    def service(kind, used_by=None):
        d = {"kind": kind, "protocol": None, "client_library": None, "managed_by": None, "config_keys": []}
        if used_by is not None:
            d["used_by"] = used_by
        return d

    def package(loading_sites):
        return {
            "ecosystem": "pypi",
            "package_manager": None,
            "purl": None,
            "version": None,
            "version_constraint": None,
            "pinned": None,
            "resolution": "declared",
            "direct": True,
            "depends_on": [],
            "loading_sites": loading_sites,
        }

    compose_pg = f"docker-compose.yml:{line_of('docker-compose.yml', 'postgres:16')}"
    compose_smtp = f"docker-compose.yml:{line_of('docker-compose.yml', 'mailhog')}"
    db_site = f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}"
    cache_site = f"app/cache.py:{line_of('app/cache.py', 'redis.Redis')}"
    stripe_site = f"app/providers/stripe.py:{line_of('app/providers/stripe.py', 'requests.post')}"
    statsd_site = f"app/metrics.py:{line_of('app/metrics.py', 'StatsClient')}"
    api = "component:api"
    services = [
        dep(
            "service:postgres",
            "postgres",
            "run",
            [compose_pg, db_site],
            service("database", [{"component_id": api, "evidence": [db_site]}]),
            ["network:postgres-5432"],
        ),
        dep(
            "service:redis",
            "redis",
            "run",
            [],
            service("cache", [{"component_id": api, "evidence": [cache_site]}]),
        ),
        dep("service:stripe-api", "stripe", "run", [stripe_site], service("api")),
        dep("service:statsd", "statsd", "run", [statsd_site], service("api")),
        dep("service:smtp", "smtp", "run", [compose_smtp], service("api")),
        dep("service:ci-cache", "ci-cache", "build", ["Makefile:3"], service("cache")),
    ]
    packages = [
        dep(
            "package:libpq-16",
            "libpq",
            "run",
            ["requirements.txt"],
            package([{"kind": "native-library", "evidence": [db_site]}]),
        ),
        dep("package:requests-2.32.0", "requests", "run", ["requirements.txt"], package([])),
    ]
    nodes = [
        ("component:api", "api", "component", "run"),
        ("network:postgres-5432", "postgres:5432", "network", "run"),
        *[(d["id"], d["name"], "service", d["lifecycle"]) for d in services],
        *[(d["id"], d["name"], "package", d["lifecycle"]) for d in packages],
    ]

    def cond(kind, subject, evidence):
        return {"kind": kind, "subject_id": subject, "expectation": None, "required_for": [api], "evidence": evidence}

    return {
        "contract_version": "1.0.0",
        "target": "/abs/path/to/fixture-repo",
        "components": [{"id": api, "name": "api", "role": "HTTP API server", "evidence": ["app/routes.py:1"]}],
        "inventory": {
            "categories": {
                "service": {"status": "discovered", "dependencies": services, "assumptions": []},
                "package": {"status": "discovered", "dependencies": packages, "assumptions": []},
            }
        },
        "graph": {
            "nodes": [{"id": i, "name": n, "category": c, "lifecycle": lc} for i, n, c, lc in sorted(nodes)],
            "edges": [{"from": api, "to": "service:postgres", "kind": "depends_on", "lifecycle": "run"}],
            "cycles": [],
        },
        "health": [
            {
                "service_id": api,
                "conditions": [
                    cond("upstream_health", "service:postgres", [compose_pg, db_site]),
                    cond("presence", "package:libpq-16", [db_site]),
                ],
            },
            {
                "service_id": "service:postgres",
                "conditions": [
                    cond("bound", "service:postgres", [db_site]),
                    cond("presence", "network:postgres-5432", [compose_pg]),
                ],
            },
        ],
        "assumptions": [],
    }


def fake_build(root: Path, out_dir: Path, run=None) -> Path:
    """Stand-in for build_graph: copies the recorded graph to out_dir/graph.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "graph.json"
    shutil.copyfile(RECORDED_GRAPH, dest)
    return dest


def fake_build_wide(root: Path, out_dir: Path, run=None) -> Path:
    """Stand-in for build_graph: copies the recorded wide graph to out_dir/graph.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "graph.json"
    shutil.copyfile(RECORDED_WIDE_GRAPH, dest)
    return dest


def bfs_runner(source_id: str, target_id: str, graph: Path, run=None):
    """Breadth-first search over a graph file, reproducing graphify path on the raw and call-only graphs.

    Follows links forward and also follows `contains` links backward.
    """

    from exposurelib.pathquery import PathResult

    if source_id == target_id:
        return PathResult("path", 0, None, None)
    doc = json.loads(Path(graph).read_text(encoding="utf-8"))
    ids = {n["id"] for n in doc["nodes"]}
    if source_id not in ids or target_id not in ids:
        return PathResult("no_node", None, None, None)
    adj: dict[str, list[str]] = {}
    for link in doc["links"]:
        adj.setdefault(link["source"], []).append(link["target"])
        if link["relation"] == "contains":
            adj.setdefault(link["target"], []).append(link["source"])
    seen = {source_id: 0}
    queue = deque([source_id])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt in seen:
                continue
            seen[nxt] = seen[cur] + 1
            if nxt == target_id:
                return PathResult("path", seen[nxt], None, None)
            queue.append(nxt)
    return PathResult("no_path", None, None, None)
