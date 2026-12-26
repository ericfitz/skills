# tests/test_exposure_codegraph.py
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import RECORDED_GRAPH, RECORDED_WIDE_GRAPH, fixture_gate, line_of
from exposure_gate import CANDIDATES
from exposurelib.codegraph import (
    CALL_RELATIONS,
    GraphBuildError,
    build_graph,
    graphify_version,
    load_graph,
    write_calls_graph,
)

G = load_graph(RECORDED_GRAPH)


def test_site_on_a_call_line_resolves_by_edge():
    r = G.site_node(f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}")
    assert (G.nodes[r.node_id].label, r.resolved_by) == ("connect()", "edge")


def test_module_level_site_resolves_to_the_file_node():
    r = G.site_node(f"app/metrics.py:{line_of('app/metrics.py', 'StatsClient')}")
    assert G.nodes[r.node_id].label == "metrics.py" and r.resolved_by == "enclosing"


def test_site_inside_a_function_without_a_link_uses_the_enclosing_function():
    r = G.site_node(f"app/orders.py:{line_of('app/orders.py', 'insert into orders')}")
    assert (G.nodes[r.node_id].label, r.resolved_by) == ("place()", "enclosing")


def test_method_link_line_does_not_count_as_an_edge_site():
    # a `method` link sits on the def line with the class as its source: not a call site
    doc = {
        "directed": True,
        "multigraph": False,
        "graph": {},
        "hyperedges": [],
        "nodes": [
            {"id": "m_k", "label": "K", "source_file": "m.py", "source_location": "L1", "file_type": "code"},
            {"id": "m_k_f", "label": ".f()", "source_file": "m.py", "source_location": "L2", "file_type": "code"},
            {"id": "m", "label": "m.py", "source_file": "m.py", "source_location": "L1", "file_type": "code"},
        ],
        "links": [
            {
                "source": "m_k",
                "target": "m_k_f",
                "relation": "method",
                "source_file": "m.py",
                "source_location": "L2",
                "confidence": "EXTRACTED",
            }
        ],
    }
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "g.json"
        p.write_text(json.dumps(doc))
        g = load_graph(p)
    r = g.site_node("m.py:2")
    assert (g.nodes[r.node_id].label, r.resolved_by) == (".f()", "enclosing")


def test_compose_site_is_not_code():
    r = G.site_node(f"docker-compose.yml:{line_of_compose()}")
    assert r.reason == "not_code" and r.node_id is None


def line_of_compose():
    return line_of("docker-compose.yml", "postgres:16")


def test_bare_path_site_is_malformed():
    assert G.site_node("go.mod").reason == "malformed"
    assert G.site_node("app/db.py:abc").reason == "malformed"


def test_unknown_file_is_file_not_in_graph():
    r = G.site_node("nowhere/x.py:3")
    assert r.reason == "file_not_in_graph" and r.node_id is None


def test_functions_named_and_file_node_lookups():
    assert [n.label for n in G.functions_in("cli.py")] == ["export()", "build_parser()", "main()"]
    assert G.file_node("cli.py").label == "cli.py"
    assert G.file_node("nowhere.py") is None
    assert {n.file for n in G.named("connect")} == {"app/db.py"}
    assert G.named("zzz") == []


def test_calls_graph_keeps_only_call_relations(tmp_path):
    doc = json.loads(write_calls_graph(RECORDED_GRAPH, tmp_path / "c.json").read_text())
    allowed = {token.split(":")[0] for token in CALL_RELATIONS}  # graphify relation names behind the tokens
    assert {link["relation"] for link in doc["links"]} <= allowed and doc["nodes"]


@pytest.mark.parametrize("name", sorted(CANDIDATES))
def test_calls_graph_keeps_exactly_the_relations_asked_for(name, tmp_path):
    out = write_calls_graph(RECORDED_WIDE_GRAPH, tmp_path / "calls.json", CANDIDATES[name])
    doc = json.loads(out.read_text(encoding="utf-8"))
    labels = {n["id"]: n["label"] for n in doc["nodes"]}
    kept = {link["relation"] for link in doc["links"]}
    method_targets = {labels[link["target"]] for link in doc["links"] if link["relation"] == "method"}
    if name == "calls_only":
        assert kept <= {"calls", "indirect_call"} and "calls" in kept
    elif name == "constructor":
        assert kept <= {"calls", "indirect_call", "inherits", "method"}
        assert method_targets == {".__init__()", ".constructor()"}
    else:
        assert ".read()" in method_targets and "uses" in kept


def test_unknown_relation_token_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="method:destructor"):
        write_calls_graph(RECORDED_WIDE_GRAPH, tmp_path / "calls.json", ("calls", "method:destructor"))
    assert not (tmp_path / "calls.json").exists()


@pytest.mark.parametrize("name", sorted(CANDIDATES))
def test_site_classification_does_not_depend_on_the_relations_followed(name, tmp_path):
    full = load_graph(RECORDED_GRAPH)
    narrowed = load_graph(write_calls_graph(RECORDED_GRAPH, tmp_path / "c.json", CANDIDATES[name]))
    sites = [s["site"] for dep in fixture_gate()["dependencies"] for s in dep["sites"]]
    assert sites
    for site in sites:
        assert narrowed.site_node(site) == full.site_node(site)


def _fake_run(record, returncode=0, write=True):
    def run(argv, **kwargs):
        record["argv"] = argv
        record["env"] = kwargs.get("env", {})
        if write:
            out = Path(kwargs["env"]["GRAPHIFY_OUT"])
            out.mkdir(parents=True, exist_ok=True)
            (out / "graph.json").write_text("{}")
        return type("R", (), {"returncode": returncode, "stdout": "", "stderr": "boom"})()

    return run


def test_build_graph_sets_graphify_out_and_returns_graph_json(tmp_path):
    record = {}
    root = tmp_path / "repo"
    root.mkdir()
    out = tmp_path / "out"
    result = build_graph(root, out, run=_fake_run(record))
    assert result == out / "graph.json"
    assert record["env"]["GRAPHIFY_OUT"] == str(out)
    assert record["env"]["GRAPHIFY_NO_AUTO_REFRESH"] == "1"  # else it rewrites its skill in the user's home
    assert record["argv"] == ["graphify", "update", str(root)]


def test_build_graph_without_binary_names_the_install_command(tmp_path):
    def run(argv, **kwargs):
        raise FileNotFoundError("graphify")

    with pytest.raises(GraphBuildError, match="uv tool install graphifyy"):
        build_graph(tmp_path, tmp_path / "out", run=run)


def test_build_graph_nonzero_exit_or_missing_output_raises(tmp_path):
    with pytest.raises(GraphBuildError, match="exit 1"):
        build_graph(tmp_path, tmp_path / "o1", run=_fake_run({}, returncode=1))
    with pytest.raises(GraphBuildError, match=r"graph\.json"):
        build_graph(tmp_path, tmp_path / "o2", run=_fake_run({}, write=False))


def test_graphify_version_parses_and_rejects(tmp_path):
    ok = lambda argv, **kw: type("R", (), {"returncode": 0, "stdout": "graphify 0.9.123\n", "stderr": ""})()  # noqa: E731
    assert graphify_version(run=ok) == "0.9.123"

    def missing(argv, **kw):
        raise FileNotFoundError("graphify")

    with pytest.raises(GraphBuildError, match="uv tool install graphifyy"):
        graphify_version(run=missing)


def test_load_graph_rejects_a_document_without_nodes(tmp_path):
    p = tmp_path / "g.json"
    p.write_text("{}")
    with pytest.raises(GraphBuildError, match="nodes"):
        load_graph(p)
