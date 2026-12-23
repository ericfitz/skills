"""Node ecosystem adapter (pnpm / npm)."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .. import contracts as c
from .. import projects as proj
from ..categorize import classify_bump
from ..failures import exit_note, mask, output_tail, warn
from ..gitfiles import changed_files

# Directories that never hold a workspace manifest. node_modules is the one that
# matters -- without it the manifest walk would read every vendored package.json.
_SKIP_DIRS = {"node_modules", "dist", "build", "out", "coverage", "venv", "__pycache__", "vendor", "tmp"}

_DEP_FIELDS = (
    ("dependencies", "prod"),
    ("devDependencies", "dev"),
    ("optionalDependencies", "optional"),
    ("peerDependencies", "peer"),
)


def detect(root: Path) -> dict:
    root = Path(root)
    if not (root / "package.json").exists():
        return {"present": False, "ecosystem": "node"}
    mgr = "pnpm" if (root / "pnpm-lock.yaml").exists() else "npm"
    members = [os.path.relpath(m.parent, root).replace(os.sep, "/") for m in _manifests(root)]
    return {
        "present": True,
        "ecosystem": "node",
        "packageManager": mgr,
        "projects": proj.merge([{"dir": proj.ROOT, "members": members}]),
    }


def _manifests(root: Path, max_depth: int = 4):
    """Yield each non-vendored package.json under root, root's own first.

    A bounded walk rather than expanding the `workspaces` globs or pnpm-workspace.yaml:
    one code path serves both managers, it needs no YAML parser (bumplib is stdlib-only),
    and it copes with layouts those manifests do not describe.
    """
    root = Path(root)
    if (root / "package.json").exists():
        yield root / "package.json"
    stack = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        if depth >= max_depth:
            continue
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.name in _SKIP_DIRS or e.name.startswith("."):
                continue
            if not e.is_dir() or e.is_symlink():
                continue
            if (e / "package.json").exists():
                yield e / "package.json"
            stack.append((e, depth + 1))


def dep_index(root: Path) -> dict:
    """Map every DECLARED dependency name to where and how it is declared.

    Values carry `location` (manifest path relative to root), `type` (prod/dev/optional/
    peer), `range` (the declared specifier), and the workspace's directory and package
    name. A name absent from this map is transitive. First declaration wins, and the root
    manifest is visited first, so a root-level pin outranks a workspace one.
    """
    root = Path(root)
    index = {}
    for man in _manifests(root):
        try:
            pj = json.loads(man.read_text())
        except (OSError, ValueError):
            continue  # an unreadable manifest must not sink the whole run
        if not isinstance(pj, dict):
            continue
        rel_dir = man.parent.relative_to(root).as_posix()
        is_root = rel_dir == "."
        for field, dtype in _DEP_FIELDS:
            for name, rng in (pj.get(field) or {}).items():
                if name in index:
                    continue
                index[name] = {
                    "location": man.relative_to(root).as_posix(),
                    "type": dtype,
                    "range": rng if isinstance(rng, str) else "",
                    "workspaceDir": "" if is_root else rel_dir,
                    "workspaceName": "" if is_root else str(pj.get("name") or ""),
                }
    return index


class OutdatedFailed(ValueError):
    """`outdated` printed an error object instead of packages; the message is masked."""


def parse_outdated(json_text: str, manager: str, declared: dict | None = None) -> list:
    """Build UpdateRecords from `npm outdated --json` / `pnpm outdated --format json`.

    npm maps a name to EITHER a single entry OR a LIST of entries -- one per dependent,
    which is routine in a workspaces monorepo. Both shapes are normalized here; assuming
    the dict shape is what used to raise AttributeError.

    `declared` is a dep_index() map. With it, a package missing from the index is reported
    as transitive and a declared one gets its real manifest path. Without it every record
    keeps the old direct/package.json assumption, so pure parse tests stay meaningful.

    Raises OutdatedFailed when the document is the manager's error report.
    """
    data = json.loads(json_text or "{}")
    err = data.get("error")
    if isinstance(err, dict) and "latest" not in err:  # a package named `error` has versions
        raise OutdatedFailed(_failure_detail(data) or "output has an error object")
    recs, seen = [], set()
    for name, info in data.items():
        for entry in info if isinstance(info, list) else [info]:
            if not isinstance(entry, dict):
                continue
            cur = entry.get("current", "") or ""
            lat = entry.get("latest", "") or ""
            wanted = entry.get("wanted", lat) or lat
            key = (name, cur, lat)
            if key in seen:
                continue  # several dependents agreeing is still one update
            seen.add(key)
            decl = (declared or {}).get(name)
            recs.append(
                c.UpdateRecord(
                    name=name,
                    current=cur,
                    latest=lat,
                    wanted=wanted,
                    bump=classify_bump(cur, lat),
                    kind="direct" if (decl or declared is None) else "transitive",
                    location=(decl or {}).get("location") or "package.json",
                    ecosystem="node",
                    meta={
                        "dependencyType": entry.get("dependencyType", "") or (decl or {}).get("type", ""),
                        "declaredRange": (decl or {}).get("range", ""),
                        "dependent": entry.get("dependent", ""),
                    },
                )
            )
    return recs


def _failure_detail(data: dict) -> str:
    """npm's two failure shapes: `error` {code, summary} and a top-level `message`; pnpm's
    `error` {code, message}."""
    err = data.get("error")
    parts = [err.get("code"), err.get("summary"), err.get("message")] if isinstance(err, dict) else []
    parts.append(data.get("message"))
    return mask("; ".join(p for p in parts if isinstance(p, str) and p))


def parse_audit(json_text: str, manager: str, installed: dict | None = None) -> list:
    """Raises ValueError when the text is not an audit document: a failed audit must not read as clean."""
    if not json_text.strip():
        raise ValueError("no output")
    data = json.loads(json_text)
    if not isinstance(data, dict):
        raise ValueError("output is not a JSON object")
    if not isinstance(data.get("advisories"), dict) and not isinstance(data.get("vulnerabilities"), dict):
        detail = _failure_detail(data)
        raise ValueError(detail or "output has neither advisories nor vulnerabilities")
    advs = _parse_advisories(data, manager, installed)
    if not advs and isinstance(data.get("error"), dict):  # an error beside no findings is not a clean audit
        raise ValueError(_failure_detail(data) or "output has an error object")
    return advs


def _parse_advisories(data: dict, manager: str, installed: dict | None) -> list:
    advs = []
    if isinstance(data.get("advisories"), dict):  # pnpm / npm-v6 bulk shape
        for adv in data["advisories"].values():
            if not isinstance(adv, dict) or "severity" not in adv:
                continue
            patched = adv.get("patched_versions", "") or ""
            fixed = patched.lstrip("><= ").strip() if patched and patched != "<0.0.0" else ""
            findings = adv.get("findings") or []
            current = findings[0].get("version", "") if findings and isinstance(findings[0], dict) else ""
            advs.append(
                c.Advisory(
                    package=adv.get("module_name", ""),
                    ecosystem="node",
                    severity=str(adv.get("severity", "")).upper(),
                    current=current,
                    fixed=fixed,
                    ids=list(adv.get("cves") or []),
                    summary=adv.get("vulnerable_versions", ""),
                    source="audit",
                )
            )
        return advs
    # npm v7+ shape
    installed = installed or {}
    for name, v in data.get("vulnerabilities", {}).items():
        if not isinstance(v, dict) or "severity" not in v:
            continue
        vias = v.get("via") if isinstance(v.get("via"), list) else []
        own = [x for x in vias if isinstance(x, dict) and x.get("name") == name]
        fix = v.get("fixAvailable")
        if fix is not True and not isinstance(fix, dict):
            fix = None  # false, absent or any other value: no fix is on offer
        fix_name = fix.get("name") if isinstance(fix, dict) else None
        fix_version = fix.get("version") if isinstance(fix, dict) else None
        named = isinstance(fix_name, str) and fix_name and isinstance(fix_version, str) and fix_version
        fix_own = fix_version if named and fix_name == name else ""
        meta = {}
        if named and fix_name != name:
            meta["fixVia"] = f"{fix_name}@{fix_version}"
        current = _lowest(installed.get(n, "") for n in v.get("nodes") or [])
        downgrade_note = ""
        cur_v, own_v = _version(current), _version(fix_own)
        if fix_own and cur_v and own_v and own_v <= cur_v:
            # npm's own-package remedy is not above what is installed: not a fix.
            downgrade_note = f"npm audit offers {name}@{fix_own}, not above the installed {current}"
            fix_own = ""
        if not own:
            # Vulnerable only through a dependency, which has its own entry: report this
            # package only when upgrading it is npm's remedy.
            if not fix_own and not downgrade_note:
                continue
            fixed = fix_own
            if downgrade_note:
                meta["fixNote"] = downgrade_note
        else:
            pairs = [range_fix(x.get("range", ""), current) for x in own]
            exact = _highest(f for f, _ in pairs)
            above = _highest(a for _, a in pairs)
            if exact and (not above or _version(above) < _version(exact)):
                fixed = exact
            elif fix_own:
                fixed = fix_own
            else:
                fixed = ""
                if downgrade_note:
                    meta["fixNote"] = downgrade_note
                elif above and fix:
                    meta["fixNote"] = f"fix exists above {above}; npm audit does not name the version"
                elif fix:
                    meta["fixNote"] = "fix available; npm audit does not name the version"
        advs.append(
            c.Advisory(
                package=name,
                ecosystem="node",
                severity=v.get("severity", "").upper(),
                current=current,
                fixed=fixed,
                ids=[x["url"] for x in own if x.get("url")],
                summary=v.get("range", ""),
                source="audit",
                meta=meta,
            )
        )
    return advs


def _lowest(versions) -> str:
    known = [x for x in versions if isinstance(x, str) and _version(x)]
    return min(known, key=_version, default="")


def _highest(versions) -> str:
    known = [x for x in versions if x and _version(x)]
    return max(known, key=_version, default="")


_COMPARATOR = re.compile(r"^(<=|>=|<|>|=)?(v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$")


def _holds(current: tuple, op: str, bound: tuple) -> bool:
    return {"<": current < bound, "<=": current <= bound, ">": current > bound, ">=": current >= bound}.get(
        op, current == bound
    )


def _comparators(alternative: str):
    """[(op, version)] for one `||` alternative, or None if any token is unrecognized."""
    out = []
    for tok in alternative.split():
        m = _COMPARATOR.match(tok)
        if not m:
            return None
        out.append((m[1] or "=", m[2].removeprefix("v")))
    return out or None


def range_fix(rng: str, current: str) -> tuple:
    """(fixed, above) for one npm vulnerable range: `<X` gives (X, ""), `<=X` gives
    ("", X), anything else ("", ""). The alternative is the one holding `current`, or the
    only one when `current` is unknown."""
    if not isinstance(rng, str):
        return "", ""
    alts = [_comparators(a) for a in rng.split("||")]
    cur = _version(current)
    if cur is None:
        picked = alts if len(alts) == 1 else []
    else:
        picked = [a for a in alts if a and all(_holds(cur, op, _version(v)) for op, v in a)]
    if len(picked) != 1 or picked[0] is None:
        return "", ""
    for op, v in picked[0]:
        if op == "<":
            return v, ""
        if op == "<=":
            return "", v
    return "", ""


def lock_versions(lock_text: str) -> dict:
    """{package path: version} from a package-lock.json `packages` map, without the root
    entry; {} when the text is unreadable or has no `packages` object."""
    try:
        packages = json.loads(lock_text).get("packages")
    except (ValueError, AttributeError):
        return {}
    if not isinstance(packages, dict):
        return {}
    return {
        k: e["version"] for k, e in packages.items() if k and isinstance(e, dict) and isinstance(e.get("version"), str)
    }


def split_spec(spec: str) -> tuple:
    """'eslint@9.1.0' -> ('eslint', '9.1.0'); '@angular/core@20.0.0' -> ('@angular/core',
    '20.0.0'). A bare name yields an empty version."""
    scoped = spec.startswith("@")
    name, sep, version = (spec[1:] if scoped else spec).partition("@")
    return ("@" if scoped else "") + name, version if sep else ""


def _pkg_name(spec: str) -> str:
    """Strip the version from a spec, preserving a leading scope '@'."""
    return split_spec(spec)[0]


_VER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)")


def _version(v: str):
    m = _VER_RE.match(v or "")
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def _bounds(rng: str):
    """[lower, upper) for the caret/tilde/exact forms manifests overwhelmingly use.

    None for anything else -- unions, comparator sets, wildcards, dist-tags, urls, and the
    workspace:/file:/npm: protocols. Callers treat None as 'cannot prove', which keeps an
    unrecognized range on the conservative path instead of guessing at its meaning.
    """
    r = (rng or "").strip()
    if not r or r[0] in "^~":
        op, r = (r[:1], r[1:].strip()) if r else ("", "")
    else:
        op = ""
    if not r or any(ch in r for ch in " |<>=,-+"):
        return None
    lo = _version(r)
    if lo is None or _VER_RE.match(r).end() != len(r):  # 1.x, 1.2.3-beta.1, ...
        return None
    major, minor, patch = lo
    if op == "^":
        # ^0.x and ^0.0.x only widen within the leading non-zero, per npm's caret rules.
        hi = (major + 1, 0, 0) if major else (0, minor + 1, 0) if minor else (0, 0, patch + 1)
    elif op == "~":
        hi = (major, minor + 1, 0)
    else:
        hi = (major, minor, patch + 1)  # exact pin
    return lo, hi


def satisfies(version: str, rng: str):
    """True/False when the range form is understood, None when it is not."""
    bounds, ver = _bounds(rng), _version(version)
    if bounds is None or ver is None:
        return None
    return bounds[0] <= ver < bounds[1]


_DEP_KEYS = ("dependencies", "devDependencies", "optionalDependencies")


_RESOLVED_NAME = re.compile(r"^https?://[^/]+/(?:.*?/)??((?:@[^/]+/)?[^/@]+)/-/")


def _real_name(key: str, child: dict, mgr: str) -> str:
    """The package an entry really is: an alias key (`sem-old`) names a copy of another package.

    pnpm records the real name in `from` (npm never emits it, so it is not trusted there); npm
    only in the registry tarball URL in `resolved`. Anything else (file:, git) falls back to the map key.
    """
    origin = child.get("from")
    if mgr == "pnpm" and isinstance(origin, str) and origin:
        return origin
    resolved = child.get("resolved")
    match = _RESOLVED_NAME.match(resolved) if isinstance(resolved, str) else None
    return match.group(1) if match else key


def installed_versions(json_text: str, mgr: str):
    """name -> every version found in `pnpm ls -r --json` / `npm ls --all --json` output.

    Both shapes nest packages under dependency maps keyed by name, each entry carrying its
    `version`; pnpm wraps one such tree per importer in a list. None when the output is not
    a JSON tree at all, which callers treat as 'cannot verify'. `mgr` is `pnpm` or `npm`
    (it decides whether `from` names the real package); any other value raises ValueError.
    """
    if mgr not in ("pnpm", "npm"):
        raise ValueError(f"unknown package manager {mgr!r}: expected pnpm or npm")
    try:
        data = json.loads(json_text or "")
    except ValueError:
        return None
    if not isinstance(data, (list, dict)):
        return None
    found = {}
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, list):
            stack.extend(cur)
            continue
        if not isinstance(cur, dict):
            continue
        for key in _DEP_KEYS:
            deps = cur.get(key)
            if not isinstance(deps, dict):
                continue
            for name, child in deps.items():
                if isinstance(child, dict):
                    if isinstance(child.get("version"), str):
                        found.setdefault(_real_name(name, child, mgr), set()).add(child["version"])
                    stack.append(child)
    return found


def _line(v: tuple) -> tuple:
    """The caret-compatible release line a version belongs to: 7.x.x, 0.185.x or 0.0.3."""
    major, minor, patch = v
    return (major,) if major else (0, minor) if minor else (0, 0, patch)


def reached(target: str, versions) -> bool:
    """True when the target's release line is installed and no copy on it is below target.

    Copies on other lines (cross-spawn 6.x beside 7.x) belong to other dependents and to
    other advisory records, so they neither satisfy nor block this spec.
    """
    t = _version(target)
    on_line = [v for v in map(_version, versions) if v and _line(v) == _line(t)]
    return bool(on_line) and all(v >= t for v in on_line)


def _verify(mgr: str, specs: list) -> tuple:
    """Split specs into (applied, notApplied) by what the package manager now reports.

    A spec without a semver version (a bare name) only asked for a within-range move and
    has no target to check, so it stays applied.
    """
    targets = {}
    for spec in specs:
        name, version = split_spec(spec)
        if _version(version):
            targets[spec] = (name, version)
    if not targets:
        return list(specs), []
    names = sorted({name for name, _ in targets.values()})
    # npm lists the whole tree, no names: an alias copy sits under its alias name and a name
    # filter would hide it (#162).
    cmd = ["pnpm", "ls", "-r", "--json", "--depth", "99", *names] if mgr == "pnpm" else ["npm", "ls", "--all", "--json"]
    # Exit status is not checked: npm ls exits non-zero on any extraneous or missing
    # package while still printing the tree; unparseable output is the failure signal.
    found = installed_versions(_run(cmd).stdout, mgr)
    applied, not_applied = [], []
    for spec in specs:
        if spec not in targets:
            applied.append(spec)
            continue
        name, version = targets[spec]
        have = sorted((found or {}).get(name, ()))
        if found is None:
            reason = "installed versions unreadable"
        elif not have:
            reason = "not installed"
        elif not reached(version, have):
            reason = "below target"
        else:
            applied.append(spec)
            continue
        not_applied.append({"spec": spec, "installed": have, "reason": reason})
    return applied, not_applied


def _widen(rng: str, version: str) -> str:
    """Preserve the declared operator while moving it up: '^0.184.0' + '0.185.1' -> '^0.185.1'."""
    op = rng[0] if rng[:1] in ("^", "~") else ""
    return f"{op}{version}"


def _install_cmd(mgr: str, name: str, version: str, decl: dict, root: Path) -> list:
    """Command that moves a declared dependency PAST its current range, rewriting the manifest.

    npm targets a workspace by directory (`-w <dir>`); pnpm targets one by package name
    (`--filter <name>`) because pnpm's own `-w` means 'the workspace root', not 'a workspace'.
    An empty workspaceName only means 'root manifest' -- whether that root IS a workspace
    root is decided by pnpm-workspace.yaml (pnpm ignores package.json's `workspaces`), and
    `-w` outside a workspace is an error, not a no-op.
    """
    spec = f"{name}@{_widen(decl.get('range', ''), version)}"
    flag = {"dev": "-D", "optional": "-O", "peer": "--save-peer"}.get(decl.get("type", ""))
    if mgr == "pnpm":
        cmd = ["pnpm", "add"]
        if decl.get("workspaceName"):
            cmd += ["--filter", decl["workspaceName"]]
        elif (root / "pnpm-workspace.yaml").exists():
            cmd += ["-w"]
    else:
        cmd = ["npm", "install"]
        if decl.get("workspaceDir"):
            cmd += ["-w", decl["workspaceDir"]]
    return cmd + ([flag] if flag else []) + [spec]


def _run(args):
    """Safe: list form, no shell."""
    return subprocess.run(args, capture_output=True, text=True)


def _run_shell(cmd):
    """ONLY for trusted config/default strings that need shell operators (e.g. 'a || b')."""
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def pnpm_cache_dir(env=None, platform=None, home=None):
    """Platform-default pnpm cache dir (`pnpm cache dir` does not exist in every pnpm).

    Honors the `cache-dir` setting via npm_config_cache_dir, then XDG_CACHE_HOME on Linux.
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else home
    if env.get("npm_config_cache_dir"):
        return Path(env["npm_config_cache_dir"])
    if platform == "darwin":
        return home / "Library" / "Caches" / "pnpm"
    if platform.startswith("win"):
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "pnpm-cache"
    return Path(env.get("XDG_CACHE_HOME") or home / ".cache") / "pnpm"


def clear_pnpm_metadata(cache_dir):
    """Delete every `metadata*` subdirectory of pnpm's cache dir; return the names removed.

    pnpm outdated reads `latest` from these registry-metadata dirs, which
    `pnpm store prune` does not touch (issue #87). Nothing else is deleted.
    """
    if not cache_dir or not str(cache_dir):
        raise ValueError("pnpm cache dir is empty")
    cache = Path(cache_dir)
    if not cache.is_absolute() or cache.parent == cache:
        raise ValueError(f"refusing unsafe pnpm cache dir: {cache_dir!r}")
    if not cache.is_dir():
        return []
    removed = []
    for child in sorted(cache.iterdir()):
        if not child.name.startswith("metadata"):
            continue
        if child.is_symlink():
            child.unlink()
        elif child.is_dir():
            shutil.rmtree(child)
        else:
            continue
        removed.append(child.name)
    return removed


def handle(verb, argv):
    root = proj.enter_root()
    det = detect(root)
    mgr = det.get("packageManager", "npm")
    if verb == "detect":
        return det
    if verb in ("apply", "validate"):
        project, argv = proj.split_project(argv)
        proj.require_root(project, "node")
    if verb == "cache-clear":
        # registry metadata can be stale in either cache -- always clear both, each
        # guarded so a missing binary is skipped rather than fatal.
        warnings = []
        if shutil.which("pnpm"):
            _run(["pnpm", "store", "prune"])
            # `store prune` leaves registry metadata (what `pnpm outdated` reads) stale.
            try:
                clear_pnpm_metadata(pnpm_cache_dir())
            except (ValueError, OSError) as e:
                warnings.append(f"pnpm metadata cache not cleared: {mask(e)}")
        if shutil.which("npm"):
            # clears the whole _cacache, including packuments (metadata); nothing extra needed.
            _run(["npm", "cache", "clean", "--force"])
        return {"warnings": warnings}
    if verb == "outdated":
        if shutil.which(mgr) is None:
            warn(f"{mgr} not found; node outdated skipped")
            return []
        cmd = ["pnpm", "outdated", "--format", "json"] if mgr == "pnpm" else ["npm", "outdated", "--json"]
        out = _run(cmd)
        if out.returncode != 0 and not out.stdout.strip():  # a non-zero exit with output is "updates exist"
            warn(f"`{mgr} outdated` failed; no records {exit_note(out)}")
            return []
        try:
            return parse_outdated(out.stdout, mgr, dep_index(root))
        except OutdatedFailed as e:
            warn(f"`{mgr} outdated` failed; no records {exit_note(out, str(e))}")
            return []
    if verb == "audit":
        if shutil.which(mgr) is None:
            warn(f"{mgr} not found; node audit skipped")
            return []
        out = _run(["pnpm", "audit", "--json"] if mgr == "pnpm" else ["npm", "audit", "--json"])
        installed = None
        if mgr != "pnpm":
            try:
                lock_text = (root / "package-lock.json").read_text()
            except (OSError, ValueError):  # unreadable or not UTF-8: current stays unknown
                lock_text = ""
            installed = lock_versions(lock_text)
        try:
            return parse_audit(out.stdout, mgr, installed)
        except ValueError as e:
            raise RuntimeError(f"{mgr} audit failed: {mask(e)} {exit_note(out)}") from e
    if verb == "apply":
        declared = dep_index(root)
        lock = "pnpm-lock.yaml" if mgr == "pnpm" else "package-lock.json"
        modified, update_names = {lock}, []

        def _checked(cmd):
            r = _run(cmd)
            if r.returncode != 0:
                error = f"{' '.join(cmd)}: " + output_tail(r)
                return {
                    "applied": [],
                    # the lockfile and every manifest touched so far (#165)
                    "filesModified": changed_files(sorted(modified), cwd=root, context=error),
                    "error": error,
                }
            return None

        for spec in argv:
            name, version = split_spec(spec)
            decl = declared.get(name)
            if decl:
                modified.add(decl["location"])
            # Rewrite a manifest only for a declared dependency whose target is PROVABLY
            # outside its range -- `update` alone can never cross that boundary, which is
            # why an out-of-range spec used to be silently dropped. Bare names, transitive
            # packages and unrecognized range forms all stay on `update`, which touches
            # only the lockfile.
            if version and decl and satisfies(version, decl.get("range", "")) is False:
                err = _checked(_install_cmd(mgr, name, version, decl, root))
                if err:
                    return err
            else:
                update_names.append(name)
        # pnpm 10 leaves an undeclared (transitive) name where it is when the same `update`
        # also names a declared one (#138), so pnpm gets one call per kind. npm moves both
        # in one call.
        # In a pnpm workspace a bare `update` only touches the root importer (#162).
        recursive = ["-r"] if mgr == "pnpm" and (root / "pnpm-workspace.yaml").exists() else []
        if mgr == "pnpm":
            groups = [[n for n in update_names if n in declared], [n for n in update_names if n not in declared]]
        else:
            groups = [update_names]
        for names in groups:
            if names:
                err = _checked([mgr, *recursive, "update", *names])
                if err:
                    return err
        err = _checked([mgr, "install"])
        if err:
            return err
        # The installed tree is the evidence: an exit status of 0 does not mean a spec moved,
        # and a security fix reported as landed when it did not is the dangerous case.
        applied, not_applied = _verify(mgr, list(argv))
        return {
            "applied": applied,
            "notApplied": not_applied,
            "filesModified": changed_files(sorted(modified), cwd=root),
        }
    if verb == "validate":
        results = {}
        cmds = (
            ("build", f"{mgr} run build"),
            ("test", f"{mgr} test"),
            ("lint", f"{mgr} run lint:all || {mgr} run lint"),
        )
        for step, cmd in cmds:
            r = _run_shell(cmd)  # trusted: mgr is 'pnpm'|'npm', not user data
            results[step] = "pass" if r.returncode == 0 else "fail"
            results[step + "_output"] = output_tail(r)
        return results
    raise ValueError(f"node: unknown verb {verb}")
