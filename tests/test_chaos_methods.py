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


EXPECTED_MODES = {
    "unavailable": ["stop_service", "pause_process"],
    "error_response": ["inject_error_response"],
    "high_latency": ["delay"],
    "low_throughput": ["bandwidth_throttle", "rate_throttle"],
    "unreachable": ["block_traffic"],
    "unresolvable": ["break_name_resolution"],
    "authentication_failed": ["supply_invalid_credential", "revoke_and_reissue_credential"],
    "authorization_denied": ["remove_permission"],
    "insufficient_resource": ["lower_resource_limit", "consume_resource"],
    "config_missing": ["unset_config"],
    "config_invalid": ["corrupt_config"],
}


def test_all_mode_mappings_are_pinned():
    assert load_methods()["modes"] == EXPECTED_MODES


def test_every_shipped_class_is_used_and_documented():
    table = load_methods()
    used = {c for classes in table["modes"].values() for c in classes}
    assert used == set(table["classes"])
    for name, entry in table["classes"].items():
        assert entry["description"].strip() and entry["restore"].strip(), name


def test_only_revoke_and_reissue_is_irreversible():
    classes = load_methods()["classes"]
    irreversible = {n for n, e in classes.items() if not e["reversible"]}
    assert irreversible == {"revoke_and_reissue_credential"}


def test_every_shipped_mode_has_a_reversible_method():
    table = load_methods()
    for mode in table["modes"]:
        first = methods_for(table, mode)[0]
        assert first["reversible"] is True, mode


def test_a_mode_with_only_irreversible_methods_is_still_returned():
    table = {
        "classes": {"a": _class(False), "b": _class(False)},
        "modes": {"unavailable": ["a", "b"]},
    }
    assert [m["class"] for m in methods_for(table, "unavailable")] == ["a", "b"]


def test_credential_texts_never_ask_to_print_or_record_a_value():
    text = load_methods()["classes"]["supply_invalid_credential"]
    assert "never print or record" in (text["description"] + text["restore"]).lower()


def test_unset_config_covers_every_config_source():
    desc = load_methods()["classes"]["unset_config"]["description"]
    for source in ("environment", "file", "flag", "remote"):
        assert source in desc


STATE_DEPENDENT = (
    "rate_throttle",
    "remove_permission",
    "lower_resource_limit",
    "unset_config",
    "corrupt_config",
)


def test_remove_permission_restore_names_where_the_grant_is_recorded():
    restore = load_methods()["classes"]["remove_permission"]["restore"]
    assert "reattach the grant from the definition recorded immediately before injecting" in restore
    # the record is the scenario's restore_state, filled at the baseline step before injecting; the text names the
    # moment, not the step
    assert "baseline" not in restore


@pytest.mark.parametrize("name", STATE_DEPENDENT)
def test_state_dependent_restores_restore_from_a_record_made_before_injecting(name):
    restore = load_methods()["classes"][name]["restore"]
    assert "recorded immediately before injecting" in restore
    assert restore.endswith("if it was not recorded, stop and ask the user")


def test_restore_texts_point_at_the_record_made_before_injecting_not_at_a_baseline_capture():
    for name, entry in load_methods()["classes"].items():
        text = entry["restore"].lower()
        assert "baseline" not in text and "captured" not in text, name


def test_consume_resource_is_bounded_and_cleans_only_its_own_file():
    entry = load_methods()["classes"]["consume_resource"]
    assert "bounded" in entry["description"]
    assert "scratch file it created" in entry["restore"]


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


def _empty_description(t):
    t["classes"]["alpha"]["description"] = "  "


def _empty_restore(t):
    t["classes"]["alpha"]["restore"] = ""


def _empty_class_id(t):
    t["classes"][""] = _class()
    t["modes"]["unavailable"].append("")


def _empty_classes(t):
    t["classes"] = {}
    t["modes"] = {}


def _empty_modes(t):
    t["modes"] = {}


def _unhashable_class_in_mode(t):
    t["modes"]["unavailable"].append([])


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
        (_empty_description, "alpha"),
        (_empty_restore, "alpha"),
        (_empty_class_id, "empty"),
        (_empty_classes, "classes"),
        (_empty_modes, "modes"),
        (_unhashable_class_in_mode, "unavailable"),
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


_DUP_CLASS = (
    '{"classes": {"a": {"description": "d", "reversible": true, "restore": "r"},'
    ' "a": {"description": "d", "reversible": false, "restore": "r"}},'
    ' "modes": {"unavailable": ["a"]}}'
)
_DUP_MODE = (
    '{"classes": {"a": {"description": "d", "reversible": true, "restore": "r"}},'
    ' "modes": {"unavailable": ["a"], "unavailable": ["a"]}}'
)
_DUP_FIELD = (
    '{"classes": {"a": {"description": "d", "reversible": true, "reversible": false,'
    ' "restore": "r"}}, "modes": {"unavailable": ["a"]}}'
)


@pytest.mark.parametrize(
    ("text", "needle"),
    [(_DUP_CLASS, "'a'"), (_DUP_MODE, "'unavailable'"), (_DUP_FIELD, "'reversible'")],
    ids=["class", "mode", "field"],
)
def test_load_methods_rejects_duplicate_keys(tmp_path, text, needle):
    path = tmp_path / "dup.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=f"duplicate key {needle}"):
        load_methods(path)


@pytest.mark.parametrize(
    ("data", "needle"),
    [
        (b"[]", "top level must be an object"),
        (b"3", "top level must be an object"),
        (b"{not json", "cannot read"),
        (b"", "cannot read"),
        (b"\xff\xfe\x00bad", "cannot read"),
        (b"\xef\xbb\xbf{}", "cannot read"),
        (b"[" * 200000, "cannot read"),
        (b'{"a":' * 50000, "cannot read"),
        (b"1" * 20000, "cannot read"),
        (b'{"classes": NaN, "modes": {}}', "must be a non-empty object"),
    ],
    ids=[
        "list",
        "int",
        "malformed",
        "empty",
        "non-utf8",
        "bom",
        "deep-array",
        "deep-object",
        "huge-int",
        "nan",
    ],
)
def test_load_methods_rejects_hostile_files(tmp_path, data, needle):
    path = tmp_path / "bad.json"
    path.write_bytes(data)
    with pytest.raises(ValueError, match=needle):
        load_methods(path)


def test_load_methods_rejects_a_missing_file(tmp_path):
    with pytest.raises(ValueError, match=r"nope\.json"):
        load_methods(tmp_path / "nope.json")


def test_load_methods_rejects_a_directory(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        load_methods(tmp_path)


def test_load_methods_rejects_nul_in_path(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        load_methods(Path(str(tmp_path / "a") + "\0b"))


@pytest.mark.parametrize("bad", [None, 5, [], b"x"])
def test_load_methods_rejects_non_path_arguments(bad):
    with pytest.raises(ValueError, match="cannot read"):
        load_methods(bad)


@pytest.mark.parametrize("mode", [[], {}, None, 3])
def test_methods_for_rejects_non_string_modes(mode):
    with pytest.raises(ValueError, match="mode"):
        methods_for(load_methods(), mode)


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
        # runfiles.py and runtables.py are deliberately the same generated modules in every plugin that uses them (#156)
        assert not ((mine & _top_level_names(other)) - {"runfiles", "runtables"}), other
