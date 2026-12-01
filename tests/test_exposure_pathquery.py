# tests/test_exposure_pathquery.py
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposurelib.pathquery import PathQueryError, PathResult, graphify_path, parse_path_output

FOUND = (
    "Shortest path (3 hops):\n  main() --calls [EXTRACTED]--> build_parser() --indirect_call [INFERRED 0.85]--> "
    "cmd_run() --calls [EXTRACTED]--> execute()\nPath confidence: INFERRED (weakest hop 2: indirect_call, score 0.85)\n"
)
NONE = "No directed path found between 'a' and 'b'. Re-run with --undirected to search ignoring edge direction.\n"


def test_found():
    r = parse_path_output(0, FOUND, "")
    assert (r.outcome, r.hops, r.confidence) == ("path", 3, "INFERRED") and r.text.startswith("main() --calls")


def test_no_path_is_exit_zero():
    assert parse_path_output(0, NONE, "").outcome == "no_path"


def test_exit_3_is_ambiguous():
    r = parse_path_output(3, "", "Ambiguous: 'main()' matches 19 nodes in different files.\n")
    assert r.outcome == "ambiguous"


def test_exit_4_is_no_node():
    assert parse_path_output(4, "", "No node matching 'zzz' found.\n").outcome == "no_node"


@pytest.mark.parametrize(("code", "out", "err"), [(0, "something new\n", ""), (1, "", "boom"), (2, "", "usage")])
def test_unrecognized_output_raises(code, out, err):
    with pytest.raises(PathQueryError, match=f"exit {code}"):
        parse_path_output(code, out, err)


def test_same_node_is_a_zero_hop_path_without_running():
    def run(*a, **k):
        raise AssertionError("must not run graphify")

    assert graphify_path("n1", "n1", Path("g.json"), run=run) == PathResult("path", 0, None, None)


def test_graphify_path_argv():
    seen = {}

    def run(argv, **kwargs):
        seen["argv"] = argv
        return type("R", (), {"returncode": 0, "stdout": NONE, "stderr": ""})()

    r = graphify_path("a", "b", Path("/x/g.json"), run=run)
    assert seen["argv"] == ["graphify", "path", "a", "b", "--graph", "/x/g.json"] and r.outcome == "no_path"


def test_graphify_path_missing_binary_raises(tmp_path):
    def run(*a, **k):
        raise FileNotFoundError("graphify")

    with pytest.raises(PathQueryError, match="uv tool install graphifyy"):
        graphify_path("a", "b", tmp_path / "g.json", run=run)
