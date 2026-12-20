"""Shared pytest fixtures."""

import os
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


@pytest.fixture(autouse=True)
def restore_cwd(monkeypatch):
    """Put the working directory back after any test; ``bump``'s verbs change into the git top level (#156)."""
    monkeypatch.chdir(os.getcwd())


@pytest.fixture(autouse=True)
def restore_environ():
    """Put ``os.environ`` back after any test; fixtures such as ``gitcleanup_fixture`` set PATH and git identity."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)
