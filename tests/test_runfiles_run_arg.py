"""``--run`` is validated before any path is built (#156)."""

from __future__ import annotations

import builtins
import os
import subprocess
import sys

import pytest
import runfiles

VERBS = {
    "path": ["stack.json"],
    "draft": ["stack.json"],
    "seal": ["stack.json"],
    "revise": ["stack.json"],
    "scratch": ["--skill", "discover:stack"],
}
BAD = ["../x", "/etc/passwd", "", f"{runfiles.EXAMPLE_RUN_ID}\n", runfiles.EXAMPLE_RUN_ID.upper()]


def argv(verb: str, value: str) -> list[str]:
    return [verb, "--run", value, *VERBS[verb]]


@pytest.mark.parametrize("value", BAD)
@pytest.mark.parametrize("verb", VERBS)
def test_run_value_is_validated_before_any_path_is_built(verb, value, estack_tmp, capsys, monkeypatch):
    done = subprocess.run(
        [sys.executable, runfiles.__file__, *argv(verb, value)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 2, done.stderr
    assert "error" in done.stderr
    assert list(estack_tmp.iterdir()) == []

    def boom(*args, **kwargs):
        raise AssertionError("the filesystem was touched")

    with monkeypatch.context() as patched:
        for owner, name in ((os, "scandir"), (os, "stat"), (os, "mkdir"), (builtins, "open")):
            patched.setattr(owner, name, boom)
        assert runfiles.main(argv(verb, value)) == 2
    assert list(estack_tmp.iterdir()) == []
    assert "error" in capsys.readouterr().err
