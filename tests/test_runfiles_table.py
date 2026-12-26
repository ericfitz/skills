"""The file table, pinned column by column (#156): a row a later landing adds or changes is a reviewed diff."""

from __future__ import annotations

import runfiles

ENVELOPES = ("service", "package", "config", "security", "platform", "network")
ENVELOPE_FILES = [f"{s}.json" for s in ENVELOPES]


def row(key, home, kind, owner, schema=None, derived=(), sealed="script", pairing="run"):
    return runfiles.Row(key, home, kind, pairing, owner, schema, tuple(derived), sealed)


EXPECTED = [
    row("depscan.json", "run", "index", "discover"),
    row("syft.json", "run", "tool", "discover:package", sealed="cli"),
    row("syft-image.json", "run", "index", "discover:package"),
    row("stack.json", "run", "contract", "discover:stack", "stack", sealed="cli"),
    row("topology.json", "run", "contract", "discover:topology", "topology", sealed="cli"),
    row("ids.json", "run", "index", "discover", derived=["topology.json"]),
    *[
        row(f"{s}.json", "run", "contract", f"discover:{s}", "discovery", ["depscan.json", "ids.json"], "validate.py")
        for s in ENVELOPES
    ],
    row(
        "synthesis.json",
        "run",
        "contract",
        "discover:synthesize",
        "synthesis",
        [*ENVELOPE_FILES, "topology.json", "ids.json", "depscan.json"],
        "validate.py",
    ),
    row("docs.json", "run", "contract", "discover:docs", "docs", sealed="cli"),
    row("personas.json", "run", "contract", "discover:personas", "personas", sealed="validate.py"),
    row("journeys.json", "run", "contract", "discover:journeys", "journeys", sealed="validate.py"),
    row("access-matrix.json", "run", "contract", "discover:access-matrix", "access-matrix", sealed="validate.py"),
    row("exposure.resolution.json", "run", "index", "discover:exposure", derived=["synthesis.json"]),
    row("exposure.json", "run", "contract", "discover:exposure", "exposure", ["exposure.resolution.json"]),
    row("exposure.review.json", "run", "index", "discover:exposure", sealed="cli"),
    row("synthesis.exposure.json", "run", "index", "discover:exposure", derived=["synthesis.json", "exposure.json"]),
    row(
        "resilience.json",
        "run",
        "contract",
        "discover:resilience",
        "resilience",
        ["synthesis.json", "synthesis.exposure.json", "depscan.json"],
        "resilience_check.py",
    ),
    row("conventions.json", "run", "contract", "test-integration:conventions", "conventions", sealed="cli"),
    row("critique.json", "run", "contract", "test-integration:critique", "critique", sealed="cli"),
    row("state.json", "run", "contract", "test-integration:state", "state", sealed="cli"),
    row("scenarios.json", "run", "contract", "test-integration:integration-test-plan", "scenario", sealed="cli"),
    row("profile.json", "run", "index", "test-integration:chaos-plan", sealed="cli"),
    row("summaries.json", "run", "rendering", "report:project", "summaries", sealed="project_report.py"),
    row("arazzo.vacuum.json", "run", "tool", "test-api-workflows:arazzo", sealed="cli"),
    row("arazzo.lint.json", "run", "index", "test-api-workflows:arazzo"),
    row("exposure.html", "run", "rendering", "discover:exposure"),
    row("resilience.html", "run", "rendering", "discover:resilience"),
    row("run-report.html", "run", "rendering", "report:project"),
    row("dependencies.html", "run", "rendering", "discover:dependency-report"),
    row(
        "dependencies.md",
        "run,published:docs/dependencies.md",
        "rendering",
        "discover:dependency-report",
        sealed="cli",
    ),
    row(
        "journeys.md",
        "run,published:docs/journeys.md",
        "rendering",
        "test-integration:integration-test-plan",
        sealed="cli",
    ),
    row("dedupe-plan.txt", "run", "index", "localization:backfill"),
    row("dedupe-plan.yaml", "run", "index", "localization:backfill"),
    row(
        "chaos-plan.json",
        "project:chaos",
        "contract",
        "test-integration:chaos-plan",
        "chaos-plan",
        ["resilience.json", "synthesis.json", "exposure.json", "profile.json"],
        pairing="provenance",
    ),
    row("chaos-plan.html", "project:chaos", "rendering", "test-integration:chaos-plan", pairing="provenance"),
    row("cats-results.db", "project:cats/results", "tool", "test-api-fuzzing:run", pairing="provenance"),
    row("cats-report.raw", "project:cats/results", "tool", "test-api-fuzzing:run", pairing="provenance"),
    row("cats-report.html", "project:cats/results", "rendering", "test-api-fuzzing:report", pairing="provenance"),
]


def test_the_table_is_exactly_the_plans():
    keys = [r.key for r in EXPECTED]
    assert len(keys) == len(set(keys))
    assert set(runfiles.TABLE) == set(keys)
    for expected in EXPECTED:
        assert runfiles.TABLE[expected.key] == expected, expected.key
    assert all(name == r.key for name, r in runfiles.TABLE.items())


def test_the_vocabulary_is_closed():
    for r in runfiles.TABLE.values():
        assert r.kind in {"contract", "index", "rendering", "tool"}, r.key
        assert r.pairing in {"run", "provenance"}, r.key
        assert r.sealed_by in {"cli", "script"} or r.sealed_by.endswith(".py"), r.key
        for home in r.home.split(","):
            assert home == "run" or home.startswith(("project:", "published:")), r.key


def test_derived_from_names_only_rows():
    for r in runfiles.TABLE.values():
        assert all(name in runfiles.TABLE for name in r.derived_from), r.key
    state: dict[str, int] = {}

    def visit(key: str):
        assert state.get(key) != 1, f"cycle through {key}"
        if state.get(key) == 2:
            return
        state[key] = 1
        for name in runfiles.TABLE[key].derived_from:
            visit(name)
        state[key] = 2

    for key in runfiles.TABLE:
        visit(key)
