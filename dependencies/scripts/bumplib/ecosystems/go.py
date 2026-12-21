"""Go ecosystem adapter."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .. import contracts as c
from .. import projects as proj
from ..categorize import classify_bump, parse_semver
from ..failures import error_tail as _error_tail
from ..failures import exit_note, mask, output_tail, warn
from ..gitfiles import changed_files, repo_toplevel

_OUTDATED = re.compile(r"^(\S+)\s+(\S+)\s+\[(\S+)\]")


def parse_outdated(text: str, required: dict | None = None) -> list:
    """Parse `go list -m -u all`. With `required` (see required_modules), keep only
    modules go.mod itself requires: `all` also lists the whole build graph, and
    `go get` on a graph-only module adds it to go.mod as a new indirect require."""
    recs = []
    for line in text.splitlines():
        m = _OUTDATED.match(line.strip())
        if not m:
            continue
        name, cur, lat = m.group(1), m.group(2), m.group(3)
        if required is not None and name not in required:
            continue
        recs.append(
            c.UpdateRecord(
                name=name,
                current=cur,
                latest=lat,
                wanted=lat,
                bump=classify_bump(cur, lat),
                kind=required[name] if required else "direct",
                location="go.mod",
                ecosystem="go",
            )
        )
    return recs


def required_modules(gomod_text: str) -> dict:
    """{module path: "direct" | "indirect"} for every require entry in go.mod."""
    out, in_block = {}, False
    for line in gomod_text.splitlines():
        s = line.strip()
        if s.startswith("require ("):
            in_block = True
            continue
        if in_block and s == ")":
            in_block = False
            continue
        if not (in_block or s.startswith("require ")):
            continue
        toks = s.split("//")[0].split()
        if toks and toks[0] == "require":
            toks = toks[1:]
        if len(toks) >= 2 and toks[1].startswith("v"):
            out[toks[0]] = "indirect" if "// indirect" in s else "direct"
    return out


def _workspace_gomods(root: Path) -> list:
    """go.mod files to read: the root one plus each go.work `use` dir, if any."""
    mods, in_use = [root / "go.mod"], False
    work = root / "go.work"
    for line in work.read_text().splitlines() if work.exists() else []:
        s = line.strip()
        if s.startswith("use ("):
            in_use = True
        elif in_use and s == ")":
            in_use = False
        elif s.startswith("use "):
            mods.append(root / s[4:].strip() / "go.mod")
        elif in_use and s and not s.startswith("//"):
            mods.append(root / s / "go.mod")
    return [m for m in mods if m.exists()]


def replace_targets(gomod_text: str) -> set:
    out, in_block = set(), False
    for line in gomod_text.splitlines():
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        if s.startswith("replace ("):
            in_block = True
            continue
        if in_block:
            if s == ")":
                in_block = False
            elif "=>" in s:
                out.add(s.split("=>")[0].strip().split()[0])
            continue
        if s.startswith("replace ") and "=>" in s:
            out.add(s[len("replace ") :].split("=>")[0].strip().split()[0])
    return out


def pinned_names(gomod_text: str) -> set:
    out = set()
    for line in gomod_text.splitlines():
        if "// pinned:" not in line:
            continue
        toks = line.split("//")[0].strip().split()
        if not toks:
            continue
        name = toks[1] if toks[0] == "require" and len(toks) > 1 else toks[0]
        out.add(name)
    return out


# govulncheck reports the standard library and the go command as modules. Neither is
# raised with `go get <module>@<version>`; the remedy is a newer Go toolchain.
_TOOLCHAIN_MODULES = ("stdlib", "toolchain")
_LEVELS = {"module": 1, "package": 2, "symbol": 3}


def _json_stream(json_text: str, what: str = "govulncheck output"):
    """Yield each object of a stream of concatenated JSON values. Content that cannot be
    decoded raises ValueError naming `what`: a truncated stream must not silently drop its tail."""
    dec = json.JSONDecoder()
    idx, n = 0, len(json_text)
    while idx < n:
        while idx < n and json_text[idx].isspace():
            idx += 1
        if idx >= n:
            return
        try:
            obj, idx = dec.raw_decode(json_text, idx)
        except ValueError as e:
            raise ValueError(f"{what} has undecodable content at offset {idx}: {e}") from e
        yield obj


def parse_vuln(json_text: str) -> list:
    """Parse govulncheck -json output: a stream of concatenated JSON objects.

    An `osv` message is a catalog entry, not a verdict: govulncheck emits every
    database record of every module in the build, whatever version is in use. A
    `finding` message is the verdict: the OSV id, the module and version it was found
    in (the first trace frame) and the version that fixes it (absent when none does).
    Emit one Advisory per (module, OSV id) that has a finding; the `osv` record only
    supplies its summary and severity. A malformed finding, or a stream with undecodable
    content, raises ValueError."""
    osvs, found, module_level = {}, {}, {}
    seen_message = False
    for obj in _json_stream(json_text):
        if not isinstance(obj, dict):
            raise ValueError(f"govulncheck output has a {type(obj).__name__} value where an object was expected")
        seen_message = seen_message or any(k in obj for k in ("config", "progress", "osv", "finding"))
        osv, finding = obj.get("osv"), obj.get("finding")
        if isinstance(osv, dict) and osv.get("id"):
            osvs.setdefault(osv["id"], osv)
        if "finding" in obj and not isinstance(finding, dict):
            raise ValueError("govulncheck finding is not an object")
        if finding is None:
            continue
        osv_id = finding.get("osv", "")
        if not isinstance(osv_id, str):
            raise ValueError("govulncheck finding osv id is not a string")
        trace = finding.get("trace")
        frame = trace[0] if isinstance(trace, list) and trace and isinstance(trace[0], dict) else {}
        module = frame.get("module", "")
        for name, value in (
            ("module", module),
            ("version", frame.get("version", "")),
            ("fixed_version", "" if finding.get("fixed_version") is None else finding["fixed_version"]),
        ):
            if not isinstance(value, str):
                raise ValueError(f"govulncheck finding {name} is not a string: {osv_id or '(no id)'}")
        if not osv_id or not module:
            raise ValueError(f"govulncheck finding without a module: {osv_id or '(no id)'}")
        level = "symbol" if frame.get("function") else "package" if frame.get("package") else "module"
        if _LEVELS[level] > _LEVELS.get(module_level.get(module), 0):
            module_level[module] = level
        entry = found.setdefault((module, osv_id), {"current": "", "fixed": ""})
        entry["current"] = entry["current"] or frame.get("version", "")
        entry["fixed"] = entry["fixed"] or finding.get("fixed_version") or ""
    if not seen_message:
        raise ValueError("no config, progress, osv or finding message: not govulncheck output")
    advs = []
    for (module, osv_id), f in found.items():
        osv = osvs.get(osv_id, {})
        meta = {"level": module_level[module]}
        if module in _TOOLCHAIN_MODULES:
            meta["needsPlan"] = "Go toolchain advisory; raise the go or toolchain directive"
        advs.append(
            c.Advisory(
                package=module,
                ecosystem="go",
                severity=osv.get("database_specific", {}).get("severity", ""),
                current=f["current"],
                fixed=f["fixed"],
                ids=[osv_id],
                summary=osv.get("summary", ""),
                source="govulncheck",
                meta=meta,
            )
        )
    return advs


def parse_list_stream(json_text: str) -> dict:
    """Parse `go list -m -e -json` over several args: concatenated JSON objects.
    Returns {"path@version": GoMod file path}; a record with an error or without a
    GoMod file is left out, so the caller treats it as unknown."""
    out = {}
    for obj in _json_stream(json_text, "go list output"):
        if not isinstance(obj, dict):
            raise ValueError(f"go list output has a {type(obj).__name__} value where an object was expected")
        if obj.get("Path") and obj.get("Version") and obj.get("GoMod") and not obj.get("Error"):
            out[f"{obj['Path']}@{obj['Version']}"] = obj["GoMod"]
    return out


def module_line(gomod_text: str) -> str:
    """The module path a go.mod declares, or "" when it has no readable module line."""
    for line in gomod_text.splitlines():
        s = line.split("//")[0].strip()
        if s.startswith("module") and s[6:7] in (" ", "\t", "("):
            toks = s[6:].strip().strip("()").strip().split()
            return toks[0].strip('"`') if toks else ""
    return ""


def last_version_with_path(current: str, latest: str, candidates: list, declared: dict, path: str) -> str:
    """Highest release above `current` (below `latest`) whose go.mod still declares
    `path`; "" when none does. `declared` maps a version to its declared module path."""
    cur, lat = parse_semver(current), parse_semver(latest)
    keep = [v for v in candidates if "-" not in v and cur < parse_semver(v) < lat and declared.get(v) == path]
    return max(keep, key=parse_semver, default="")


def _declared_paths(specs: list) -> dict:
    """{spec: declared module path} from the cached .mod of each `path@version`.
    One batched `go list` (field-limited, so no source zip is fetched); specs it
    cannot resolve are absent."""
    if not specs:
        return {}
    r = _run(["go", "list", "-m", "-e", "-json=Path,Version,GoMod,Error", *specs])
    if r.returncode != 0 and not r.stdout.strip():
        warn(f"go list failed with no output {exit_note(r)}; rename detection skipped for {len(specs)} module(s)")
        return {}
    try:
        listed = parse_list_stream(r.stdout)
    except ValueError as e:
        warn(f"go list output is unusable ({mask(e)}); rename detection skipped for {len(specs)} module(s)")
        return {}
    out = {}
    for spec, gomod in listed.items():
        try:
            declared = module_line(Path(gomod).read_text())
        except OSError:
            continue
        if declared:
            out[spec] = declared
    return out


def _versions(name: str) -> list:
    r = _run(["go", "list", "-m", "-versions", name])
    toks = r.stdout.split()
    return toks[1:] if r.returncode == 0 and toks[:1] == [name] else []


def detect_renames(recs: list) -> None:
    """Mark records whose latest version declares a different module path (meta.renamedTo)
    and the last version still under the old path (meta.lastVersionWithPath).
    Any lookup failure leaves the record unchanged."""
    todo = [r for r in recs if r.bump != c.BUMP_NONE]
    declared = _declared_paths([f"{r.name}@{r.latest}" for r in todo])
    for r in todo:
        new = declared.get(f"{r.name}@{r.latest}")
        if not new or new == r.name:
            continue
        cands = [
            v
            for v in _versions(r.name)
            if "-" not in v and parse_semver(r.current) < parse_semver(v) < parse_semver(r.latest)
        ]
        got = _declared_paths([f"{r.name}@{v}" for v in cands])
        r.meta["renamedTo"] = new
        r.meta["lastVersionWithPath"] = last_version_with_path(
            r.current, r.latest, cands, {v: got.get(f"{r.name}@{v}") for v in cands}, r.name
        )


_RENAMED = re.compile(r"module declares its path as:\s*(\S+)\s+but was required as:\s*(\S+)")


def parse_renamed(output: str) -> list:
    """[{"required": Y, "declared": X}] from go's `module declares its path as: X
    but was required as: Y` errors."""
    return [{"required": m.group(2), "declared": m.group(1)} for m in _RENAMED.finditer(output)]


def _run(args):
    """Safe: args is a list, no shell — metacharacters in package specs cannot inject."""
    return subprocess.run(args, capture_output=True, text=True)


_SEMVER = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def version_key(v: str):
    """Semver precedence key for a Go module version, None when it is not vMAJOR.MINOR.PATCH.

    Build metadata (+incompatible) is dropped. A release sorts above any pre-release of the
    same triple; pre-release identifiers compare one by one, numbers below text.
    """
    m = _SEMVER.match(v) if isinstance(v, str) else None
    if not m:
        return None
    major, minor, patch, pre = m.groups()
    triple = (int(major), int(minor), int(patch))
    if pre is None:
        return (*triple, 1, ())
    return (*triple, 0, tuple((0, int(i)) if i.isdigit() else (1, i) for i in pre.split(".")))


def parse_modules(json_text: str):
    """{path: record} from the concatenated JSON objects `go list -m -json` prints.

    Unlike parse_list_stream this keeps records carrying an `Error`. None when the text is
    empty or any part of it is not a JSON object with a Path.
    """
    dec = json.JSONDecoder()
    text, pos, mods = json_text or "", 0, {}
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        try:
            rec, pos = dec.raw_decode(text, pos)
        except ValueError:
            return None
        if not isinstance(rec, dict) or not isinstance(rec.get("Path"), str):
            return None
        mods[rec["Path"]] = rec
    return mods or None


def _verify(specs: list) -> tuple:
    """Split specs into (applied, notApplied) by what `go list -m` reports after the last step.

    A spec without a semver target (a bare module path) only asked for a move and stays
    applied. -mod=readonly: a plain `go list -m` fails with "inconsistent vendoring" in a
    vendored module after `go get`, and -mod=mod is refused in a workspace.
    """
    targets = {}
    for spec in specs:
        path, _, version = spec.partition("@")
        if version_key(version):
            targets[spec] = (path, version)
    if not targets:
        return list(specs), []
    paths = sorted({path for path, _ in targets.values()})
    cmd = ["go", "list", "-mod=readonly", "-m", "-e", "-json=Path,Version,Replace,Error", *paths]
    # Exit status is not checked, as for node: unparseable output is the failure signal.
    mods = parse_modules(_run(cmd).stdout)
    applied, not_applied = [], []
    for spec in specs:
        if spec not in targets:
            applied.append(spec)
            continue
        path, version = targets[spec]
        rec = mods.get(path) if mods is not None else None
        installed, reason = [], None
        if mods is None:
            reason = "installed versions unreadable"
        elif rec is None or rec.get("Error"):
            reason = "not installed"
        elif isinstance(rec.get("Replace"), dict):
            rep = rec["Replace"]
            installed, reason = [rep.get("Version") or rep.get("Path") or ""], "replaced"
        else:
            have = rec.get("Version") or ""
            installed = [have]
            if version_key(have) is None:
                reason = "installed versions unreadable"
            elif version_key(have) < version_key(version):
                reason = "below target"
        if reason:
            not_applied.append({"spec": spec, "installed": installed, "reason": reason})
        else:
            applied.append(spec)
    return applied, not_applied


def _run_shell(cmd):
    """ONLY for trusted, config-sourced command strings that may use shell operators
    (e.g. 'go vet ./...'). Never pass per-run/user data here — use _run(list) for that.
    Same trust level as a Makefile target the project already runs."""
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def handle(verb, argv):
    root = proj.enter_root()
    if verb == "detect":
        present = (root / "go.mod").exists()
        out = {"present": present, "ecosystem": "go", "packageManager": "", "workspace": (root / "go.work").exists()}
        if present:
            members = [os.path.relpath(m.parent, root).replace(os.sep, "/") for m in _workspace_gomods(root)]
            out["projects"] = proj.merge([{"dir": proj.ROOT, "members": [proj.ROOT, *members]}])
        return out
    if verb in ("apply", "validate"):
        project, argv = proj.split_project(argv)
        proj.require_root(project, "go")
    if verb == "cache-clear":
        return {"warnings": []}  # go refreshes via `go list`; no aggressive clean
    if verb == "outdated":
        # -mod=readonly: in a vendored module a plain `go list -m -u` fails with "can't determine
        # available upgrades using the vendor directory".
        out = _run(["go", "list", "-mod=readonly", "-m", "-u", "all"])
        if out.returncode != 0 and not out.stdout.strip():
            warn(f"`go list -mod=readonly -m -u all` failed; no records {exit_note(out)}")
            return []
        required = {}
        for gomod in _workspace_gomods(root):
            required.update(required_modules(gomod.read_text()))
        recs = parse_outdated(out.stdout, required)
        detect_renames(recs)
        return recs
    if verb == "audit":
        if shutil.which("govulncheck") is None:
            warn("govulncheck not found; go audit skipped")
            return []
        out = _run(["govulncheck", "-json", "./..."])
        try:
            advs = parse_vuln(out.stdout)
        except ValueError as e:
            raise RuntimeError(f"govulncheck output is unusable ({mask(e)}) {exit_note(out)}") from e
        if out.returncode != 0 and not advs:
            raise RuntimeError(f"govulncheck failed with no findings {exit_note(out)}")
        if out.returncode != 0:
            tail = _error_tail(out, stdout_fallback=False)
            warn(f"govulncheck reported {len(advs)} finding(s); the scan may be incomplete {exit_note(out, tail)}")
        return advs
    if verb == "apply":
        steps = [["go", "get", spec] for spec in argv]  # spec e.g. "github.com/foo/bar@v1.2.3"
        steps.append(["go", "mod", "tidy"])
        workspace = (root / "go.work").exists()
        if workspace:
            steps.append(["go", "work", "sync"])
        # A vendored module keeps its dependency sources in vendor/; go get and go mod tidy
        # leave it stale and `go build` then refuses ("inconsistent vendoring"). `go mod
        # vendor` is refused inside a workspace, which has its own `go work vendor`.
        vendored = (root / "vendor" / "modules.txt").exists()
        if vendored:
            steps.append(["go", "work", "vendor"] if workspace else ["go", "mod", "vendor"])
        candidates = ["go.mod", "go.sum"]
        if workspace:
            # go work sync edits every member's go.mod/go.sum, and workspace commands write
            # go.work.sum: the unit-scoped reset (#165) must cover them.
            candidates += ["go.work", "go.work.sum"]
            # A member outside the repository (`use ../x`) is not this repo's file: git
            # refuses to status it and Phase 8 could not stage it.
            bound = repo_toplevel(root) or root.resolve()
            for m in _workspace_gomods(root):
                d = os.path.relpath(m.parent, root).replace(os.sep, "/")
                if d == ".":
                    continue
                if not m.parent.resolve().is_relative_to(bound):
                    warn(f"go.work member {d} is outside the repository; its files are not reported")
                elif repo_toplevel(m.parent) not in (None, bound):
                    warn(f"go.work member {d} is in a submodule or nested repository; its files are not reported")
                else:
                    candidates += [f"{d}/go.mod", f"{d}/go.sum"]
        if vendored:
            candidates.append("vendor/")
        for cmd in steps:
            r = _run(cmd)
            if r.returncode != 0:
                text = output_tail(r)
                # An error result still names what the failed step left changed (#165): the
                # skill resets exactly those files and no others.
                error = f"{' '.join(cmd)}: " + text
                res = {
                    "applied": [],
                    "filesModified": changed_files(candidates, cwd=root, context=error),
                    "error": error,
                }
                if renamed := parse_renamed(text):
                    res["renamed"] = renamed
                return res
        applied, not_applied = _verify(list(argv))
        return {
            "applied": applied,
            "notApplied": not_applied,
            "filesModified": changed_files(candidates, cwd=root),
        }
    if verb == "validate":
        results = {}
        for step, cmd in (("build", "go build ./..."), ("test", "go test ./..."), ("lint", "go vet ./...")):
            r = _run_shell(cmd)  # trusted config/default strings
            results[step] = "pass" if r.returncode == 0 else "fail"
            results[step + "_output"] = output_tail(r)
        return results
    raise ValueError(f"go: unknown verb {verb}")
