"""Fixture repository, labeled gate input and test doubles for the exposure feasibility gate."""

import shutil
import sys
from collections import deque
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

RECORDED_GRAPH = Path(__file__).resolve().parent / "fixtures" / "exposure" / "fixture_graph.json"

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


def line_of(rel: str, needle: str) -> int:
    """1-based line of the only line in FIXTURE_FILES[rel] containing needle."""
    hits = [i for i, text in enumerate(FIXTURE_FILES[rel].splitlines(), 1) if needle in text]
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


def fake_build(root: Path, out_dir: Path, run=None) -> Path:
    """Stand-in for build_graph: copies the recorded graph to out_dir/graph.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "graph.json"
    shutil.copyfile(RECORDED_GRAPH, dest)
    return dest


def bfs_runner(source_id: str, target_id: str, graph: Path, run=None):
    """Breadth-first search over a graph file, reproducing graphify path on the raw and call-only graphs.

    Follows links forward and also follows `contains` links backward.
    """
    import json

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
