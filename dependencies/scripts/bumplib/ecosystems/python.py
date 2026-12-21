"""Python ecosystem adapter (uv / pip)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import runfiles

from .. import contracts as c
from .. import projects as proj
from ..categorize import _PEP440_PRE, _PEP440_RANK, classify_bump
from ..failures import error_tail, exit_note, mask, output_tail, warn
from ..gitfiles import changed_files

BUMP_SCRIPT = Path(__file__).resolve().parents[2] / "bump.py"

try:
    import tomllib
except ImportError:  # Python 3.10: declared() falls back to scanning the text
    tomllib = None


_RELEASE = re.compile(r"\d+(?:\.\d+)*")
_EPOCH = re.compile(r"(\d+)!")
_PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s=]+)$")


def normalize(name: str) -> str:
    """PEP 503 name: lower case, runs of `-_.` collapsed to `-`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def release_key(v: str):
    """Sortable key `(epoch, release padded to three, stage)`.

    `stage` is `(rank, number)`: dev 0, a/alpha 1, b/beta 2, c/rc/pre/preview 3, and `(4, 0)`
    for a release. The marker grammar is `categorize._PEP440_PRE`: a word merely starting
    with a marker letter (`build5`, `-abc`) is not a pre-release. Post-releases and local
    parts sort with the final release, which is the order that matters for "has the target
    been reached". None when `v` has no leading integer after an optional `N!` epoch.
    """
    text = v.strip()
    e = _EPOCH.match(text)
    epoch = int(e.group(1)) if e else 0
    text = text[e.end() :] if e else text
    m = _RELEASE.match(text)
    if not m:
        return None
    parts = [int(n) for n in m.group(0).split(".")]
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    parts += [0] * (3 - len(parts))
    pre = _PEP440_PRE.match(text[m.end() :])
    stage = (_PEP440_RANK[pre.group(1).lower()], int(pre.group(2) or 0)) if pre else (4, 0)
    return epoch, tuple(parts), stage


def _scan_lock(text: str):
    """Line-scan fallback for `[[package]]` name/version pairs (Python 3.10, no tomllib)."""
    pkgs, cur, seen = [], None, False
    for line in text.splitlines():
        t = line.strip()
        if t == "[[package]]":
            seen = True
            cur = {}
            pkgs.append(cur)
        elif t.startswith("["):
            cur = None
        elif cur is not None:
            m = re.match(r'(name|version)\s*=\s*"([^"]*)"', t)
            if m:
                cur.setdefault(m.group(1), m.group(2))
    return pkgs if seen else None


def locked_versions(lock_text: str):
    """`{normalized name: {versions}}` from every `[[package]]` of a uv.lock; None when
    the text is not a lock."""
    if tomllib is not None:
        try:
            pkgs = tomllib.loads(lock_text).get("package")
        except tomllib.TOMLDecodeError:
            return None
    else:
        pkgs = _scan_lock(lock_text)
    if not isinstance(pkgs, list):
        return None
    found = {}
    for p in pkgs:
        if isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("version"), str):
            found.setdefault(normalize(p["name"]), set()).add(p["version"])
    return found


def listed_versions(json_text: str):
    """The same shape from `pip list --format json`; None when it is not a JSON list."""
    try:
        data = json.loads(json_text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    found = {}
    for rec in data:
        if isinstance(rec, dict) and isinstance(rec.get("name"), str) and isinstance(rec.get("version"), str):
            found.setdefault(normalize(rec["name"]), set()).add(rec["version"])
    return found


def _verify(specs: list, after, before=None) -> tuple:
    """Split specs into (applied, notApplied) by the versions found after the last step.

    `after` is `{name: versions}` or None when unreadable. With `before` (uv: the lock
    read before `uv lock`) a spec whose target the lock already held is in neither list,
    so a commit message never names a bump that did not happen (#37); without it (pip)
    that spec is applied. Any locked version reaching the target counts (forked locks).
    A spec that is not `name==version`, or whose version has no release, stays applied.
    """
    applied, not_applied = [], []
    for spec in specs:
        m = _PINNED.match(spec)
        target = release_key(m.group(2)) if m else None
        if target is None:
            applied.append(spec)
            continue
        name = normalize(m.group(1))
        have = sorted((after or {}).get(name, ()))
        keys = [release_key(v) for v in have]
        if after is None:
            reason = "installed versions unreadable"
        elif not have:
            reason = "not installed"
        elif not any(k is not None and k >= target for k in keys):
            reason = "installed versions unreadable" if None in keys else "below target"
        elif before is not None and (before or {}).get(name, set()) == set(have):
            continue
        else:
            applied.append(spec)
            continue
        not_applied.append({"spec": spec, "installed": have, "reason": reason})
    return applied, not_applied


def _uv_projects(root: Path) -> list:
    """One project per tracked uv.lock, root first. Without git the root lock alone."""
    try:
        r = _run(["git", "-C", str(root), "ls-files", "--", "*uv.lock"])
        listed = r.stdout.splitlines() if r.returncode == 0 else []
    except OSError:
        listed = []
    dirs = {proj.parent_of(f) for f in listed if f.rsplit("/", 1)[-1] == "uv.lock" and (root / f).exists()}
    if (root / "uv.lock").exists() or not dirs:
        dirs.add(proj.ROOT)
    return [{"dir": d, "members": [d]} for d in sorted(dirs, key=lambda d: (d != proj.ROOT, d))]


def detect(root: Path) -> dict:
    """Detect Python package manager: uv if available and uv.lock/pyproject.toml exist, else pip."""
    root = Path(root)
    has_uv = shutil.which("uv") is not None
    if has_uv and ((root / "uv.lock").exists() or (root / "pyproject.toml").exists()):
        return {"present": True, "ecosystem": "python", "packageManager": "uv", "projects": _uv_projects(root)}
    if (root / "requirements.txt").exists() or (root / "setup.py").exists() or (root / "pyproject.toml").exists():
        return {"present": True, "ecosystem": "python", "packageManager": "pip", "projects": proj.DEFAULT}
    return {"present": False, "ecosystem": "python"}


def parse_outdated(json_text: str) -> list:
    """Parse pip list --outdated --format json output."""
    data = json.loads(json_text or "[]")
    recs = []
    for info in data:
        name = info["name"]
        cur = info.get("version", "")
        lat = info.get("latest_version", "")
        recs.append(
            c.UpdateRecord(
                name=name,
                current=cur,
                latest=lat,
                wanted=lat,
                bump=classify_bump(cur, lat),
                kind="direct",
                location="pyproject.toml",
                ecosystem="python",
            )
        )
    return recs


_TREE_LINE = re.compile(r"^((?:\u2502   |    )*)(?:\u251c\u2500\u2500 |\u2514\u2500\u2500 )(\S+) v(\S+)(.*)$")
_LATEST = re.compile(r"\(latest: v?([^)\s]+)\)")


def parse_tree_outdated(text: str, location: str = "uv.lock") -> list:
    """Parse `uv tree --outdated --frozen --all-groups` into UpdateRecords.

    Depth 1 is a direct dependency, deeper is transitive. uv prints `(latest: ...)` only
    on a package's first appearance and marks later subtrees `(*)`, so the first line seen
    need not be the shallowest: the depth is the minimum over every appearance, the
    `latest` comes from whichever appearance carries it. The project itself (depth 0) and
    the `(*)` legend are not dependencies. Packages are keyed by name and version.
    """
    depth, latest = {}, {}
    for line in text.splitlines():
        m = _TREE_LINE.match(line)
        if not m:
            continue
        name = re.sub(r"\[.*\]$", "", m.group(2))  # `httpx[socks]` -> `httpx`
        key = (name, m.group(3))
        d = len(m.group(1)) // 4 + 1
        depth[key] = min(d, depth.get(key, d))
        lm = _LATEST.search(m.group(4))
        if lm:
            latest[key] = lm.group(1)
    return [
        c.UpdateRecord(
            name=n,
            current=v,
            latest=lat,
            wanted=lat,
            bump=classify_bump(v, lat),
            kind="direct" if depth[(n, v)] == 1 else "transitive",
            location=location,
            ecosystem="python",
        )
        for (n, v), lat in latest.items()
    ]


def pick_fix(current: str, fix_versions: list) -> str:
    """The fixed version to plan for: the lowest listed fix on or above `current`.

    pip-audit lists one fix per release line (`["3.2.16", "4.0.8", "4.1.2"]`), and the
    first entry is the oldest line, below the installed version. Entries `release_key`
    cannot read are ignored; with none readable the first entry stands, and with an
    unreadable `current` the highest readable one does. When every readable fix is below
    `current` the answer is "" (the caller records why).
    """
    fix_versions = [f for f in fix_versions if isinstance(f, str)]  # anything else is unreadable
    keyed = [(release_key(f), f) for f in fix_versions]
    keyed = [(k, f) for k, f in keyed if k is not None]
    if not keyed:
        return fix_versions[0] if fix_versions else ""
    cur = release_key(current)
    if cur is None:
        return max(keyed)[1]
    reached = [(k, f) for k, f in keyed if k >= cur]
    return min(reached)[1] if reached else ""


def parse_audit(json_text: str) -> list:
    """Parse pip-audit --format json output.

    Raises ValueError unless the text is a JSON object holding a `dependencies` list:
    anything else (empty output, a banner, an error object) is not an audit result."""
    data = json.loads(json_text)
    if not isinstance(data, dict) or not isinstance(data.get("dependencies"), list):
        raise ValueError("not a pip-audit report: no `dependencies` list")
    advs, skipped = [], []
    for dep in data["dependencies"]:
        if not isinstance(dep, dict):
            raise ValueError("not a pip-audit report: a dependency entry is not an object")
        if "skip_reason" in dep:  # pip-audit could not audit this one: not clean, and not a failed run
            skipped.append((dep.get("name", "(unnamed)"), dep["skip_reason"]))
            continue
        current = dep.get("version", "")
        vulns = dep.get("vulns", [])
        if not isinstance(vulns, list) or not all(isinstance(v, dict) for v in vulns):
            raise ValueError("not a pip-audit report: `vulns` is not a list of objects")
        for v in vulns:
            fixes = v.get("fix_versions") or []
            if not isinstance(fixes, list):
                raise ValueError("not a pip-audit report: `fix_versions` is not a list")
            fixed = pick_fix(current, fixes)
            meta = {}
            readable = [f for f in fixes if isinstance(f, str) and release_key(f) is not None]
            if not fixed and readable:
                meta["fixNote"] = (
                    f"pip-audit lists no fix at or above {current}; highest listed fix {max(readable, key=release_key)}"
                )
            advs.append(
                c.Advisory(
                    package=dep.get("name", ""),
                    ecosystem="python",
                    severity="",
                    current=current,
                    fixed=fixed,
                    ids=[v.get("id", "")],
                    summary=v.get("description", ""),
                    source="pip-audit",
                    meta=meta,
                )
            )
    if len(skipped) <= 3:
        for name, reason in skipped:
            warn(mask(f"pip-audit skipped {name}: {reason}"))
    elif skipped:
        names = ", ".join(str(n) for n, _ in skipped[:3])
        warn(mask(f"pip-audit skipped {len(skipped)} dependencies (first 3: {names})"))
    return advs


def _audited(result, what: str, where: str = "") -> list:
    """Advisories from a finished pip-audit run. pip-audit exits non-zero when it finds
    something, so the exit code says nothing: the output must be a report. Anything else
    is a failed run, never a clean audit."""
    try:
        return parse_audit(result.stdout)
    except ValueError as e:
        tail = error_tail(result)
        detail = f"{e}: {tail}" if tail else str(e)
        raise RuntimeError(f"{what} failed{where} (exit {result.returncode}): {mask(detail)}") from e


class _AuditFailed(Exception):
    """One project's audit could not run; `reason` names the failing step."""

    def __init__(self, project: str, reason: str):
        super().__init__(reason)
        self.project = project
        self.reason = reason


def _audit_uv(root: Path, project: str, work: Path) -> list:
    """Audit one project's LOCKFILE rather than the installed environment.

    pip-audit's default source asks pip to enumerate installed distributions, and in a
    uv-created venv pip enumerates nothing: measured in this repo, `pip list` returned []
    where 33 dist-info directories sat on disk and importlib.metadata found all 33. Having
    scanned an empty set, pip-audit reports "No known vulnerabilities found" and exits 0 --
    a security check whose silent pass is indistinguishable from a real one.

    Exporting uv.lock to PEP 751 pylock.toml and auditing that file takes pip out of the
    path entirely; against this repo's pre-fix lock it scanned 58 packages and caught the
    nltk advisories the environment mode missed. The export goes to ``work``, a directory
    of the audit's run scratch, outside the project, and is pruned with the run. uv has no
    notion of pylock.toml as an input -- given one in place of uv.lock it silently
    re-resolves from pyproject.toml -- so a copy left in the project could be mistaken for
    a lockfile while pinning nothing.
    """
    work.mkdir(parents=True, exist_ok=True)
    pylock = work / "pylock.toml"
    # Every extra and group: a package reached only through an optional extra is
    # still pinned in uv.lock and still ships to whoever installs that extra.
    exported = _run(
        [
            "uv",
            "export",
            "--frozen",
            "--project",
            str(root / project),
            "--all-extras",
            "--all-groups",
            "--format",
            "pylock.toml",
            "-o",
            str(pylock),
        ]
    )
    if exported.returncode != 0:
        raise _AuditFailed(project, f"uv export failed in {project} {exit_note(exported)}")
    out = _run(
        [
            "uv",
            "tool",
            "run",
            "pip-audit",
            "--locked",
            str(pylock.parent),
            "--format",
            "json",
            "--progress-spinner",
            "off",
        ]
    )
    try:
        advs = _audited(out, "pip-audit", f" in {project}")
    except RuntimeError as e:
        raise _AuditFailed(project, str(e)) from e
    for a in advs:
        a.location = proj.join(project, "uv.lock")
    return advs


def _outdated_uv(root: Path, project: str) -> list:
    """Outdated packages of one project, read from its lockfile, not any environment.

    `uv tree --outdated --frozen` answers from uv.lock plus the index, so it needs no venv
    for the project, cannot be fooled by the PEP 723 ephemeral environment `uv run bump.py`
    runs in (#28) or by a venv that drifted from the lock (#37), and shows how deep each
    package sits (#57). The text format is parsed because `--format json` is still marked
    experimental by uv 0.13. A failure warns and yields nothing for this project only.
    """
    r = _run(["uv", "tree", "--outdated", "--frozen", "--all-groups", "--project", str(root / project)])
    if r.returncode != 0:
        warn(f"`uv tree --outdated` failed in {project}; no records for it {exit_note(r)}")
        return []
    return parse_tree_outdated(r.stdout, proj.join(project, "uv.lock"))


def _run(args, env=None, cwd=None):
    """Safe: list form, no shell."""
    return subprocess.run(args, capture_output=True, text=True, env=env, cwd=cwd)


def _run_shell(cmd, cwd=None):
    """ONLY for trusted config/default strings (no per-run data interpolated)."""
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)


def _requirement_names(data: dict):
    """Normalized package name of every requirement a pyproject declares: dependencies,
    extras, dependency groups and the legacy uv dev-dependencies."""
    reqs = list(data.get("project", {}).get("dependencies", []))
    for extra in data.get("project", {}).get("optional-dependencies", {}).values():
        reqs += extra
    for group in data.get("dependency-groups", {}).values():
        reqs += [r for r in group if isinstance(r, str)]  # skip {include-group = ...}
    reqs += data.get("tool", {}).get("uv", {}).get("dev-dependencies", [])
    for r in reqs:
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", r)
        if m:
            yield normalize(m.group(1))


def declared(pyproject: Path, tool: str) -> bool:
    """Does this pyproject name `tool`: as a requirement anywhere, or a [tool.<tool>] table?"""
    try:
        text = pyproject.read_text()
    except OSError:
        return False
    if tomllib is not None:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return False
        return tool in data.get("tool", {}) or tool in set(_requirement_names(data))
    return bool(
        re.search(rf"(?m)^\s*\[tool\.{tool}[.\]]", text)
        or re.search(rf"(?m)^[^#\n]*[\"']{tool}\s*[\[<>=!~;@\"' ]", text)
    )


def _known_project(root: Path, project: str, mgr: str) -> None:
    """Reject a --project that is not one this adapter reports from `detect`."""
    known = [p["dir"] for p in (detect(root).get("projects") or proj.DEFAULT)]
    if mgr != "uv":
        known = [proj.ROOT]
    if project not in known:
        raise ValueError(f"python: unknown project {project!r}; known: {', '.join(known)}")


def _read(path: Path) -> str:
    """The file's text; a missing or unreadable file reads as empty."""
    try:
        return path.read_text()
    except OSError:
        return ""


def handle(verb, argv):
    """Handle bump operations for Python ecosystem."""
    root = proj.enter_root()
    det = detect(root)
    mgr = det.get("packageManager", "pip")
    if verb == "detect":
        return det
    if verb == "cache-clear":
        _run(["uv", "cache", "clean"] if mgr == "uv" else ["pip", "cache", "purge"])
        return {"warnings": []}
    if verb == "outdated":
        if mgr == "uv":
            return [r for p in det["projects"] for r in _outdated_uv(root, p["dir"])]
        out = _run(["pip", "list", "--outdated", "--format", "json"])
        if out.returncode != 0 and not out.stdout.strip():
            warn(f"`pip list --outdated` failed; no records {exit_note(out)}")
            return []
        return parse_outdated(out.stdout)
    if verb == "audit":
        # detect() picks uv only when uv is on the path, so only pip-audit can be missing here
        if mgr != "uv" and shutil.which("pip-audit") is None:
            warn("pip-audit not found; python audit skipped")
            return []
        if mgr == "uv":
            if not det["projects"]:
                return []
            run = runfiles.open_run(root, skill="dependencies:bump", script=BUMP_SCRIPT)
            scratch = runfiles.scratch(run, "bump")
            found, failed = [], []
            for n, p in enumerate(det["projects"]):  # every project is tried before any failure is raised
                try:
                    found += _audit_uv(root, p["dir"], scratch / str(n))
                except _AuditFailed as e:
                    failed.append(e.reason)
            if failed:
                raise RuntimeError("; ".join(failed))
            return found
        return _audited(_run(["pip-audit", "--format", "json"]), "pip-audit")
    if verb in ("apply", "validate"):
        project, argv = proj.split_project(argv)
        _known_project(root, project, mgr)
    if verb == "apply":
        where = str(root / project)
        if mgr == "uv":
            flags = []
            for a in argv:  # a e.g. "requests==2.31.0"
                # Name only: an exact pin makes uv fail the whole batch when one target is
                # capped by a constraint, while the name moves it as far as the cap allows
                # and `_verify` reports the shortfall as `below target` (#162).
                flags += ["--upgrade-package", a.split("==")[0]]
            steps = [["uv", "lock", "--project", where, *flags], ["uv", "sync", "--project", where]]
            candidates = [proj.join(project, "pyproject.toml"), proj.join(project, "uv.lock")]
        else:
            steps = [["pip", "install", *argv]]
            candidates = ["requirements.txt"]
        lock = root / project / "uv.lock"
        before = (locked_versions(_read(lock)) or {}) if mgr == "uv" else None
        for cmd in steps:
            r = _run(cmd)
            if r.returncode != 0:
                return {
                    "applied": [],
                    "filesModified": changed_files(candidates, cwd=root),  # what the failed step left (#165)
                    "error": f"{' '.join(cmd)}: " + output_tail(r),
                }
        modified = changed_files(candidates, cwd=root)
        if mgr == "uv":
            after = locked_versions(_read(lock))
        else:
            after = listed_versions(_run(["pip", "list", "--format", "json"]).stdout)
        applied, not_applied = _verify(argv, after, before)
        # For uv the lockfile is the evidence: `uv lock --upgrade-package X` is a no-op
        # when uv.lock already holds the target, and echoing the spec back as applied
        # would let a commit message claim a bump that never happened (#37). pip never
        # edits requirements.txt, so an empty diff carries no signal there.
        if mgr == "uv" and not modified:
            applied = []
        return {"applied": applied, "notApplied": not_applied, "filesModified": modified}
    if verb == "validate":
        results = {}
        cwd = root / project
        for step, tool, cmd in (
            ("test", "pytest", "uv run pytest" if mgr == "uv" else "pytest"),
            ("lint", "ruff", "uv run ruff check ." if mgr == "uv" else "ruff check ."),
        ):
            if mgr == "uv" and not declared(cwd / "pyproject.toml", tool):
                results[step] = "skipped"
                results[step + "_output"] = f"no {tool} declared in {proj.join(project, 'pyproject.toml')}"
                continue
            r = _run_shell(cmd, cwd=cwd)  # trusted default/config strings
            results[step] = "pass" if r.returncode == 0 else "fail"
            results[step + "_output"] = output_tail(r)
        return results
    raise ValueError(f"python: unknown verb {verb}")
