"""Orchestration helpers: pure functions the CLI/skill call to combine adapter output.

These functions spawn no subprocesses; they only merge already-gathered data
(config exclusions/holds from disk + inputs passed in) and run the categorizer.
"""

from pathlib import Path

from . import categorize, config, projects
from . import contracts as c


def _replace_target(t) -> tuple:
    """`(project dir, module)` of one `replaceTargets` entry; anything but `{project, name}` strings is rejected."""
    if not (isinstance(t, dict) and isinstance(t.get("project"), str) and isinstance(t.get("name"), str)):
        raise ValueError(f"replaceTargets entry must be {{project: str, name: str}}, got {t!r}")
    return projects.norm(t["project"]), t["name"]


def categorize_payload(payload: dict, root: Path | str = ".") -> c.Categories:
    """Categorize a gathered payload of updates + advisories.

    payload keys:
      updates:        [UpdateRecord dicts]         (required, may be empty)
      advisories:     [Advisory dicts]             (required, may be empty)
      exclude:        [glob pattern, ...]          (optional; pinned names, etc.)
      holds:          {name: reason}               (optional)
      replaceTargets: [{project, name}, ...]       (optional; Go replace targets per project dir)
      projects:       [{dir, members}, ...]        (optional; every ecosystem's detect.projects;
                                                    default: one root project)

    Disk exclusions/holds (CLAUDE.md '## Bump Exclusions' + .bump-config.json,
    via config.merged_exclusions) are merged with anything passed in.
    """
    updates = c.load_records(payload.get("updates", []))
    advisories = c.load_advisories(payload.get("advisories", []))
    disk_excl, disk_holds = config.merged_exclusions(Path(root))
    exclude = list(disk_excl) + list(payload.get("exclude", []))
    holds = {**disk_holds, **payload.get("holds", {})}
    merged = projects.merge(payload.get("projects") or projects.DEFAULT)
    replace_targets = {_replace_target(t) for t in payload.get("replaceTargets", [])}
    return categorize.categorize(updates, advisories, exclude, holds, replace_targets, merged)
