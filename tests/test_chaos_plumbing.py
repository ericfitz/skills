# tests/test_chaos_plumbing.py
import copy
import errno
import hashlib
import json
import os
import re
import stat
import sys
import threading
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
    read_json_object_with_sha256,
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


def _empty_protocol(doc):
    doc["run_protocol"] = []


def _string_for_array(doc):
    doc["run_protocol"] = "x"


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
        _empty_protocol,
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
        b'{"a": NaN}',
        b'{"a": Infinity}',
        b'{"a": -Infinity}',
        b'{"a": 1e999}',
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

    def message(out, **kwargs) -> str:
        with pytest.raises(ChaosError) as caught:
            _dest(out, repo, **kwargs)
        assert "NUL" not in str(caught.value)  # never re-wrapped as an invalid-character error
        return str(caught.value)

    bad = tmp_path / "plan.txt"
    assert message(bad).startswith(f"{bad}: output must end in .json")
    missing = tmp_path / "nope" / "plan.json"
    assert message(missing).startswith(f"{missing}: parent directory does not exist")
    folder = _make_dir(tmp_path / "d.json")
    assert message(folder).startswith(f"{folder}: is a directory")
    source = tmp_path / "in.json"
    source.write_text("{}", encoding="utf-8")
    assert message(source, inputs=[source]).startswith(f"{source}: output would overwrite input {source}")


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


def test_write_reports_an_os_error_as_chaos_error_and_leaves_nothing(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "link", boom)
    path = tmp_path / "chaos-plan.json"
    with pytest.raises(ChaosError) as info:
        write_text_exclusive(path, "new", force=False)
    assert str(info.value) == f"{path}: cannot write (No space left on device)"
    assert not _temps(tmp_path)
    assert not path.exists()


def test_write_reports_a_replace_error_as_chaos_error(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "replace", boom)
    path = tmp_path / "chaos-plan.json"
    with pytest.raises(ChaosError, match="cannot write"):
        write_text_exclusive(path, "new", force=True)
    assert not _temps(tmp_path)


@pytest.mark.parametrize("code", [errno.EPERM, errno.ENOTSUP, errno.EXDEV])
def test_write_falls_back_to_exclusive_create_when_hard_links_are_unsupported(tmp_path, monkeypatch, code):
    def no_links(*_args, **_kwargs):
        raise OSError(code, "no hard links here")

    monkeypatch.setattr(os, "link", no_links)
    path = tmp_path / "chaos-plan.json"
    write_text_exclusive(path, "new", force=False)
    assert path.read_text(encoding="utf-8") == "new"
    assert not _temps(tmp_path)
    with pytest.raises(ChaosError, match="--force"):
        write_text_exclusive(path, "other", force=False)
    assert path.read_text(encoding="utf-8") == "new"
    assert not _temps(tmp_path)


def test_stale_temp_files_from_a_killed_run_do_not_block_or_get_clobbered(tmp_path):
    stale = [
        ".chaos-plan.json.dead.tmp",
        ".chaos-plan.json.tmp",
        ".chaos-plan.json.tmp.tmp",
        "chaos-plan.json.tmp",
        ".chaos-plan.json",
    ]
    for name in stale:
        (tmp_path / name).write_text("junk", encoding="utf-8")
    path = tmp_path / "chaos-plan.json"
    write_text_exclusive(path, "new", force=False)
    assert path.read_text(encoding="utf-8") == "new"
    for name in stale:
        assert (tmp_path / name).read_text(encoding="utf-8") == "junk"


def test_each_write_uses_a_fresh_temp_name(tmp_path, monkeypatch):
    names = []
    real_link = os.link

    def spy(src, dst, *args, **kwargs):
        names.append(Path(src).name)
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", spy)
    for index in range(3):
        write_text_exclusive(tmp_path / f"plan{index}.json", "x", force=False)
    assert len(names) == 3
    assert len({n.split(".", 2)[2] for n in names}) == 3
    assert all(n.startswith(".plan") and n.endswith(".tmp") for n in names)


def test_write_is_byte_identical_for_newlines(tmp_path):
    path = tmp_path / "chaos-plan.json"
    write_text_exclusive(path, "a\nb\r\n", force=False)
    assert path.read_bytes() == b"a\nb\r\n"


def test_concurrent_writers_without_force_have_exactly_one_winner(tmp_path):
    path = tmp_path / "chaos-plan.json"
    barrier = threading.Barrier(8)
    outcomes = [None] * 8

    def worker(index):
        barrier.wait()
        try:
            write_text_exclusive(path, f"writer-{index}", force=False)
            outcomes[index] = "ok"
        except ChaosError as exc:
            outcomes[index] = str(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert outcomes.count("ok") == 1
    assert sum("--force" in str(o) for o in outcomes) == 7
    winner = outcomes.index("ok")
    assert path.read_text(encoding="utf-8") == f"writer-{winner}"
    assert not _temps(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["chaos-plan.json"]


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


# --- validator type semantics (each case pairs with schema_check) ---

_TYPED = [
    ({"type": "integer"}, True, False),
    ({"type": "integer"}, 1.5, False),
    ({"type": "integer"}, "1", False),
    ({"type": "integer"}, None, False),
    ({"type": "integer"}, 3, True),
    ({"type": "number"}, True, False),
    ({"type": "number"}, "1", False),
    ({"type": "number"}, None, False),
    ({"type": "number"}, 1.5, True),
    ({"type": "number"}, 2, True),
    ({"type": "boolean"}, 1, False),
    ({"type": "boolean"}, 0, False),
    ({"type": "boolean"}, "true", False),
    ({"type": "boolean"}, None, False),
    ({"type": "boolean"}, False, True),
    ({"type": "array"}, None, False),
    ({"type": "array"}, {}, False),
    ({"type": "array"}, [], True),
    ({"type": "object"}, None, False),
    ({"type": "object"}, [], False),
    ({"type": "string"}, None, False),
    ({"type": "string"}, 5, False),
    ({"type": "null"}, "x", False),
    ({"type": "null"}, 0, False),
    ({"type": "null"}, "", False),
    ({"type": "null"}, [], False),
    ({"type": "null"}, False, False),
    ({"type": "null"}, None, True),
    ({"type": ["string", "null"]}, None, True),
    ({"type": ["string", "null"]}, "x", True),
    ({"type": ["string", "null"]}, 5, False),
    ({"type": ["string", "null"]}, [], False),
    ({"type": ["integer", "null"]}, True, False),
    ({"type": ["integer", "null"]}, 7, True),
    ({"type": ["integer", "null"]}, None, True),
]


@pytest.mark.parametrize(("sch", "value", "valid"), _TYPED)
def test_validator_type_semantics(sch, value, valid):
    ours = schema.validate(value, sch)
    assert (ours == []) is valid
    assert ours == schema_check.validate(value, sch)


def test_union_type_error_names_every_alternative():
    assert schema.validate(5, {"type": ["string", "null"]}) == ["$: expected type string|null, got int"]


def test_unknown_schema_type_fails_with_a_named_error():
    errors = schema.validate("x", {"type": "strnig"})
    assert errors and "strnig" in errors[0]
    errors = schema.validate("x", {"type": ["string", "strnig"]})
    assert errors and "strnig" in errors[0]


# --- read_json_object hardening ---


def test_read_json_object_names_non_finite_numbers(tmp_path):
    for body in (b'{"a": NaN}', b'{"a": 1e999}', b'{"a": [Infinity]}'):
        path = tmp_path / "in.json"
        path.write_bytes(body)
        with pytest.raises(ChaosError, match="non-finite"):
            read_json_object(path, "resilience")


def test_read_json_object_accepts_finite_floats(tmp_path):
    path = tmp_path / "in.json"
    path.write_text('{"a": 1.5, "b": 1e3}', encoding="utf-8")
    assert read_json_object(path, "resilience") == {"a": 1.5, "b": 1000.0}


def test_read_json_object_refuses_a_fifo_without_hanging(tmp_path):
    fifo = tmp_path / "pipe.json"
    os.mkfifo(fifo)
    assert stat.S_ISFIFO(os.stat(fifo).st_mode)
    result = []

    def attempt():
        try:
            read_json_object(fifo, "resilience")
        except ChaosError as exc:
            result.append(str(exc))

    thread = threading.Thread(target=attempt, daemon=True)
    thread.start()
    thread.join(5)
    if thread.is_alive():  # regression: release the blocked reader so the suite can exit
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        thread.join(5)
        pytest.fail("read_json_object blocked on a FIFO")
    assert result and result[0].startswith(f"resilience: {fifo}: ") and "regular file" in result[0]


# --- destination hardening ---


def test_destination_rejects_a_case_flipped_target(tmp_path):
    repo = _repo(tmp_path)
    flipped = Path(str(repo).swapcase())
    if flipped == repo or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    with pytest.raises(ChaosError, match="inside"):
        _dest(repo / "plan.json", flipped)


def test_destination_rejects_inside_a_symlinked_target(tmp_path):
    repo = _repo(tmp_path)
    link = tmp_path / "repo-link"
    link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(ChaosError, match="inside"):
        _dest(repo / "plan.json", link)
    with pytest.raises(ChaosError, match="inside"):
        _dest(link / "plan.json", repo)


def test_destination_rechecks_the_suffix_on_the_resolved_output(tmp_path):
    repo = _repo(tmp_path)
    notes = tmp_path / "notes.txt"
    notes.write_text("keep", encoding="utf-8")
    alias = tmp_path / "alias.json"
    alias.symlink_to(notes)
    with pytest.raises(ChaosError, match=r"\.json"):
        _dest(alias, repo)
    assert notes.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("which", ["out", "target"])
def test_destination_names_a_nul_in_a_path(tmp_path, which):
    repo = _repo(tmp_path)
    out, target = tmp_path / "plan.json", str(repo)
    if which == "out":
        out = Path(str(tmp_path / "pl") + "\0an.json")
    else:
        target = str(repo) + "\0x"
    with pytest.raises(ChaosError, match="NUL"):
        destination(out, suffixes=(".json",), target=target, inputs=[])


def test_chaoslib_modules_use_absolute_imports():
    for path in sorted((REPO / "test-integration" / "scripts" / "chaoslib").glob("*.py")):
        assert not re.search(r"^from \.", path.read_text(encoding="utf-8"), re.MULTILINE), path.name


def test_read_json_object_with_sha256_hashes_the_bytes_it_parsed(tmp_path):
    path = tmp_path / "in.json"
    raw = b'{"a": 1}\r\n'
    path.write_bytes(raw)
    assert read_json_object_with_sha256(path, "synthesis") == ({"a": 1}, hashlib.sha256(raw).hexdigest())
