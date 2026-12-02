# tests/test_exposure_entrypoints.py
import collections
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import FIXTURE_FILES, RECORDED_GRAPH, line_of
from exposurelib.codegraph import load_graph
from exposurelib.entrypoints import LineCache, resolve_entry
from repobuilder import build_repo

G = load_graph(RECORDED_GRAPH)


@pytest.fixture
def repo(tmp_path):
    return build_repo(tmp_path, FIXTURE_FILES)


@pytest.mark.parametrize(
    ("entry", "evidence", "label"),
    [
        ("POST /orders", [], "create_order()"),  # decorator line -> next def; must not match "/orders/{id}/cancel"
        ("POST /orders/{id}/cancel", [], "cancel_order()"),
        ("GET /admin/report", [], "export_report()"),  # handler named on the registration line
        ("orders-cli export", ["README.md:3", f"cli.py:{line_of('cli.py', 'set_defaults')}"], "export()"),
        ("cli.py", [], "main()"),
        ("cli.py::export", [], "export()"),
    ],
)
def test_resolves(entry, evidence, label, repo):
    r = resolve_entry(G, repo, entry, evidence)
    assert r.node_id is not None and G.nodes[r.node_id].label == label
    assert (r.resolved_by, r.reason) == ("heuristic", None)


def test_node_id_entry_point_resolves_to_itself(repo):
    r = resolve_entry(G, repo, "cli_export", [])
    assert r.node_id == "cli_export"


def test_bare_path_without_main_resolves_to_the_file_node(repo):
    r = resolve_entry(G, repo, "app/db.py", [])
    assert G.nodes[r.node_id].label == "db.py"


def test_ui_entry_without_evidence_is_no_match(repo):
    r = resolve_entry(G, repo, "Settings page > Export button", [])
    assert (r.node_id, r.reason) == (None, "no_match")


def test_two_anchors_naming_different_handlers_are_ambiguous(repo):
    create = line_of("app/routes.py", 'route("POST", "/orders")')
    ev = [f"app/routes.py:{create}", f"app/routes.py:{line_of('app/routes.py', '/healthz')}"]
    r = resolve_entry(G, repo, "whatever", ev)
    assert r.node_id is None and r.reason == "ambiguous"
    assert {G.nodes[c].label for c in r.candidates} == {"create_order()", "healthz()"}


def test_registration_function_is_never_the_answer(repo):
    r = resolve_entry(G, repo, "x", [f"app/admin.py:{line_of('app/admin.py', 'router.add')}"])
    assert G.nodes[r.node_id].label == "export_report()"


def test_evidence_is_tried_before_the_text_search(repo):
    ev = [f"app/routes.py:{line_of('app/routes.py', '/healthz')}"]
    r = resolve_entry(G, repo, "POST /orders", ev)
    assert G.nodes[r.node_id].label == "healthz()"


def test_evidence_in_a_file_without_code_nodes_or_beyond_the_file_is_ignored(repo):
    r = resolve_entry(G, repo, "nothing here", ["docker-compose.yml:3", "app/db.py:999", "gone.py:1"])
    assert (r.node_id, r.reason) == (None, "no_match")


def test_files_are_read_once_across_journeys(repo, monkeypatch):
    reads = collections.Counter()
    real = Path.read_text

    def counting(self, *args, **kwargs):
        reads[str(self)] += 1
        return real(self, *args, **kwargs)

    entries = ("POST /orders", "POST /orders/{id}/cancel", "GET /admin/report")
    expected = [resolve_entry(G, repo, entry, []) for entry in entries]
    monkeypatch.setattr(Path, "read_text", counting)
    cache = LineCache(repo)
    assert [resolve_entry(G, repo, entry, [], cache) for entry in entries] == expected
    assert reads and max(reads.values()) == 1


def test_a_cache_for_another_root_is_refused(repo, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(ValueError, match="cache reads"):
        resolve_entry(G, repo, "POST /orders", [], LineCache(other))


def test_an_unreadable_file_is_read_once_and_remembered_as_none(tmp_path, monkeypatch):
    calls = []
    real = Path.read_text

    def failing(self, *args, **kwargs):
        calls.append(self)
        if self.name == "locked.py":
            raise PermissionError("denied")
        return real(self, *args, **kwargs)

    (tmp_path / "locked.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(Path, "read_text", failing)
    cache = LineCache(tmp_path)
    assert cache.lines("locked.py") is None
    assert cache.lines("locked.py") is None
    assert len(calls) == 1
