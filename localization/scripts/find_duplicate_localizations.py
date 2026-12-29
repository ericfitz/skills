#!/usr/bin/env -S uv run --no-config --locked --directory / --script
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
# ]
# ///

"""Find duplicate values in an i18n master locale and emit a de-dup plan.

What it does
------------
Scans the master locale JSON for leaf string values that appear under more
than one key path, then writes a plan describing how to consolidate them.

Two output modes:

  * **Reference mode** (``--reference``): keep the best key, rewrite the
    other duplicate keys' values to ``"{{keeper.key.path}}"`` so they
    resolve transitively at lookup time. Non-destructive — preserves
    every dotted key but de-duplicates the underlying value.
  * **Legacy mode** (default): pick a canonical key (possibly moving it
    into a ``common.*`` section), and ask the caller to delete the
    duplicate keys and refactor references at callsites.

The "best" key for a duplicate group is chosen by:
  1. Whether it lives under ``common.*`` (preferred).
  2. Whether the leaf name is already proper ``camelCase``.
  3. Total path length (shorter wins).

Runs and the plan file
----------------------
The script opens a run for the project (as ``localization:backfill``) and
prints ``Run: <run_id>``; ``--run <run_id>`` joins an existing run of the same
project instead. The plan is written to that run as
``dedupe-plan.<run_id>.txt`` (``dedupe-plan.<run_id>.yaml`` with
``--format yaml``) and the script prints its path. A second plan in one run is
refused unless ``--force`` replaces it.

Configuration discovery
-----------------------
The project root is the git top level of the working directory (the working
directory itself outside a repository), so the script may be run from any
directory of the project. When invoked without ``--file`` it reads
``<root>/.claude/i18n.config.json`` and nowhere else (no walk-up). It derives
the master file path from:

  - ``locales_dir`` (required, relative to the root, inside the repository)
  - ``master_locale`` (required, a plain name)
  - ``file_extension`` (default ``"json"``)

``--file`` overrides the config-derived path; it is relative to the root and
must stay inside the repository. A config that still carries
``dedupe_plan_file`` is rejected.

Dependencies
------------
Standard library plus ``pyyaml`` (declared in the PEP 723 inline metadata
above) for optional YAML output. ``uv run`` installs ``pyyaml``, at the version
and hash of the committed lock file, in an isolated environment automatically.

Usage examples
--------------
``$START`` is this command, with SCRIPTS this file's directory. Started that
way, uv takes nothing from the project: not its package index, nor the
interpreter of its ``.venv``.

  uv run --no-config --locked --directory SCRIPTS --script SCRIPTS/find_duplicate_localizations.py --cwd "$PWD"

  # Config-derived master locale:
  $START --skippolicy --reference

  # Explicit master locale file:
  $START --file path/to/en-US.json --reference

  # YAML output:
  $START --reference --format yaml

  # Another pass in the same run (verify after applying the plan):
  $START --reference --run <run_id> --force
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import i18n_files
import yaml

import runfiles


class LocalizationDeDuplicator:
    """Find duplicate string values in an i18n master file and emit a plan."""

    def __init__(self, locale_file_path: str, skip_policy: bool = False, reference_mode: bool = False):
        self.locale_file_path = Path(locale_file_path)
        self.skip_policy = skip_policy
        self.reference_mode = reference_mode
        self.localization_data: dict[str, Any] = {}
        self.key_value_map: dict[str, Any] = {}  # full path key -> value
        self.value_to_keys: dict[Any, list[str]] = defaultdict(list)  # value -> [keys]
        self.dedup_plan: list[dict[str, Any]] = []

    def load_localization_file(self):
        with open(self.locale_file_path, encoding="utf-8") as f:
            self.localization_data = json.load(f)

    def should_skip_key(self, key: str) -> bool:
        """Decide whether a key should be excluded from duplicate detection."""
        # Translator notes — never count these as duplicates of each other.
        if key.endswith(".comment"):
            return True
        # Enum-like keys whose values legitimately repeat across enums.
        if key.startswith("threatEditor.threatStatus.") or key.startswith("threatModels.status."):
            return True
        if self.skip_policy:
            top_section = key.split(".")[0]
            return top_section in ["privacy", "tos"]
        return False

    def is_key_reference(self, value: str) -> bool:
        """Return True if the value is purely a key reference like ``"{{section.keyname}}"``."""
        return bool(re.fullmatch(r"\{\{[\w.]+\}\}", value))

    def extract_key_value_pairs(self, data: dict[str, Any], prefix: str = "") -> None:
        """Recursively flatten key-value pairs while skipping references and excluded sections."""
        for key, value in data.items():
            full_key = f"{prefix}.{key}" if prefix else key
            if self.should_skip_key(full_key):
                continue
            if isinstance(value, dict):
                self.extract_key_value_pairs(value, full_key)
            elif isinstance(value, str):
                if self.is_key_reference(value):
                    continue
                self.key_value_map[full_key] = value
                self.value_to_keys[value].append(full_key)

    def score_key(self, key: str) -> tuple[int, int, int]:
        """Lower score = better keeper candidate. Tuple: (section, casing, length)."""
        parts = key.split(".")
        # Prefer keys already in the shared ``common`` section.
        section_score = 0 if parts[0] == "common" else 1

        last_part = parts[-1]
        casing_score = 0
        if last_part and last_part[0].isupper():
            casing_score = 1
        # Mixed/inconsistent casing within the tail is worse than pure lower/camel.
        if any(c.isupper() for c in last_part[1:]) and not all(c.isupper() or not c.isalpha() for c in last_part[1:]):
            casing_score += 1

        length_score = len(".".join(parts))
        return (section_score, casing_score, length_score)

    def choose_keeper(self, keys: list[str]) -> str:
        return sorted((self.score_key(k), k) for k in keys)[0][1]

    def make_target_key(self, keeper_key: str, value: str) -> str:
        """Compute the canonical key path the keeper should end up at.

        May rename the leaf to camelCase or hoist the key into ``common.*``
        when 3+ duplicates exist or duplicates cross top-level sections.
        """
        parts = keeper_key.split(".")
        last_part = parts[-1]

        if last_part and last_part[0].isupper():
            last_part = last_part[0].lower() + last_part[1:]

        if any(c.isupper() for c in last_part[1:]):
            result = []
            for i, c in enumerate(last_part):
                if i == 0:
                    result.append(c.lower())
                elif c.isupper() and i > 0 and i < len(last_part) - 1:
                    if last_part[i - 1].islower() or (i < len(last_part) - 1 and last_part[i + 1].islower()):
                        result.append(c)
                    else:
                        result.append(c.lower())
                else:
                    result.append(c)
            last_part = "".join(result)

        if parts[0] == "common":
            return ".".join([*parts[:-1], last_part])

        all_keys = self.value_to_keys[value]
        sections = {k.split(".")[0] for k in all_keys}

        if len(all_keys) >= 3 or len(sections) > 1:
            if "objectTypes" in keeper_key:
                return f"common.objectTypes.{last_part}"
            elif "validation" in keeper_key:
                return f"common.validation.{last_part}"
            elif "roles" in keeper_key:
                return f"common.roles.{last_part}"
            else:
                return f"common.{last_part}"

        return ".".join([*parts[:-1], last_part])

    def create_dedup_plan(self):
        for value, keys in self.value_to_keys.items():
            if len(keys) < 2:
                continue
            keys.sort()
            keeper = self.choose_keeper(keys)
            target_key = self.make_target_key(keeper, value)

            plan_entry: dict[str, Any] = {"value": value, "keys": []}

            if self.reference_mode:
                # Reference mode: keep keeper key path intact, rewrite others to {{keeper}}.
                for key in keys:
                    if key == keeper:
                        action, instruction = "KEEP", f"KEEP {key}"
                    else:
                        action, instruction = "REFER", f"REFER {key} TO {{{{{keeper}}}}}"
                    plan_entry["keys"].append(
                        {
                            "key": key,
                            "action": action,
                            "instruction": instruction,
                        }
                    )
            else:
                # Legacy mode: delete duplicates; rename keeper if moving to common.
                for key in keys:
                    if key == keeper:
                        if key == target_key:
                            action = "KEEP"
                            instruction = f"KEEP {key}"
                            refactor = f"REFACTOR no changes needed for {key}"
                        else:
                            action = "MOVE"
                            instruction = f"MOVE {key} TO {target_key}"
                            refactor = f"REFACTOR rename {key} to {target_key}"
                    else:
                        action = "DELETE"
                        instruction = f"DELETE {key}"
                        refactor = f"REFACTOR rename {key} to {target_key}"
                    plan_entry["keys"].append(
                        {
                            "key": key,
                            "action": action,
                            "instruction": instruction,
                            "refactor": refactor,
                        }
                    )

            self.dedup_plan.append(plan_entry)

    def render_plan(self, output_format: str) -> str:
        """The plan as text (``txt``) or YAML (``yaml``); nothing is written."""
        if output_format == "yaml":
            yaml_data = []
            for entry in self.dedup_plan:
                yaml_entry: dict[str, Any] = {"value": entry["value"], "duplicates": []}
                for key_info in entry["keys"]:
                    entry_data = {"instruction": key_info["instruction"]}
                    if "refactor" in key_info:
                        entry_data["refactor"] = key_info["refactor"]
                    yaml_entry["duplicates"].append(entry_data)
                yaml_data.append(yaml_entry)
            return yaml.dump(yaml_data, default_flow_style=False, allow_unicode=True, sort_keys=False)
        f = io.StringIO()
        mode_name = "Reference" if self.reference_mode else "Legacy"
        f.write(f"Localization De-duplication Plan ({mode_name} Mode)\n")
        f.write("=" * 70 + "\n\n")

        total_keys = len(self.key_value_map)
        duplicate_groups = len(self.dedup_plan)
        keys_to_keep = sum(1 for entry in self.dedup_plan for key_info in entry["keys"] if key_info["action"] == "KEEP")

        f.write(f"Total keys analyzed: {total_keys}\n")
        f.write(f"Duplicate groups found: {duplicate_groups}\n")

        if self.reference_mode:
            keys_to_refer = sum(
                1 for entry in self.dedup_plan for key_info in entry["keys"] if key_info["action"] == "REFER"
            )
            f.write(f"Keys to convert to references: {keys_to_refer}\n")
            f.write(f"Keys to keep: {keys_to_keep}\n")
        else:
            keys_to_delete = sum(
                1 for entry in self.dedup_plan for key_info in entry["keys"] if key_info["action"] == "DELETE"
            )
            keys_to_move = sum(
                1 for entry in self.dedup_plan for key_info in entry["keys"] if key_info["action"] == "MOVE"
            )
            f.write(f"Keys to delete: {keys_to_delete}\n")
            f.write(f"Keys to move: {keys_to_move}\n")
            f.write(f"Keys to keep: {keys_to_keep}\n")

        f.write("\n" + "=" * 70 + "\n\n")

        for entry in self.dedup_plan:
            f.write(f'Value: "{entry["value"]}"\n')
            for key_info in entry["keys"]:
                f.write(f"  {key_info['instruction']}\n")
                if "refactor" in key_info:
                    f.write(f"  {key_info['refactor']}\n")
            f.write("\n")
        return f.getvalue()

    def analyze(self) -> None:
        print("Loading localization file...")
        self.load_localization_file()
        print("Extracting key-value pairs...")
        self.extract_key_value_pairs(self.localization_data)
        print(f"Found {len(self.key_value_map)} total keys")
        duplicate_count = sum(1 for keys in self.value_to_keys.values() if len(keys) > 1)
        print(f"Found {duplicate_count} groups of duplicate values")
        print("Creating de-duplication plan...")
        self.create_dedup_plan()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find duplicate localization strings and write a de-duplication plan to a run.",
        allow_abbrev=False,
    )
    parser.add_argument("--cwd", metavar="DIR", help="the directory to work in (default: the current one)")
    parser.add_argument(
        "--file",
        help="Master locale JSON, relative to the repository top level. If omitted, derived from the config.",
    )
    parser.add_argument(
        "--run",
        help="Join this run (the id printed as 'Run: <run_id>') instead of opening one.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace the plan if this run already holds one.",
    )
    parser.add_argument(
        "--skippolicy",
        action="store_true",
        help="Skip privacy and tos sections in duplicate detection.",
    )
    parser.add_argument(
        "--reference",
        action="store_true",
        help="Use reference mode: convert duplicates to key references instead of deleting.",
    )
    parser.add_argument(
        "--format",
        "-f",
        choices=["txt", "yaml"],
        default="txt",
        help="Plan format (default: txt).",
    )
    return parser


def master_file(root: Path, file_arg: str | None) -> Path:
    if file_arg:
        return i18n_files.project_file(root, file_arg, label=f"--file {file_arg}")
    config = i18n_files.load_config(root)
    if config is None:
        raise i18n_files.I18nError(
            f"no --file argument and no {i18n_files.CONFIG_RELPATH} at {root} (the repository top level), "
            f"that is {root / i18n_files.CONFIG_RELPATH}. Create it there or pass --file."
        )
    master, _ = i18n_files.locale_files(root, config)
    print(f"Using i18n config: {root / i18n_files.CONFIG_RELPATH}")
    print(f"Master file:       {master}")
    return master


def main() -> int:
    args = build_parser().parse_args()
    try:
        i18n_files.vet_run_arg(args.run)
        runfiles.enter_project(args.cwd, __file__)
        root = i18n_files.project_root()
        locale_file = master_file(root, args.file)
        deduplicator = LocalizationDeDuplicator(
            str(locale_file),
            skip_policy=args.skippolicy,
            reference_mode=args.reference,
        )
        try:
            deduplicator.analyze()
        except (OSError, ValueError) as exc:
            print(f"Error: cannot read {locale_file}: {exc}", file=sys.stderr)
            return 1
        text = deduplicator.render_plan(args.format)
        key = "dedupe-plan.yaml" if args.format == "yaml" else "dedupe-plan.txt"
        run = i18n_files.get_run(root, args.run, skill="localization:backfill", script=__file__)
        print(f"Run: {run.run_id}")
        try:
            path = runfiles.write_text(run, key, text, force=args.force)
        except runfiles.RunFilesError as exc:
            raise i18n_files.I18nError(
                f"{exc}. Pass --force to replace the plan, or omit --run to start a new run."
            ) from exc
    except (i18n_files.I18nError, runfiles.RunFilesError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"De-duplication plan saved to: {path}")
    print("\nDone!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
