#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///

"""Sort i18n JSON files and report key/value drift against a master locale.

What it does
------------
For a master locale JSON file and a set of target locale files, this script:
  1. Copies each file's original bytes into the run's scratch directory
     (``work/analyze/<path under the project root>``; the first copy made in a run
     is kept), then recursively sorts the file's keys and rewrites it in place.
  2. Reports keys present in the master but missing in each target.
  3. Reports keys present in a target but missing in the master.
  4. Reports keys whose values are identical to the master's value
     ("potentially untranslated"), excluding template references, URLs,
     and email addresses, and respecting per-locale allow-lists and
     in-file ``.comment`` annotations of the form
     ``"... should not be translated."``.

Runs
----
Unless ``--dry-run`` is given the script opens a run for the project and prints
``Run: <run_id>``; ``--run <run_id>`` joins an existing run of the same project
instead. A dry run opens nothing and writes nothing.

Configuration discovery
-----------------------
The project root is the git top level of the working directory (the working
directory itself outside a repository), so the script may be run from any
directory of the project. When invoked without a positional argument the script
reads ``<root>/.claude/i18n.config.json`` and nowhere else (no walk-up):

  - ``locales_dir`` (required, relative to the root, inside the repository)
  - ``master_locale`` (required, basename without extension)
  - ``file_extension`` (default ``"json"``)

Explicit file arguments (the master, and ``--diff`` files or glob patterns) are
relative to the root too, and must stay inside the repository.

Dependencies
------------
Standard library only (no third-party packages). PEP 723 inline metadata
declares ``dependencies = []`` so ``uv run`` reuses the system Python.

Usage examples
--------------
  # Explicit invocation:
  uv run check-i18n.py src/assets/i18n/en-US.json --diff src/assets/i18n/* -y

  # Config-driven invocation (reads <root>/.claude/i18n.config.json):
  uv run check-i18n.py -y

  # Another pass inside the same run (keeps the first originals):
  uv run check-i18n.py -y --run <run_id>
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import OrderedDict
from pathlib import Path

import i18n_files

import runfiles


def sort_json(obj):
    """Recursively sort a JSON object by keys."""
    if isinstance(obj, dict):
        return OrderedDict(sorted((k, sort_json(v)) for k, v in obj.items()))
    if isinstance(obj, list):
        return [sort_json(item) for item in obj]
    return obj


def load_and_sort_json(file_path, root=None):
    """Load a JSON file and sort its keys."""
    try:
        with open(file_path, encoding="utf-8") as f:
            data = json.load(f)
        return sort_json(data)
    except FileNotFoundError:
        note = f" (paths are relative to {root})" if root is not None else ""
        print(f"Error: File {file_path} not found{note}.")
        return None
    except json.JSONDecodeError:
        print(f"Error: File {file_path} is not valid JSON.")
        return None


def get_all_keys(obj, prefix="", skip_comments=True):
    """Recursively collect all keys with their full dot-path.

    Args:
        obj: The JSON object to traverse.
        prefix: Current key path prefix.
        skip_comments: If True, skip keys ending in ``.comment``.
    """
    keys = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            full_key = f"{prefix}.{key}" if prefix else key
            # Skip .comment keys - these are translator notes, not translatable content
            if skip_comments and full_key.endswith(".comment"):
                continue
            keys.add(full_key)
            keys.update(get_all_keys(value, full_key, skip_comments))
    return keys


def get_leaf_values(obj, prefix="", skip_comments=True):
    """Recursively collect leaf key-value pairs with their full dot-path."""
    values = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            full_key = f"{prefix}.{key}" if prefix else key
            if skip_comments and full_key.endswith(".comment"):
                continue
            if isinstance(value, dict):
                values.update(get_leaf_values(value, full_key, skip_comments))
            else:
                values[full_key] = value
    return values


def get_non_translatable_keys(obj, prefix=""):
    """Find keys whose ``.comment`` value contains "should not be translated."."""
    non_translatable = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            full_key = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                non_translatable.update(get_non_translatable_keys(value, full_key))
            elif full_key.endswith(".comment") and isinstance(value, str) and "should not be translated." in value:
                associated_key = full_key[: -len(".comment")]
                non_translatable.add(associated_key)
    return non_translatable


def load_allowlist(main_file_path):
    """Load ``i18n-allowlist.json`` co-located with the master file, if any.

    Schema: ``{"<lang>": ["key.path", ...], "*": [...]}``. The ``*`` key
    lists allow-listed keys that apply to every locale.
    """
    allowlist_path = os.path.join(os.path.dirname(main_file_path), "i18n-allowlist.json")
    if os.path.exists(allowlist_path):
        try:
            with open(allowlist_path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"Warning: Failed to load allowlist from {allowlist_path}: {e}")
    return {}


def get_allowed_keys(allowlist, lang_code):
    """Get the set of allow-listed keys for a specific language."""
    allowed = set()
    if "*" in allowlist:
        allowed.update(allowlist["*"])
    if lang_code in allowlist:
        allowed.update(allowlist[lang_code])
    return allowed


def compare_keys(data1, data2, file1_name, file2_name, allowlist=None):
    """Compare keys between two locale objects and report differences."""
    keys1 = get_all_keys(data1)
    keys2 = get_all_keys(data2)

    non_translatable = get_non_translatable_keys(data1)

    missing_in_file2 = keys1 - keys2 - non_translatable
    missing_in_file1 = keys2 - keys1

    if missing_in_file2:
        print(f"\nKeys present in {file1_name} but missing in {file2_name}:")
        for key in sorted(missing_in_file2):
            print(f"  {key}")
    else:
        print(f"\nNo keys missing in {file2_name}.")

    if missing_in_file1:
        print(f"\nKeys present in {file2_name} but missing in {file1_name}:")
        for key in sorted(missing_in_file1):
            print(f"  {key}")
    else:
        print(f"\nNo keys missing in {file1_name}.")

    values1 = get_leaf_values(data1)
    values2 = get_leaf_values(data2)

    allowed_keys = set()
    if allowlist:
        lang_code = os.path.basename(file2_name).replace(".json", "")
        allowed_keys = get_allowed_keys(allowlist, lang_code)

    untranslated = []
    common_keys = set(values1.keys()) & set(values2.keys())
    for key in common_keys:
        if key in non_translatable:
            continue
        if key in allowed_keys:
            continue
        val1 = values1[key]
        val2 = values2[key]
        if (
            isinstance(val1, str)
            and isinstance(val2, str)
            and val1 == val2
            and not val1.startswith("{{")  # not a template reference
            and not val1.startswith("http")  # not a URL
            and "@" not in val1  # not an email address
        ):
            untranslated.append(key)

    if untranslated:
        print(f"\nPotentially untranslated (same value as {file1_name}):")
        for key in sorted(untranslated):
            print(f"  {key}")
    else:
        print("\nNo untranslated placeholders detected.")


def confirm_overwrite(file_path, auto_yes):
    """Check if file exists and prompt for overwrite unless auto_yes is True."""
    if os.path.exists(file_path):
        if auto_yes:
            return True
        try:
            response = input(f"File {file_path} already exists. Overwrite? (y/n): ").strip().lower()
        except EOFError:  # no answer is not a yes
            return False
        return response == "y"
    return True


def rename_and_save_json(data, original_path, auto_yes, run, root, dry_run=False):
    """Copy the original into the run's scratch, then save the sorted JSON in place (the caller has asked the user)."""
    path = Path(original_path)
    if dry_run:
        print(f"[DRY RUN] Would copy {path} into the run's scratch for 'analyze'")
        print(f"[DRY RUN] Would save sorted JSON to {path}")
        return True

    try:
        copy = i18n_files.back_up(run, "analyze", root, path)
        print(f"Copied the original of {path} to {copy}")
        i18n_files.replace_file(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        print(f"Saved sorted JSON to {path}")
        return True
    except (OSError, i18n_files.I18nError) as e:
        print(f"Error: Failed to save sorted JSON to {path}: {e}")
        return False


def main(root, main_file_path, diff_files=None, auto_yes=False, dry_run=False, run_id=None):
    main_data = load_and_sort_json(main_file_path, root)
    if main_data is None:
        return False

    run = None
    if not dry_run:
        if not confirm_overwrite(Path(main_file_path), auto_yes):  # before the run exists: a refusal leaves none
            print(f"Error: Cannot overwrite {main_file_path}. Operation aborted.")
            return False
        run = i18n_files.get_run(root, run_id, skill="localization:analyze", script=__file__)
        print(f"Run: {run.run_id}")

    success = rename_and_save_json(main_data, main_file_path, auto_yes, run, root, dry_run)
    if not success:
        return False

    allowlist = load_allowlist(main_file_path)

    if diff_files:
        for diff_file in diff_files:
            if os.path.abspath(diff_file) == os.path.abspath(main_file_path):
                continue
            if os.path.basename(diff_file) == "i18n-allowlist.json":
                continue
            if not os.path.exists(diff_file):
                print(f"Warning: Diff file {diff_file} not found (paths are relative to {root}), skipping.")
                continue

            diff_data = load_and_sort_json(diff_file, root)
            if diff_data is None:
                print(f"Warning: Failed to load {diff_file}, skipping comparison.")
                continue

            print(f"\n=== Comparing {main_file_path} with {diff_file} ===")
            compare_keys(main_data, diff_data, main_file_path, diff_file, allowlist)

            if not dry_run and not confirm_overwrite(Path(diff_file), auto_yes):
                print(f"Error: Cannot overwrite {diff_file}. Operation aborted.")
                success = False
                continue
            diff_success = rename_and_save_json(diff_data, diff_file, auto_yes, run, root, dry_run)
            if not diff_success:
                success = False

    return success


def expand_diff(root, pattern):
    """The files a ``--diff`` value names under ``root`` (a glob expands there), each inside the repository."""
    joined = i18n_files.project_file(root, pattern, label=f"--diff {pattern}")
    found = sorted(glob.glob(os.path.join(glob.escape(str(root)), os.path.relpath(joined, root))))
    if not found:
        return [str(joined)]
    for match in found:
        i18n_files.project_file(root, os.path.relpath(match, root), label=f"--diff {pattern} (matches {match})")
    return found


def build_parser():
    parser = argparse.ArgumentParser(
        description="Sort JSON file(s) and compare key/value coverage against a master locale.",
        epilog="""
Examples:
  %(prog)s config.json                          # Sort config.json
  %(prog)s config.json --diff other.json        # Sort both and compare other.json with config.json
  %(prog)s config.json --diff *.json            # Compare every match against config.json
  %(prog)s config.json --dry-run                # Show what would happen
  %(prog)s -y                                    # Read <top level>/.claude/i18n.config.json
  %(prog)s -y --run <run_id>                     # Another pass in an existing run
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Path to master JSON file, relative to the repository top level. If omitted, derived from the config.",
    )
    parser.add_argument(
        "--diff",
        nargs="+",
        help="Files or glob patterns (relative to the repository top level) to compare against the master file.",
    )
    parser.add_argument(
        "--run",
        help="Join this run (the id printed as 'Run: <run_id>') instead of opening one.",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Automatically overwrite files without prompting.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without opening a run or writing files.",
    )
    return parser


def resolve_inputs(args, root):
    """The master file and the expanded diff files, every one vetted to be inside the repository."""
    diff_inputs = args.diff or []
    if args.file:
        main_file = i18n_files.project_file(root, args.file, label=f"master file argument {args.file}")
        diff_files = []
        for pattern in diff_inputs:
            diff_files.extend(expand_diff(root, pattern))
        return str(main_file), diff_files
    config = i18n_files.load_config(root)
    if config is None:
        raise i18n_files.I18nError(
            f"no master file argument and no {i18n_files.CONFIG_RELPATH} at {root} (the repository top level), "
            f"that is {root / i18n_files.CONFIG_RELPATH}. Create it there or pass the master file."
        )
    master, derived = i18n_files.locale_files(root, config)
    diff_files = []
    for pattern in diff_inputs:
        diff_files.extend(expand_diff(root, pattern))
    if not diff_inputs:
        diff_files = [str(p) for p in derived]
    print(f"Using i18n config: {root / i18n_files.CONFIG_RELPATH}")
    print(f"Master file:       {master}")
    print(f"Diff files:        {len(diff_files)} locale file(s)")
    return str(master), diff_files


if __name__ == "__main__":
    args = build_parser().parse_args()
    try:
        i18n_files.vet_run_arg(args.run)
        root = i18n_files.project_root()
        main_file, diff_files = resolve_inputs(args, root)
        ok = main(root, main_file, diff_files, args.yes, args.dry_run, args.run)
    except (i18n_files.I18nError, runfiles.RunFilesError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)
    if not ok:
        sys.exit(1)
