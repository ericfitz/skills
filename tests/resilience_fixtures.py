"""Shared fixture for the resilience contract tests.

`FIXTURE_FILES` makes every `file:line` citation in `synthesis.example.json` and
`resilience.example.json` resolve to a real line of a real file.
"""

import copy
import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"


def _lines(total: int, placed: dict[int, str]) -> str:
    """A file of `total` lines; line numbers in `placed` carry the given text, the rest are filler."""
    return "\n".join(placed.get(n, f"# line {n}") for n in range(1, total + 1)) + "\n"


_COMPOSE = _lines(
    30,
    {
        1: "services:",
        12: "  postgres:",
        13: "    image: postgres:16",
        14: "    ports:",
        15: '      - "5432:5432"',
        19: "    healthcheck:",
        20: '      test: ["CMD", "pg_isready"]',
        23: "  redis:",
        24: "    image: redis:7",
        27: "    healthcheck:",
        28: '      test: ["CMD", "redis-cli", "ping"]',
    },
)
_POOL = _lines(
    55,
    {
        1: "package db",
        20: "var queries = promauto.NewCounter(",
        41: "\tpool, err := pgxpool.NewWithConfig(ctx, cfg)",
        44: "\tctx, cancel := context.WithTimeout(ctx, 5*time.Second)",
        47: '\t\tslog.Error("postgres unavailable", "err", err)',
        50: "\tcfg.ConnConfig.ConnectTimeout = 3 * time.Second",
    },
)
_MAIN = _lines(35, {1: "package main", 30: "\tdb := db.Open(ctx)"})
_ALARMS = _lines(
    12,
    {
        1: 'resource "aws_cloudwatch_metric_alarm" "postgres_connections" {',
        2: '  alarm_name = "postgres_connections"',
        12: "}",
    },
)
_RULES = _lines(
    12,
    {
        1: "apiVersion: monitoring.coreos.com/v1",
        2: "kind: PrometheusRule",
        3: "metadata:",
        4: "  name: postgres",
        9: "        - alert: PostgresDown",
    },
)
_WORKER = _lines(5, {3: "    let conn = connect_queue();"})

FIXTURE_FILES: dict[str, str] = {
    "docker-compose.yml": _COMPOSE,
    "internal/db/pool.go": _POOL,
    "cmd/api/main.go": _MAIN,
    "infra/alarms.tf": _ALARMS,
    "k8s/rules.yaml": _RULES,
    "legacy/worker.rs": _WORKER,
}


def build_fixture(tmp) -> Path:
    """Write FIXTURE_FILES under tmp and return the root."""
    root = Path(tmp)
    for rel, text in FIXTURE_FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _example(name: str, root) -> dict:
    doc = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
    doc["target"] = str(root)
    return doc


def synthesis(root) -> dict:
    return _example("synthesis.example.json", root)


def contract(root, synthesis_file=None) -> dict:
    """The example contract for the fixture.

    inputs.synthesis_sha256 is the SHA-256 of synthesis_file's bytes, or removed when no file is
    given (in-process tests build the worklist without one).
    """
    doc = _example("resilience.example.json", root)
    if synthesis_file is None:
        doc["inputs"].pop("synthesis_sha256", None)
    else:
        doc["inputs"]["synthesis_sha256"] = hashlib.sha256(Path(synthesis_file).read_bytes()).hexdigest()
    return doc


def _add_service(doc: dict, dep_id: str, name: str, evidence: str, kind: str) -> dict:
    doc = copy.deepcopy(doc)
    service = doc["inventory"]["categories"]["service"]
    service["dependencies"].append(
        {
            "id": dep_id,
            "name": name,
            "lifecycle": "run",
            "evidence": [evidence],
            "related_ids": [],
            "resilience": {
                "timeout": None,
                "retry": None,
                "fallback": None,
                "health_check": None,
                "on_path": ["request"],
            },
            "details": {
                "kind": kind,
                "protocol": None,
                "client_library": None,
                "managed_by": None,
                "config_keys": [],
                "used_by": [],
            },
        }
    )
    doc["graph"]["nodes"].append({"id": dep_id, "name": name, "category": "service", "lifecycle": "run"})
    return doc


def with_rust_only_service(doc: dict) -> dict:
    """Add run service `service:legacy-queue`, whose only evidence is in an unscanned language."""
    return _add_service(doc, "service:legacy-queue", "legacy-queue", "legacy/worker.rs:3", "queue")


def with_compose_only_service(doc: dict) -> dict:
    """Add run service `service:redis-cache`, whose only evidence is its compose block."""
    return _add_service(doc, "service:redis-cache", "redis", "docker-compose.yml:24", "cache")
