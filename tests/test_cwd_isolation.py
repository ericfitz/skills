"""A test that changes the working directory does not leak it into the next one (#156)."""

import os
from pathlib import Path

START = os.getcwd()


def test_a_test_may_change_directory():
    os.chdir(Path(__file__).parent)


def test_the_next_test_starts_where_the_run_started():
    assert os.getcwd() == START
