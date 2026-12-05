"""The shared stderr JSON error assertion accepts exactly what the CLIs promise and nothing looser."""

import json

import pytest
from stderr_json import last_error

ERROR = json.dumps({"error": "bad input"})


@pytest.mark.parametrize("text", [ERROR, ERROR + "\n", "\n" + ERROR + "\n\n", "warning: x\n" + ERROR])
def test_last_line_error_object_is_accepted(text):
    assert last_error(text) == {"error": "bad input"}


@pytest.mark.parametrize("text", [ERROR, ERROR + "\n", "\n" + ERROR + "\n\n"])
def test_only_accepts_a_lone_error_line(text):
    assert last_error(text, only=True) == {"error": "bad input"}


@pytest.mark.parametrize(
    "text",
    ["", "\n", '"error"', '["error"]', '{"x": 1}', ERROR + "\ntrailing noise", "Traceback (most recent call last):"],
)
def test_anything_else_is_rejected(text):
    with pytest.raises((AssertionError, json.JSONDecodeError)):
        last_error(text)


def test_only_rejects_lines_before_the_error():
    with pytest.raises(AssertionError, match="expected one stderr line"):
        last_error("usage: tool [-h]\n" + ERROR, only=True)
