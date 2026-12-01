# tests/test_chaos_plumbing.py
import copy
import json
import os
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "test-integration" / "scripts"))
sys.path.insert(0, str(REPO / "tests"))

import schema_check
from chaoslib import schema
from chaoslib.cli import (
    ChaosError,
    JsonErrorParser,
    destination,
    read_json_object,
    run_guarded,
    write_text_exclusive,
)

EXAMPLE = REPO / "test-integration" / "references" / "contracts" / "examples" / "chaos-plan.example.json"


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_validator_matches_schema_check_on_the_example():
    doc, sch = _example(), schema.load_schema()
    assert schema.validate(doc, sch) == []
    assert schema_check.validate(doc, sch) == []


def _drop_required(doc):
    del doc["run_protocol"]


def _unknown_key(doc):
    doc["bogus"] = 1


def _wrong_type(doc):
    doc["scenarios"] = 7


def _bad_enum(doc):
    doc["scenarios"][0]["status"] = "bogus"


def _null(doc):
    doc["scenarios"][0]["id"] = None


def _protocol_steps(count):
    def mutate(doc):
        doc["run_protocol"] = [doc["run_protocol"][0]] * count

    return mutate


def _empty_findings(doc):
    doc["scenarios"][0]["findings"] = []


def _string_for_array(doc):
    doc["scenarios"][0]["findings"] = "x"


@pytest.mark.parametrize(
    "mutate",
    [
        _drop_required,
        _unknown_key,
        _wrong_type,
        _bad_enum,
        _null,
        _protocol_steps(5),
        _protocol_steps(7),
        _empty_findings,
        _string_for_array,
        lambda doc: doc.clear(),
    ],
)
def test_validator_parity_on_mutations(mutate):
    doc, sch = copy.deepcopy(_example()), schema.load_schema()
    mutate(doc)
    ours = schema.validate(doc, sch)
    assert ours == schema_check.validate(doc, sch)
    assert ours


def test_validator_parity_on_a_non_object_top_level():
    sch = schema.load_schema()
    for doc in ([], "x", 7, None):
        ours = schema.validate(doc, sch)
        assert ours and ours == schema_check.validate(doc, sch)


def test_validator_rejects_item_count_bounds():
    sch = {"type": "array", "minItems": 1, "maxItems": 2}
    assert schema.validate([], sch) == schema_check.validate([], sch) != []
    assert schema.validate([1, 2, 3], sch) == schema_check.validate([1, 2, 3], sch) != []


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{",
        b"\xff\xfe",
        b"[]",
        b'"x"',
        b"7",
        b"null",
        b"[" * 100000 + b"]" * 100000,
        b'{"a": ' + b"9" * 5000 + b"}",
        b'{"a": NaN',
    ],
)
def test_read_json_object_rejects(tmp_path, content):
    path = tmp_path / "in.json"
    path.write_bytes(content)
    with pytest.raises(ChaosError) as info:
        read_json_object(path, "resilience")
    assert str(info.value).startswith("resilience: ")
    assert str(path) in str(info.value)


def test_read_json_object_missing_file_and_directory(tmp_path):
    for path in (tmp_path / "absent.json", tmp_path):
        with pytest.raises(ChaosError) as info:
            read_json_object(path, "resilience")
        assert str(info.value).startswith(f"resilience: {path}: ")


def test_read_json_object_accepts_an_object(tmp_path):
    path = tmp_path / "in.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    assert read_json_object(path, "resilience") == {"a": 1}


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    return repo


def _dest(out, repo, inputs=()):
    return destination(out, suffixes=(".json",), target=str(repo), inputs=list(inputs))


def test_destination_accepts_an_outside_path(tmp_path):
    repo = _repo(tmp_path)
    out = tmp_path / "plan.json"
    assert _dest(out, repo) == out.resolve()


def test_destination_rejects_inside_target(tmp_path):
    repo = _repo(tmp_path)
    with pytest.raises(ChaosError, match="inside"):
        _dest(repo / "plan.json", repo)


def test_destination_rejects_through_a_symlink_into_target(tmp_path):
    repo = _repo(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(ChaosError, match="inside"):
        _dest(link / "plan.json", repo)
    file_link = tmp_path / "plan.json"
    file_link.symlink_to(repo / "plan.json")
    with pytest.raises(ChaosError, match="inside"):
        _dest(file_link, repo)


def test_destination_rejects_relative_target(tmp_path):
    with pytest.raises(ChaosError, match="absolute"):
        destination(tmp_path / "plan.json", suffixes=(".json",), target="repo", inputs=[])


def test_destination_rejects_bad_suffix_missing_parent_directory_and_input_collision(tmp_path):
    repo = _repo(tmp_path)
    with pytest.raises(ChaosError, match=r"\.json"):
        _dest(tmp_path / "plan.txt", repo)
    with pytest.raises(ChaosError, match="parent directory"):
        _dest(tmp_path / "nope" / "plan.json", repo)
    with pytest.raises(ChaosError, match="directory"):
        _dest(_make_dir(tmp_path / "d.json"), repo)
    source = tmp_path / "in.json"
    source.write_text("{}", encoding="utf-8")
    with pytest.raises(ChaosError, match="input"):
        _dest(source, repo, inputs=[source])


def _make_dir(path):
    path.mkdir()
    return path


def _temps(directory):
    return list(directory.glob("*.tmp"))


def test_write_creates_a_new_file(tmp_path):
    path = tmp_path / "chaos-plan.json"
    write_text_exclusive(path, "new", force=False)
    assert path.read_text(encoding="utf-8") == "new"
    assert not _temps(tmp_path)


def test_write_refuses_existing_without_force(tmp_path):
    path = tmp_path / "chaos-plan.json"
    path.write_text("original", encoding="utf-8")
    with pytest.raises(ChaosError, match="--force"):
        write_text_exclusive(path, "new", force=False)
    assert path.read_text(encoding="utf-8") == "original"
    assert not _temps(tmp_path)


def test_write_replaces_with_force(tmp_path):
    path = tmp_path / "chaos-plan.json"
    path.write_text("original", encoding="utf-8")
    write_text_exclusive(path, "new", force=True)
    assert path.read_text(encoding="utf-8") == "new"
    assert not _temps(tmp_path)


def test_write_leaves_no_temp_file_on_failure(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("link failed")

    monkeypatch.setattr(os, "link", boom)
    path = tmp_path / "chaos-plan.json"
    with pytest.raises(OSError, match="link failed"):
        write_text_exclusive(path, "new", force=False)
    assert not _temps(tmp_path)
    assert not path.exists()


def test_stale_temp_file_from_a_killed_run_does_not_block(tmp_path):
    (tmp_path / ".chaos-plan.json.dead.tmp").write_text("junk", encoding="utf-8")
    path = tmp_path / "chaos-plan.json"
    write_text_exclusive(path, "new", force=False)
    assert path.read_text(encoding="utf-8") == "new"


def test_run_guarded_returns_the_exit_status_of_main():
    assert run_guarded(lambda argv: 0) == 0
    assert run_guarded(lambda argv: 1) == 1


def test_run_guarded_passes_argv_through():
    seen = []
    run_guarded(lambda argv: seen.append(argv) or 0, ["a"])
    assert seen == [["a"]]


def test_run_guarded_reports_chaos_error(capsys):
    def main(_argv):
        raise ChaosError("boom")

    assert run_guarded(main) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == {"error": "boom"}


@pytest.mark.parametrize("exc", [RecursionError("deep"), KeyError("k"), ZeroDivisionError("z" * 500)])
def test_run_guarded_reports_unexpected_errors_without_traceback(capsys, exc):
    def main(_argv):
        raise exc

    assert run_guarded(main) == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    lines = err.splitlines()
    assert len(lines) == 1
    message = json.loads(lines[0])["error"]
    assert message.startswith(f"internal error: {type(exc).__name__}: ")
    assert len(message) <= len(f"internal error: {type(exc).__name__}: ") + 200


def test_run_guarded_lets_system_exit_pass_through():
    def main(_argv):
        raise SystemExit(0)

    with pytest.raises(SystemExit):
        run_guarded(main)


def test_parser_usage_error_is_json(capsys):
    parser = JsonErrorParser(prog="x")
    parser.add_argument("--n", required=True)
    with pytest.raises(SystemExit) as info:
        parser.parse_args([])
    assert info.value.code == 2
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1
    assert json.loads(err)["error"].startswith("usage: ")


def test_parser_help_stays_plain_text(capsys):
    parser = JsonErrorParser(prog="x")
    with pytest.raises(SystemExit) as info:
        parser.parse_args(["--help"])
    assert info.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: x")
