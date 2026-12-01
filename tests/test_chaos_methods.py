# tests/test_chaos_methods.py
import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "test-integration" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from chaoslib.methods import TABLE_PATH, load_methods, methods_for

VOCAB = REPO / "discover" / "references" / "failure-modes.json"


def _class(reversible=True):
    return {"description": "d", "reversible": reversible, "restore": "r"}


def _write(tmp_path, table):
    path = tmp_path / "table.json"
    path.write_text(json.dumps(table), encoding="utf-8")
    return path


def test_table_path_is_the_plugin_reference():
    assert TABLE_PATH == REPO / "test-integration" / "references" / "injection-methods.json"
    assert TABLE_PATH.is_file()


def test_every_vocabulary_mode_has_an_entry_and_nothing_else():
    vocab = {m["mode"] for m in json.loads(VOCAB.read_text(encoding="utf-8"))["modes"]}
    assert vocab == set(load_methods()["modes"])


def test_every_mode_has_at_least_one_method():
    for mode, classes in load_methods()["modes"].items():
        assert classes, mode


def test_spec_pinned_mappings():
    modes = load_methods()["modes"]
    assert modes["high_latency"] == ["delay"]
    assert modes["low_throughput"] == ["bandwidth_throttle", "rate_throttle"]


def test_every_shipped_class_is_reversible_and_used():
    table = load_methods()
    used = {c for classes in table["modes"].values() for c in classes}
    assert used == set(table["classes"])
    for name, entry in table["classes"].items():
        assert entry["reversible"] is True, name
        assert entry["description"] and entry["restore"], name


def test_methods_for_puts_reversible_first():
    table = {
        "classes": {"drop": _class(False), "block": _class(True)},
        "modes": {"unreachable": ["drop", "block"]},
    }
    got = methods_for(table, "unreachable")
    assert [m["class"] for m in got] == ["block", "drop"]
    assert set(got[0]) == {"class", "description", "reversible", "restore"}


def test_methods_for_keeps_table_order_otherwise():
    table = {
        "classes": {"a": _class(), "b": _class(), "c": _class(False), "d": _class()},
        "modes": {"unavailable": ["c", "b", "d", "a"]},
    }
    assert [m["class"] for m in methods_for(table, "unavailable")] == ["b", "d", "a", "c"]


def test_methods_for_unknown_mode_is_none():
    assert methods_for(load_methods(), "no_such_mode") is None


def _unknown_key(t):
    t["extra"] = {}


def _missing_restore(t):
    del t["classes"]["alpha"]["restore"]


def _bad_reversible(t):
    t["classes"]["alpha"]["reversible"] = "yes"


def _unknown_class(t):
    t["modes"]["unavailable"].append("ghost")


def _duplicate(t):
    t["modes"]["unavailable"].append("alpha")


def _unused(t):
    t["classes"]["orphan"] = _class()


def _bad_description(t):
    t["classes"]["alpha"]["description"] = 3


def _extra_field(t):
    t["classes"]["alpha"]["note"] = "x"


def _missing_modes(t):
    del t["modes"]


def _empty_mode(t):
    t["modes"]["unavailable"] = []


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (_unknown_key, "extra"),
        (_missing_restore, "alpha"),
        (_bad_reversible, "alpha"),
        (_unknown_class, "ghost"),
        (_duplicate, "alpha"),
        (_unused, "orphan"),
        (_bad_description, "alpha"),
        (_extra_field, "note"),
        (_missing_modes, "modes"),
        (_empty_mode, "unavailable"),
    ],
)
def test_load_methods_rejects(tmp_path, mutate, needle):
    table = {
        "classes": {"alpha": _class()},
        "modes": {"unavailable": ["alpha"]},
    }
    mutated = copy.deepcopy(table)
    mutate(mutated)
    with pytest.raises(ValueError, match=needle):
        load_methods(_write(tmp_path, mutated))


def test_load_methods_accepts_a_valid_synthetic_table(tmp_path):
    table = {"classes": {"alpha": _class()}, "modes": {"unavailable": ["alpha"]}}
    assert load_methods(_write(tmp_path, table)) == table


@pytest.mark.parametrize("text", ["[]", "3", "{not json", ""])
def test_load_methods_rejects_malformed_files(tmp_path, text):
    path = tmp_path / "bad.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        load_methods(path)


def test_load_methods_rejects_a_missing_file(tmp_path):
    with pytest.raises(ValueError, match="nope"):
        load_methods(tmp_path / "nope.json")


def _top_level_names(scripts: Path) -> set[str]:
    names = {p.stem for p in scripts.glob("*.py")}
    names |= {p.name for p in scripts.iterdir() if p.is_dir() and p.name != "__pycache__"}
    return names


def test_script_names_do_not_shadow_other_plugins():
    mine = _top_level_names(SCRIPTS)
    assert mine
    for other in REPO.glob("*/scripts"):
        if other == SCRIPTS:
            continue
        assert not (mine & _top_level_names(other)), other
