"""Shared pytest fixtures."""

import tempfile

import pytest


@pytest.fixture(autouse=True)
def estack_tmp(tmp_path_factory, monkeypatch):
    """Point the platform temp dir at a per-test directory, so run roots never touch the real one (#156).

    ``runfiles.default_root()`` reads ``tempfile.gettempdir()`` on every call; in-process calls see
    ``tempfile.tempdir`` and subprocesses see ``TMPDIR``. Applies under pytest only.
    """
    directory = tmp_path_factory.mktemp("estack-tmp")
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    monkeypatch.setenv("TMPDIR", str(directory))
    return directory
