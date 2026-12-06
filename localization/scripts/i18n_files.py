"""Where the localization scripts find the project root, the i18n config, locale files and their run (#156).

Standard library and ``runfiles`` only. The root is the git top level (the working directory outside a repository);
the config is read at ``<root>/.claude/i18n.config.json`` and nowhere else; locale files stay inside the repository.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
from pathlib import Path

import runfiles

CONFIG_RELPATH = ".claude/i18n.config.json"


class I18nError(Exception):
    """A problem the user can fix; the message is one plain line."""


def project_root() -> Path:
    try:
        return runfiles.cli_target(None)
    except runfiles.RunFilesError as exc:
        raise I18nError(str(exc)) from exc


def load_config(root: Path) -> dict | None:
    """The config at the top level, or None when absent; I18nError when unusable."""
    path = root / CONFIG_RELPATH
    if not path.exists():
        return None
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise I18nError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(config, dict):
        raise I18nError(f"{path} must hold a JSON object")
    for required in ("locales_dir", "master_locale"):
        if required not in config:
            raise I18nError(f"{path} is missing the required key {required!r}")
    if "dedupe_plan_file" in config:
        raise I18nError(
            f"{path} carries dedupe_plan_file, which is no longer read: the dedupe plan is written to the run as "
            "dedupe-plan.<run_id>.txt. Remove the key."
        )
    config.setdefault("file_extension", "json")
    return config


def project_file(root: Path, value: str, *, label: str) -> Path:
    try:
        return runfiles.project_file(root, value, label=label)
    except (runfiles.RunFilesError, ValueError) as exc:  # ValueError: an embedded NUL
        raise I18nError(str(exc)) from exc


def _plain_name(config: dict, key: str) -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise I18nError(f"{CONFIG_RELPATH}: {key!r} must be a non-empty string")
    if "/" in value or os.sep in value or "\\" in value or ".." in value or "\0" in value or value.startswith("~"):
        raise I18nError(f"{CONFIG_RELPATH}: {key!r} is {value!r}; give a plain name with no path separators, NUL or '..'")
    return value


def locale_files(root: Path, config: dict) -> tuple[Path, list[Path]]:
    """The master locale file and the other locale files of ``locales_dir``, sorted; each kept inside the repository."""
    if not isinstance(config.get("locales_dir"), str):
        raise I18nError(f"{CONFIG_RELPATH}: 'locales_dir' must be a string")
    master_name = _plain_name(config, "master_locale")
    ext = _plain_name(config, "file_extension")
    locales_dir = project_file(root, config["locales_dir"], label="locales_dir")

    def inside(path: Path, label: str) -> Path:
        return project_file(root, os.path.relpath(path, root), label=label)

    master = inside(locales_dir / f"{master_name}.{ext}", "master_locale")
    others = []
    for path in sorted(locales_dir.glob(f"*.{ext}")):
        if path != master:
            others.append(inside(path, f"locales_dir entry {path.name}"))
    return master, others


def vet_run_arg(value: str | None) -> None:
    if value is not None and not runfiles.is_run_id(value):
        raise I18nError(f"--run {value!r} is not a run id; pass the id printed as 'Run: <run_id>'")


def get_run(root: Path, run_id: str | None, *, skill: str, script: str) -> runfiles.Run:
    try:
        if run_id is None:
            return runfiles.open_run(root, skill=skill, script=script)
        return runfiles.join_run(root, run_id, script=script)
    except runfiles.RunFilesError as exc:
        raise I18nError(str(exc)) from exc


def back_up(run, skill: str, root: Path, path: Path) -> Path:
    """Copy ``path`` into the run's scratch for ``skill``, keeping its place under ``root``; the first copy wins."""
    try:
        base = runfiles.scratch(run, skill)
        target = base / path.relative_to(root)
    except (runfiles.RunFilesError, ValueError) as exc:
        raise I18nError(str(exc)) from exc
    real_base = Path(os.path.realpath(base))
    real_parent = Path(os.path.realpath(target.parent))  # resolves a link planted in the scratch directory
    if real_parent != real_base and real_base not in real_parent.parents:
        raise I18nError(f"the backup of {path} would land outside {base}; refusing")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "xb") as out:
            try:
                with open(path, "rb") as source:
                    shutil.copyfileobj(source, out)
            except BaseException:
                out.close()
                target.unlink(missing_ok=True)
                raise
    except FileExistsError:
        pass
    return target


def replace_file(path: Path, text: str) -> None:
    """Write ``text`` over ``path`` through a staged sibling and ``os.replace``, keeping the permission bits."""
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o644
    staged = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(staged, mode)
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
