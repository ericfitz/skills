"""Hook-driven CATS run pipeline: preflight, token resolution, invocation, parse, classify."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

import runfiles

from . import results
from .classify import ClassifyResult, classify_db
from .config import Config, Identity
from .parse import DEFAULT_SECRET_HEADERS, ParseStats, parse_report
from .rules import RuleError, load_rules

try:
    import fcntl
except ImportError:  # pragma: no cover - not on Windows
    fcntl = None  # ty: ignore[invalid-assignment]

TOOL_VERSION = "0.1.0"

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
# CATS pseudo-codes for connection refused / transport failure — not real HTTP
# status codes, but rows CATS itself emits when a request never got a response.
CONNECTION_ERROR_CODES = (953, 999)


def detect_port_forward(server_url: str, ps_output: str | None = None) -> str | None:
    """Return the command line of a kubectl port-forward bound to the server's
    local port, or None. Only meaningful for loopback URLs. Reads the process
    table, never a pidfile — pidfiles for these forwards are demonstrably stale
    (TMI #580). (pure given ps_output)"""
    parts = urllib.parse.urlsplit(server_url)
    if (parts.hostname or "").lower() not in _LOOPBACK_HOSTS:
        return None
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if ps_output is None:
        try:
            proc = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, check=False)
        except OSError:
            return None
        if proc.returncode != 0:
            return None
        ps_output = proc.stdout
    pat = re.compile(rf"(?:^|\s){port}(?::\d+)?(?:\s|$)")
    for line in ps_output.splitlines():
        cmd = line.strip()
        if "kubectl" in cmd and "port-forward" in cmd and pat.search(cmd.split("port-forward", 1)[1]):
            return cmd
    return None


class HookError(Exception):
    """A configured hook or token command failed."""


class PreflightError(Exception):
    """The environment is not ready to fuzz."""


class FixtureError(Exception):
    """Seeded fixtures the campaign depends on are missing before it starts."""


@dataclass(frozen=True)
class Fixture:
    """A seeded id the campaign substitutes, and how to prove it still exists."""

    key: str
    id: str
    verify_url: str
    anchor_path: str
    decoyed: bool


def load_fixtures(path: Path) -> list[Fixture]:
    """Read a fixture manifest written by the seed hook; raise FixtureError if malformed."""
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise FixtureError(
            f"fixture manifest not found: {path}. It is written by the seed hook, so "
            "this usually means seeding did not run (did you pass --skip-seed?) or it "
            "failed before writing the manifest. Unset `cats.fixtures` to disable the "
            "fixture-integrity gates."
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise FixtureError(f"fixture manifest {path} is unreadable: {exc}") from exc

    entries = raw.get("fixtures")
    if not isinstance(entries, list):
        raise FixtureError(f"fixture manifest {path}: 'fixtures' must be a list")
    fixtures: list[Fixture] = []
    for entry in entries:
        try:
            fixtures.append(
                Fixture(
                    key=str(entry["key"]),
                    id=str(entry["id"]),
                    verify_url=str(entry["verify_url"]),
                    anchor_path=str(entry.get("anchor_path", "")),
                    decoyed=bool(entry.get("decoyed", False)),
                )
            )
        except (KeyError, TypeError) as exc:
            raise FixtureError(f"fixture manifest {path}: malformed entry {entry!r} ({exc})") from exc
    return fixtures


def check_fixtures(fixtures: Sequence[Fixture], server: str, header: str, value: str) -> list[tuple[Fixture, str]]:
    """GET each fixture's verify_url; return (fixture, reason) for every one that is gone.

    A fixture is considered alive on any 2xx and dead on 404/410. Anything else
    (401/403/5xx, a transport error) is reported too, but with the status named,
    because "the gate could not tell" must not read as "the fixture is fine" —
    that is the same silent-pass failure the run-validity gates exist to stop.
    """
    dead: list[tuple[Fixture, str]] = []
    for fixture in fixtures:
        url = server.rstrip("/") + "/" + fixture.verify_url.lstrip("/")
        request = urllib.request.Request(url, headers={header: value}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                if not 200 <= response.status < 300:
                    dead.append((fixture, f"HTTP {response.status}"))
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                dead.append((fixture, f"HTTP {exc.code} (gone)"))
            else:
                dead.append((fixture, f"HTTP {exc.code} (could not verify)"))
        except (urllib.error.URLError, OSError) as exc:
            dead.append((fixture, f"unreachable ({exc})"))
    return dead


def describe_dead_fixtures(dead: Sequence[tuple[Fixture, str]]) -> list[str]:
    """Format dead fixtures as one actionable line each, naming the fix (pure)."""
    lines = []
    for fixture, reason in dead:
        if fixture.decoyed:
            fix = (
                f"{fixture.anchor_path} already has a decoy override, so the decoy is not "
                "working — check that the throwaway is actually seeded and that the "
                "per-path section names the right parameter"
            )
        else:
            fix = (
                f"point {fixture.anchor_path} at a throwaway decoy in the seed's refData "
                "so DELETE consumes the decoy instead of this fixture"
            )
        lines.append(f"  - {fixture.key} ({fixture.id}): {reason}; {fix}")
    return lines


@dataclass
class RunResult:
    run_id: str
    db_path: Path
    report_dir: Path
    cats_exit_code: int
    parse_stats: ParseStats | None
    classify_result: ClassifyResult | None
    connection_errors: int | None = None
    unauthenticated: int | None = None
    total_tests: int | None = None
    max_connection_error_pct: float = 1.0
    max_unauthenticated_pct: float = 5.0
    dead_fixtures: list[tuple[Fixture, str]] = field(default_factory=list)
    pruned: list[Path] = field(default_factory=list)
    pruned_bytes: int = 0
    pruned_reports: list[Path] = field(default_factory=list)

    @property
    def contamination_reasons(self) -> list[str]:
        """Every run-validity gate this run failed, as human-readable sentences.

        Two distinct ways a completed campaign can be worthless, both of which
        have actually happened and neither of which shows up as a failure
        anywhere else:

        - transport: connection errors (CATS codes 953/999) mean most requests
          never reached the API at all (TMI #463/#578, a throttled port-forward).
        - credential: a high rate of unexpected 401s means the campaign lost
          its bearer token partway through and everything after that point
          exercised only the unauthenticated path (TMI #591, a fuzzed
          self-logout endpoint).

        - fixture: a seeded fixture the campaign depends on no longer exists at
          the end of the run, so the campaign deleted its own test data and
          every later test nested under that fixture ran against a 404 (TMI
          #608). Unlike the two rate gates this one is not a percentage — a
          single dead anchor silently invalidates every path beneath it.

        Empty when no stats are available (e.g. --skip-parse) or the run had
        zero tests, except for the fixture gate, which does not depend on
        parsed results and so is reported either way.
        """
        reasons: list[str] = []
        if self.dead_fixtures:
            reasons.append(
                f"{len(self.dead_fixtures)} seeded fixture(s) did not survive the campaign, "
                "so every test nested under them ran against a resource that no longer "
                "existed and their results are meaningless:\n" + "\n".join(describe_dead_fixtures(self.dead_fixtures))
            )
        if not self.total_tests:
            return reasons
        if self.connection_errors is not None:
            pct = 100.0 * self.connection_errors / self.total_tests
            if pct > self.max_connection_error_pct:
                reasons.append(
                    f"connection-error rate {pct:.2f}% exceeds max_connection_error_pct "
                    f"({self.max_connection_error_pct}%) — {self.connection_errors} of "
                    f"{self.total_tests} requests never reached the API. Likely cause: an "
                    "unreachable server, or a throttled userspace kubectl port-forward "
                    "silently dropping requests under load."
                )
        if self.unauthenticated is not None:
            pct = 100.0 * self.unauthenticated / self.total_tests
            if pct > self.max_unauthenticated_pct:
                reasons.append(
                    f"unauthenticated rate {pct:.2f}% exceeds max_unauthenticated_pct "
                    f"({self.max_unauthenticated_pct}%) — {self.unauthenticated} of "
                    f"{self.total_tests} tests got an unexpected 401, so the "
                    "campaign lost its credential partway through and the rest of the "
                    "run only exercised the unauthenticated path. Likely cause: a fuzzed "
                    "endpoint that revokes the caller's own token; add it to "
                    "`cats.skip_paths` and fuzz it on its own with `run --path`."
                )
        return reasons

    @property
    def contaminated(self) -> bool:
        """True if the run failed any validity gate — see contamination_reasons."""
        return bool(self.contamination_reasons)


def redact(text: str, token: str) -> str:
    """Replace every occurrence of a secret token in *text* with a placeholder (pure)."""
    return text.replace(token, "[REDACTED]") if token else text


def run_hook(name: str, command: str, cwd: Path, env: dict[str, str]) -> None:
    """Run a repo-owner-authored shell command; raise HookError on nonzero exit.

    `shell=True` is deliberate: hooks are shell command strings authored by the
    repo owner in their own gitignored config file (the same trust model as a
    Makefile recipe or a git hook), and need shell semantics (&&, pipes, env
    expansion, quoting). Nothing from fuzz results, the OpenAPI spec, or the
    network ever reaches this string.
    """
    proc = subprocess.run(command, shell=True, cwd=str(cwd), env={**os.environ, **env}, check=False)
    if proc.returncode != 0:
        raise HookError(f"{name} hook failed (exit {proc.returncode}): {command}")


def resolve_token(identity: Identity, cwd: Path, env: dict[str, str]) -> str:
    """Run an identity's token_cmd and capture its trimmed stdout as the bearer token.

    Same `shell=True` trust model as `run_hook` — see its docstring.
    """
    proc = subprocess.run(
        identity.token_cmd,
        shell=True,
        cwd=str(cwd),
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        # By convention stdout is the token channel and stderr is the
        # diagnostic channel, so a well-behaved token_cmd never puts the
        # token itself on stderr — including a bounded tail here is safe.
        # Do not add stdout to this message.
        stderr_tail = (proc.stderr or "").strip()[-500:]
        detail = f" — stderr: {stderr_tail}" if stderr_tail else ""
        raise HookError(
            f"token_cmd for identity {identity.name!r} failed (exit {proc.returncode}): {identity.token_cmd}{detail}"
        )
    token = (proc.stdout or "").strip()
    if not token:
        raise HookError(f"token_cmd for identity {identity.name!r} produced no token: {identity.token_cmd}")
    return token


def write_headers_file(directory: Path, header: str, value: str, extra: dict[str, str] | None = None) -> Path:
    """Write ``directory / "cats-headers.yml"`` readable only by the owner; an existing file is never overwritten.

    *extra* is merged into the same `all:` block as the auth header. Config
    validation already rejects an extra header named the same as the auth
    header, so the auth entry is written last here only as a belt-and-braces
    guarantee that a token can never be displaced by a config edit.
    """
    headers = dict(extra or {})
    headers[header] = value
    # yaml.safe_dump, not an f-string: a header value starting with a
    # YAML-special character (*, &, {, [, !, %, @, backtick) or containing
    # ": " would otherwise produce a malformed headers file that CATS
    # fails on with an opaque error.
    data = yaml.safe_dump({"all": headers}).encode()
    path = directory / "cats-headers.yml"
    # O_EXCL with mode 0o600: the token is never readable by anyone else, and a leftover file is an error, not a
    # silent overwrite.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:  # os.write may write less than asked
                view = view[os.write(fd, view) :]
        finally:
            os.close(fd)
    except BaseException:
        # The file exists on disk; a write failure here (ENOSPC, EIO, ...) must not leave a token-bearing file
        # behind permanently: nothing else will ever clean up a path this function never returned.
        os.unlink(path)
        raise
    return path


def _cats_executable() -> str:
    """The CATS binary as an absolute path, or the bare name when ``which`` finds none.

    CATS is spawned in the run's scratch, so a relative ``PATH`` entry that ``which`` resolved against the caller's
    directory must not be left for the scratch to resolve again (#160).
    """
    found = shutil.which("cats")
    return os.path.abspath(found) if found else "cats"


def build_cats_argv(
    config: Config, *, headers_file: Path, report_dir: Path, path_filter: str | None, rate: int | None, blackbox: bool
) -> list[str]:
    """Build the CATS invocation as an argv list (never shell=True — see module docstring)."""
    opts = config.cats
    argv = [
        _cats_executable(),
        f"--contract={config.spec}",
        f"--server={config.server}",
        f"--headers={headers_file}",
        f"--output={report_dir}",
        f"--maxRequestsPerMinute={rate if rate is not None else opts.max_requests_per_minute}",
    ]
    if blackbox:
        argv.append("-b")
    if opts.http_methods:
        argv.append(f"-X={','.join(opts.http_methods)}")
    if opts.ref_data:
        argv.append(f"--refData={opts.ref_data}")
    for value in opts.skip_field_format:
        argv.append(f"--skipFieldFormat={value}")
    for value in opts.skip_field:
        argv.append(f"--skipField={value}")
    if opts.skip_fuzzers:
        argv.append(f"--skipFuzzers={','.join(opts.skip_fuzzers)}")
    for entry in opts.skip_fuzzers_for_extension:
        value = entry.get("value", "true")
        fuzzers = ",".join(entry["fuzzers"])
        argv.append(f"--skipFuzzersForExtension={entry['extension']}={value}:{fuzzers}")
    # An explicit --path/--paths filter is a deliberate narrowing by the caller
    # (usually to fuzz one of the skipped paths on its own), so it wins over the
    # configured skip list rather than being silently subtracted from.
    if opts.skip_paths and not path_filter:
        argv.append(f"--skipPaths={','.join(opts.skip_paths)}")
    if path_filter:
        argv.append(f"--paths={path_filter}")
    argv.extend(opts.extra_args)
    return argv


def _relative_file_args(config: Config) -> list[tuple[str, Path]]:
    """The ``extra_args`` that name a file by a relative path that exists under the repository root (#160).

    Returns ``(the argument as written, the absolute path to use)``. A value is the part after ``=`` of ``--opt=value``,
    or a bare word that follows a ``--opt`` without ``=``. Absolute paths and values that are not files under the
    repository root are fine.
    """
    found: list[tuple[str, Path]] = []
    option: str | None = None
    for arg in config.cats.extra_args:
        text = str(arg)
        if text.startswith("-"):
            if "=" in text:
                shown, value = text, text.split("=", 1)[1]
                option = None
            else:
                option = text
                continue
        elif option is not None:
            shown, value = f"{option} {text}", text
            option = None
        else:
            continue
        if not value or os.path.isabs(value):
            continue
        try:
            is_file = (config.repo_root / value).is_file()
        except OSError:
            is_file = True  # unknowable (permission denied): refuse it rather than let CATS resolve it elsewhere
        if is_file:
            found.append((shown, config.repo_root / value))
    return found


def checks(config: Config, *, allow_port_forward: bool | None = None) -> list[tuple[str, bool, str]]:
    """Run every "ready to fuzz" check independently and report all of them.

    This is the single source of truth for what "ready" means: `preflight` raises
    on the first failing entry (fail-fast, for `run`), and `cats_tool.py doctor`
    prints every entry (full report, for a human). Keeping one function means the
    two callers can't drift apart on wording or on what counts as a check — they
    did exactly that before this was extracted (doctor and preflight independently
    hand-wrote near-identical checks with slightly different messages).
    """
    if allow_port_forward is None:
        allow_port_forward = config.allow_port_forward

    results: list[tuple[str, bool, str]] = []

    if config.spec.exists():
        results.append(("spec", True, str(config.spec)))
    else:
        results.append(("spec", False, f"OpenAPI spec not found: {config.spec}"))

    # Server path check runs before the health probe below: a kubectl port-forward
    # makes that probe succeed misleadingly (the health endpoint answers fine even
    # while the forward is silently dropping most fuzz traffic under load).
    forward_cmd = detect_port_forward(config.server)
    if forward_cmd is None:
        results.append(("server path", True, f"direct connection: {config.server}"))
    elif allow_port_forward:
        results.append(
            (
                "server path",
                True,
                f"kubectl port-forward on the server port EXPLICITLY ALLOWED: {forward_cmd}",
            )
        )
    else:
        detail = (
            f"server {config.server!r} is reached through a kubectl port-forward: "
            f"{forward_cmd!r}. A userspace port-forward silently drops requests under "
            "load (~46% observed as connection-error codes 953/999 in a real campaign), "
            "and those get absorbed by the CONNECTION_ERROR_999 false-positive rule, so "
            "the run *looks* clean while most of the API was never actually reached. "
            "Point `server:` at a directly reachable endpoint (e.g. a NodePort) instead, "
            "or if you truly need to fuzz through this forward, pass `run "
            "--allow-port-forward` or set `allow_port_forward: true` in config.yaml."
        )
        results.append(("server path", False, detail))

    cats_path = shutil.which("cats")
    if cats_path is None:
        detail = (
            "cats binary not found on PATH. Install CATS "
            "(https://github.com/Endava/cats) — e.g. `brew install cats` — "
            "and make sure it is on PATH."
        )
        results.append(("cats binary", False, detail))
    else:
        version = _cats_version()
        results.append(("cats binary", True, version or f"found at {cats_path} (version unknown)"))

    relative = _relative_file_args(config)
    if relative:
        detail = "; ".join(
            f"cats.extra_args {shown!r} is a relative path to a file that exists under {config.repo_root}, but CATS "
            f"runs in the run's scratch directory and would not find it there: use the absolute path {absolute}"
            for shown, absolute in relative
        )
        results.append(("extra_args", False, detail))
    else:
        results.append(("extra_args", True, "no relative file path in cats.extra_args"))

    try:
        rules = load_rules(config.false_positives)
    except RuleError as exc:
        results.append(
            (
                "rules",
                False,
                f"invalid false-positive rules ({config.false_positives}): {exc}",
            )
        )
    else:
        results.append(("rules", True, f"{len(rules)} rule(s) in {config.false_positives}"))

    try:
        with urllib.request.urlopen(config.health_url, timeout=5):
            pass
    except urllib.error.HTTPError as exc:
        # HTTPError subclasses URLError, so it must be caught first: the
        # server IS running and answering — 404/401/500 at health_url is a
        # misconfiguration, not a down server, and deserves its own message
        # rather than the misleading "server is not running."
        detail = (
            f"server at {config.health_url} responded with HTTP {exc.code}; "
            "check that health_url points at a working endpoint"
        )
        results.append(("server health", False, detail))
    except (urllib.error.URLError, OSError) as exc:
        results.append(
            (
                "server health",
                False,
                f"server is not running at {config.health_url}; start it first ({exc})",
            )
        )
    else:
        results.append(("server health", True, config.health_url))

    return results


def preflight(config: Config, *, allow_port_forward: bool | None = None) -> None:
    """Verify the environment is ready to run CATS; raise PreflightError with an
    actionable message naming what's wrong and how to fix it, on the first failing
    check from `checks()` (spec, then server path, then cats binary, then
    extra_args, then rules, then server health)."""
    for _name, ok, detail in checks(config, allow_port_forward=allow_port_forward):
        if not ok:
            raise PreflightError(detail)


def _git_sha(repo_root: Path) -> str | None:
    """Best-effort `git rev-parse HEAD`; None if not a git repo or git is unavailable."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = proc.stdout.strip()
    return sha or None


_VERSION_NUMBER = re.compile(r"\d+\.\d+\.\d+")


def _cats_version() -> str | None:
    """Best-effort summary of `cats --version`; None if cats is unavailable.

    The real CATS binary prints a decorative ASCII banner before the actual
    version line, so "the first non-empty line" (naively) returns banner noise
    (`# # # # ...`) instead of a version — this was verified against the real
    binary, not assumed. Prefer a line that looks like it contains a semver
    number; fall back to the first non-empty line for --version output that
    doesn't follow that shape at all.
    """
    try:
        proc = subprocess.run(
            [_cats_executable(), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    for line in lines:
        if _VERSION_NUMBER.search(line):
            return line
    return lines[0] if lines else None


def _hook_env(config: Config, *, report_dir: Path, run_id: str, identity: Identity) -> dict[str, str]:
    return {
        "CATS_SERVER": config.server,
        "CATS_SPEC": str(config.spec),
        "CATS_RESULTS_DIR": str(config.results_dir),
        "CATS_REPORT_DIR": str(report_dir),
        "CATS_RUN_ID": run_id,
        "CATS_IDENTITY": identity.name,
    }


def _stamp_finished_at(db_path: Path, run_id: str) -> None:
    """Mark a run_meta row complete only after parse AND classify have both succeeded.

    A NULL finished_at is how a killed or interrupted run is told apart from a
    completed one — parse_report writes its run_meta row before reading the first
    report file, so this column (not the row's mere existence) is the provenance
    signal.
    """
    conn = results.open_read_write(db_path)
    try:
        # WHERE run_id makes this correct on its own terms rather than relying
        # on parse_report's "exactly one row" invariant, owned by another module.
        conn.execute(
            "UPDATE run_meta SET finished_at = ? WHERE run_id = ?",
            (datetime.now(UTC).isoformat(), run_id),
        )
        conn.commit()
    finally:
        conn.close()


def _tracked_runs(entries: list[Path]) -> set[str]:
    """The run ids whose database git tracks: it came with the repository, so it is neither counted nor deleted."""
    listings: dict = {}
    return {
        run_id
        for entry in entries
        if (run_id := results.run_id_of(entry.name)) and runfiles.tracked_file(entry, listings) is not None
    }


def _plan_prune(
    results_dir: Path, keep: int, protect: frozenset[str], now: float
) -> tuple[list[tuple[str, Path]], list[str]]:
    """The ``(run_id, database)`` pairs a prune would remove, and the ids spared as possibly in progress (#159)."""
    if keep <= 0:
        return [], []

    protected = set(protect)
    latest = results_dir / "latest.db"
    # No latest.db, not a symlink, or some other race — nothing to protect
    # from this source; caller-supplied `protect` still applies.
    with contextlib.suppress(OSError):
        protected.add(latest.readlink().name)

    try:
        # Capture the run_id alongside the path: it is needed again for the report companions, and matching once
        # keeps the two in step.
        entries = list(results_dir.iterdir())
        tracked = _tracked_runs(entries)
        candidates = [
            (run_id, p)
            for p in entries
            if p.is_file() and (run_id := results.run_id_of(p.name)) and run_id not in tracked
        ]
    except (OSError, runfiles.RunFilesError) as exc:
        logger.warning("prune_run_dbs: could not list %s, skipping: %s", results_dir, exc)
        return [], []

    # Both id forms start with YYYYMMDDTHHMMSSZ, which sorts lexicographically = chronologically; a legacy id is a
    # prefix of a universal id of the same second, so it sorts before it.
    candidates.sort(key=lambda pair: pair[0], reverse=True)

    to_delete = []
    spared = []
    for run_id, p in candidates[keep:]:
        if p.name in protected:
            continue
        if results.may_be_running(results_dir, run_id, now=now):
            spared.append(run_id)
        else:
            to_delete.append((run_id, p))
    return to_delete, spared


def spared_runs(
    results_dir: Path, keep: int, *, protect: frozenset[str] = frozenset(), now: float | None = None
) -> list[str]:
    """The run ids a prune with these arguments leaves alone only because they may be in progress (#159)."""
    return _plan_prune(results_dir, keep, protect, time.time() if now is None else now)[1]


def prune_run_dbs(
    results_dir: Path,
    keep: int,
    *,
    protect: frozenset[str] = frozenset(),
    dry_run: bool = False,
    now: float | None = None,
) -> list[Path]:
    """Delete all but the `keep` most recent per-run databases in *results_dir*.

    Candidates are direct children of *results_dir* whose name `results.run_id_of`
    recognizes, in either form (`cats-results.<run_id>.db`, or the earlier
    `cats-results-<YYYYMMDDTHHMMSSZ>.db`) — never `latest.db`, a report
    directory/file, or any other file a caller might have dropped there.
    Ordered by the run id embedded in the filename (not mtime, which drifts
    when a database is re-queried or re-classified), descending, so the
    newest `keep` survive. A legacy id sorts before a universal id of the
    same second.

    `latest.db`'s current target is always protected, even if it would
    otherwise fall outside the keep window — including when `latest.db` is a
    dangling symlink, since `readlink` still resolves the link text without
    requiring the target to exist. Anything named in `protect` is protected
    too (callers pass the run just written, which may not be `latest.db` yet
    for a contaminated run).

    Pruning never removes a run that may be in progress (#159): a candidate
    for which `results.may_be_running(results_dir, run_id, now=now)` is true
    is skipped, whole (database, sidecars and reports). *now* defaults to the
    current time.

    Each surviving database's companion report artifacts are left alone; each
    deleted one takes its raw report and HTML report (`results.companions`)
    with it (#600). Companions are keyed off the run id already parsed
    out of the database filename — never off a directory listing pattern — so
    the deletion surface stays exactly "artifacts of a run we just decided to
    drop." A companion is removed only after its database is successfully
    unlinked, so a failed unlink can never orphan the evidence.

    Returns the list of database paths removed (or, under `dry_run=True`,
    that would be removed) — callers can stat them beforehand to report bytes
    reclaimed. Never raises: an individual unlink failure is logged and
    skipped so pruning can never fail an otherwise-successful run.
    """
    to_delete, _ = _plan_prune(results_dir, keep, protect, time.time() if now is None else now)

    if dry_run:
        return [p for _, p in to_delete]

    deleted: list[Path] = []
    for run_id, db_path in to_delete:
        try:
            db_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("prune_run_dbs: failed to delete %s, continuing: %s", db_path, exc)
            continue
        deleted.append(db_path)
        for suffix in results.SIDECAR_SUFFIXES:
            sidecar = db_path.with_name(db_path.name + suffix)
            try:
                sidecar.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("prune_run_dbs: failed to delete %s, continuing: %s", sidecar, exc)
        _prune_report_companions(results_dir, run_id)

    return deleted


def _prune_report_companions(results_dir: Path, run_id: str) -> None:
    """Delete the raw report and HTML report belonging to one run id (`results.companions`).

    Never raises: pruning must not fail an otherwise-successful run.
    """
    for companion in results.companions(results_dir, run_id):
        try:
            if companion.is_dir():
                shutil.rmtree(companion)
            else:
                companion.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("prune_run_dbs: failed to delete companion %s, continuing: %s", companion, exc)


def _orphan_reports(results_dir: Path, keep: int, now: float) -> list[tuple[str, Path]]:
    """The ``(run_id, raw report directory)`` pairs ``_orphan_plan`` would remove (#160)."""
    return _orphan_plan(results_dir, keep, now)[0]


def spared_orphans(results_dir: Path, keep: int, *, now: float | None = None) -> list[str]:
    """The run ids of orphan raw reports a prune leaves alone only because they may be in progress (#160)."""
    return _orphan_plan(results_dir, keep, time.time() if now is None else now)[1]


def _orphan_plan(results_dir: Path, keep: int, now: float) -> tuple[list[tuple[str, Path]], list[str]]:
    """The orphans to remove and the beyond-window orphan ids spared as possibly running (#160).

    A run is any id, in either name form, that has a database or a real raw report directory; runs sort newest first.
    An orphan is a raw report directory whose id has no database. It qualifies when at least *keep* runs are newer and
    ``may_be_running`` is false for it (a value it cannot judge keeps the directory). A link named like a raw report
    is nobody's run and is neither counted nor listed.
    """
    if keep <= 0:
        return [], []
    try:
        entries = list(results_dir.iterdir())
        tracked = _tracked_runs(entries)
    except (OSError, runfiles.RunFilesError) as exc:
        logger.warning("prune_orphan_reports: could not list %s, skipping: %s", results_dir, exc)
        return [], []
    db_ids = {run_id for entry in entries if (run_id := results.run_id_of(entry.name))}
    raws: dict[str, Path] = {}
    for entry in entries:
        run_id = results.raw_run_id_of(entry.name)
        if run_id is None:
            continue
        try:
            is_real_dir = stat.S_ISDIR(entry.lstat().st_mode)
        except OSError:
            continue
        if not is_real_dir:
            continue
        try:
            if results.tracked_in(entry) is None:  # one that came with the repository is neither counted nor deleted
                raws[run_id] = entry
        except (results.ResultsError, runfiles.RunFilesError) as exc:
            logger.warning("prune_orphan_reports: could not check %s, skipping: %s", entry, exc)
            return [], []
    # Both id forms sort chronologically by their leading timestamp (see ``_plan_prune``).
    runs = sorted((db_ids | raws.keys()) - tracked, reverse=True)
    found: list[tuple[str, Path]] = []
    spared: list[str] = []
    for rank, run_id in enumerate(runs):
        if rank < keep or run_id in db_ids or run_id not in raws:
            continue
        try:
            if results.may_be_running(results_dir, run_id, now=now, also=results.companions(results_dir, run_id)):
                spared.append(run_id)
                continue
        except results.ResultsError:
            continue
        found.append((run_id, raws[run_id]))
    return found, spared


def _stale_markers(results_dir: Path, now: float) -> list[Path]:
    """The markers of runs with neither a database nor a raw report, once such a run may not be running (#160).

    A run killed before it wrote either leaves only ``cats-results.<id>.running``. Only a regular file is listed, and
    ``results.may_be_running`` (the marker and the run's companions count) must say no.
    """
    try:
        entries = list(results_dir.iterdir())
    except OSError as exc:
        logger.warning("prune_orphan_reports: could not list %s, skipping markers: %s", results_dir, exc)
        return []
    known = {
        run_id for entry in entries if (run_id := results.run_id_of(entry.name) or results.raw_run_id_of(entry.name))
    }
    stale: list[Path] = []
    for entry in entries:
        key, run_id = runfiles.key_of(entry.name)
        if key != results.MARKER_KEY or run_id is None or run_id in known:
            continue
        try:
            if not stat.S_ISREG(entry.lstat().st_mode):
                continue
            if results.may_be_running(results_dir, run_id, now=now, also=results.companions(results_dir, run_id)):
                continue
        except (OSError, results.ResultsError):
            continue
        stale.append(entry)
    return stale


def prune_orphan_reports(
    results_dir: Path, keep: int, *, now: float | None = None, dry_run: bool = False
) -> list[Path]:
    """Remove the raw reports of runs that have no database once *keep* newer runs exist (#160).

    A crashed run, a ``--skip-parse`` run and a run that failed before parse leave a raw report and no database, so
    ``prune_run_dbs`` never reaches it. See ``_orphan_plan`` for the rule. An orphan never takes a database's place
    in the window, so no database is pruned earlier than it was. A run that may be in progress
    (``results.may_be_running``) keeps its report. The HTML report and marker of the run go with the directory.
    The same pass removes a marker whose run has neither a database nor a raw report, once that run may not be running.

    Nothing is followed through a link: the directory is checked with ``lstat`` before ``shutil.rmtree`` and a link
    among the companions is left alone. Returns the report directories removed (or, under *dry_run*, that would be);
    never raises. *keep* <= 0 disables it.
    """
    moment = time.time() if now is None else now
    to_delete = _orphan_reports(results_dir, keep, moment)
    if dry_run:
        return [raw for _, raw in to_delete]
    removed: list[Path] = []
    for run_id, raw in to_delete:
        try:
            if not stat.S_ISDIR(raw.lstat().st_mode):
                continue
            shutil.rmtree(raw)
        except OSError as exc:
            logger.warning("prune_orphan_reports: failed to delete %s, continuing: %s", raw, exc)
            continue
        removed.append(raw)
        for companion in results.companions(results_dir, run_id):
            try:
                if stat.S_ISREG(companion.lstat().st_mode):
                    companion.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("prune_orphan_reports: failed to delete %s, continuing: %s", companion, exc)
    if keep > 0:
        for marker in _stale_markers(results_dir, moment):
            try:
                marker.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("prune_orphan_reports: failed to delete %s, continuing: %s", marker, exc)
    return removed


def _leftover_candidates(entries: list[Path]) -> list[Path]:
    """The names ``prune_leftovers`` may remove: sidecars without a database, HTML reports without a run behind them.

    A run with an in-progress marker beside it (either name form) contributes nothing, however old its files look.
    """
    names = {entry.name for entry in entries}
    kept_ids = {run_id for name in names if (run_id := results.run_id_of(name) or results.raw_run_id_of(name))}
    found: list[Path] = []
    for entry in entries:
        name = entry.name
        if suffix := next((s for s in results.SIDECAR_SUFFIXES if name.endswith(s)), None):
            db_name = name.removesuffix(suffix)
            sidecar_id = results.run_id_of(db_name)
            if sidecar_id is not None and db_name not in names and results.marker_name(sidecar_id) not in names:
                found.append(entry)
            continue
        key, run_id = runfiles.key_of(name)
        html_id = run_id if key == results.REPORT_KEY and run_id is not None else results.legacy_html_run_id_of(name)
        if html_id is not None and html_id not in kept_ids and results.marker_name(html_id) not in names:
            found.append(entry)
    return found


def prune_leftovers(results_dir: Path, *, now: float | None = None, dry_run: bool = False) -> list[Path]:
    """Remove the files a prune killed midway leaves behind, once they are ``runfiles.KEEP_SECONDS`` old (#182).

    Two kinds: a sidecar (``results.SIDECAR_SUFFIXES``) whose database does not exist, and an HTML report
    whose run has neither a database nor a raw report directory. A sidecar beside an existing database is never
    touched, and neither is any file of a run that has an in-progress marker (``results.may_be_running`` looks for the
    same names), so a live run is never touched. Only a regular file is removed (checked with ``lstat``), never a link
    or a directory. Each removal is logged. Returns the files removed (or, under *dry_run*, that would be); never
    raises, and a second call finds nothing.
    """
    moment = time.time() if now is None else now
    try:
        entries = list(results_dir.iterdir())
    except OSError as exc:
        logger.warning("prune_leftovers: could not list %s, skipping: %s", results_dir, exc)
        return []
    found: list[Path] = []
    for entry in sorted(_leftover_candidates(entries)):
        try:
            info = entry.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and moment - info.st_mtime >= runfiles.KEEP_SECONDS:
            found.append(entry)
    if dry_run:
        return found
    removed: list[Path] = []
    for entry in found:
        try:
            entry.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("prune_leftovers: failed to delete %s, continuing: %s", entry, exc)
            continue
        logger.info("prune_leftovers: removed %s", entry)
        removed.append(entry)
    return removed


def _size_or_zero(path: Path) -> int:
    """The size of *path*, or 0 when another prune removed it first."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _validity_stats(db_path: Path) -> tuple[int, int, int]:
    """Return (connection_errors, unauthenticated, total_tests) for a parsed database.

    Schema per catslib/schema.sql: responses.response_code carries CATS's
    pseudo-codes for transport failures (953/999); tests is one row per fuzz test.

    `unauthenticated` counts the 401s CATS did not expect (result error or warn)
    that no false-positive rule explains. Several fuzzers (BypassAuthentication,
    EncodedAuthenticationHeaders) provoke 401s deliberately, and CATS records
    those as success, which classification never looks at; counting them would
    put a healthy run over any useful threshold.

    shortcut: after a lost token, a test that expects any 4XX passes on the 401
    and is not counted, so a loss late in a run, or in a run of only such tests,
    can stay under the threshold; revisit if a lost token goes unnoticed.
    """
    conn = results.open_read_write(db_path)
    try:
        placeholders = ", ".join("?" for _ in CONNECTION_ERROR_CODES)
        connection_errors = conn.execute(
            f"SELECT COUNT(*) FROM responses WHERE response_code IN ({placeholders})",
            CONNECTION_ERROR_CODES,
        ).fetchone()[0]
        unauthenticated = conn.execute(
            "SELECT COUNT(*) FROM tests t JOIN responses r ON r.test_id = t.id "
            "JOIN result_types rt ON rt.id = t.result_type_id "
            "WHERE r.response_code = 401 AND t.is_false_positive = 0 AND rt.name != 'success'"
        ).fetchone()[0]
        total_tests = conn.execute("SELECT COUNT(*) FROM tests").fetchone()[0]
        return connection_errors, unauthenticated, total_tests
    finally:
        conn.close()


LOCK_NAME = "cats-run.lock"


def _hold_run_lock(scratch: Path) -> int | None:
    """Take an exclusive ``flock`` on ``scratch/cats-run.lock``; return its descriptor, held until closed (#164).

    The descriptor is inheritable so CATS holds the lock too. The kernel drops the lock when the last holder dies,
    even by SIGKILL, which is what tells the next run's sweep that this run is gone. Returns ``None`` (after a warning
    naming the path) when ``fcntl`` is unavailable or the lock cannot be taken, including when another process already
    holds it (taken without blocking, so a stuck holder cannot hang the run); the run then goes on unlocked and the
    sweep falls back to its age rule. A lock file this call created is removed again when the lock fails, so the next
    sweep finds no lock to ask and does not read an unlocked file as a dead run; a file already there is left alone.
    """
    path = scratch / LOCK_NAME
    if fcntl is None:
        logger.warning("no liveness lock at %s: fcntl is unavailable", path)
        return None
    fd: int | None = None
    created = False
    try:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            created = True
        except FileExistsError:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        os.set_inheritable(fd, True)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        logger.warning("no liveness lock at %s: %s", path, exc)
        if fd is not None:
            os.close(fd)
        if created:
            # An unlocked file this run made would read as "dead" to the next sweep and take its fresh headers file
            # with it; without the file the sweep asks the age rule. A file that was already there is not ours.
            with contextlib.suppress(OSError):
                path.unlink()
        return None
    return fd


def _run_is_dead(scratch: Path) -> bool | None:
    """Whether the run owning *scratch* is gone: ``True`` when its lock can be taken (and is released again at once).

    ``False`` when a live process holds it; ``None`` when there is no lock to ask (no ``fcntl``, no file, a link or a
    non-regular file, or any other failure).
    """
    if fcntl is None:
        return None
    path = scratch / LOCK_NAME
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    except OSError:
        return None
    finally:
        os.close(fd)


def sweep_stale_headers(run: runfiles.Run, results_dir: Path, *, now: float | None = None) -> list[Path]:
    """Remove the ``cats-headers*`` files, which carry a token, that earlier runs of this target left in their scratch.

    A run whose liveness lock can be taken is dead and its files are removed at once; one whose lock is held is
    spared, however old the file, for as long as any process holds the lock (no 24-hour cap applies then). A run
    without a usable lock file falls back to ``results.may_be_running`` (the 24-hour rule). Matches names itself,
    never recurses and never follows a link. Returns what it removed and never raises: a failure is logged with the
    path (never the content) and skipped.
    """
    moment = time.time() if now is None else now
    try:
        siblings = runfiles.sibling_scratch(run, "run")
    except (OSError, runfiles.RunFilesError) as exc:
        logger.warning("stale headers sweep: could not list earlier runs, skipping: %s", exc)
        return []
    removed: list[Path] = []
    for run_id, directory in siblings:
        try:
            names = sorted(os.listdir(directory))
        except OSError as exc:
            logger.warning("stale headers sweep: could not list %s, skipping: %s", directory, exc)
            continue
        dead: bool | None = None
        asked = False
        for name in names:
            if not name.startswith("cats-headers"):
                continue
            path = directory / name
            try:
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    continue
                if not asked:
                    dead, asked = _run_is_dead(directory), True
                if dead is False:
                    continue
                if dead is None and results.may_be_running(results_dir, run_id, now=moment, also=[path]):
                    continue
                path.unlink(missing_ok=True)
            except (OSError, results.ResultsError) as exc:
                logger.warning("stale headers sweep: kept %s: %s", path, exc)
                continue
            removed.append(path)
    return removed


def execute(
    config: Config,
    *,
    identity_name: str | None = None,
    path_filter: str | None = None,
    rate: int | None = None,
    blackbox: bool = False,
    skip_seed: bool = False,
    skip_parse: bool = False,
    allow_port_forward: bool = False,
    no_prune: bool = False,
) -> RunResult:
    """Run one full CATS campaign: preflight, hooks, fuzz, parse, classify.

    `post_run` runs after the pipeline completes (after parse and classify
    when they ran; also under `--skip-parse`, when they did not) — a
    half-written database gives the hook no way to tell "complete" from
    "interrupted," so it's better not to run it at all than to hand it that
    ambiguity. Its own failure is a warning, not a fatal error, because by the
    time it runs the database is already written. On any failure before that
    point, `report_dir` (the raw CATS report) is deliberately left in place —
    it's the evidence needed to debug why parsing or classification failed.

    Pruning of old per-run databases (`prune_run_dbs`) and of the raw reports
    of runs without a database (`prune_orphan_reports`) runs last, after the
    post_run hook and raw-report cleanup, and only for a run that is itself
    trustworthy — see the guard at the call site below for the exact
    conditions. `no_prune=True` (CLI: `run --no-prune`) skips both for this
    invocation without touching `config.keep_runs`. The stale headers sweep
    at the start is not behind that gate.
    """
    started_at = datetime.now(UTC)
    preflight(config, allow_port_forward=allow_port_forward or config.allow_port_forward)
    # An unknown identity is refused before a run is opened or a directory created.
    identity = config.identity(identity_name)

    # The resolver's run gives the id that names every file of this campaign; opened only after preflight, so a
    # campaign that cannot start leaves no run behind.
    run = runfiles.open_run(
        config.repo_root, skill="test-api-fuzzing:run", script=Path(__file__).resolve().parent.parent / "cats_tool.py"
    )
    run_id = run.run_id
    config.results_dir.mkdir(parents=True, exist_ok=True)
    for swept in sweep_stale_headers(run, config.results_dir):
        logger.info("removed stale headers file %s", swept)

    # The run is in progress until this function returns, not until it stamps finished_at: validity stats, fixture
    # gate 2, point_latest and the post_run hook all follow the stamp. The marker tells every pruner so (#159); a
    # killed run leaves it behind, and the orphan cleanup removes it once the run ages out.
    marker = results.mark_running(config.results_dir, run_id)
    try:
        return _execute_marked(
            config,
            run=run,
            identity=identity,
            started_at=started_at,
            path_filter=path_filter,
            rate=rate,
            blackbox=blackbox,
            skip_seed=skip_seed,
            skip_parse=skip_parse,
            no_prune=no_prune,
        )
    finally:
        # A marker that cannot be removed ages out like any leftover; it must not mask the run's own outcome.
        with contextlib.suppress(OSError):
            marker.unlink(missing_ok=True)


def _execute_marked(
    config: Config,
    *,
    run: runfiles.Run,
    identity: Identity,
    started_at: datetime,
    path_filter: str | None,
    rate: int | None,
    blackbox: bool,
    skip_seed: bool,
    skip_parse: bool,
    no_prune: bool,
) -> RunResult:
    """The body of ``execute`` from the first hook on, run while the in-progress marker is held."""
    run_id = run.run_id
    db_path = runfiles.sealed_path(run, results.DB_KEY)
    report_dir = runfiles.sealed_path(run, results.RAW_KEY)
    hook_env = _hook_env(config, report_dir=report_dir, run_id=run_id, identity=identity)

    # pre_run before seed, not after (#595). pre_run is where a repo resets
    # whatever a previous campaign left behind — cleared rate-limit keys, most
    # obviously — and seeding is itself a burst of API calls, so running it
    # against state the previous campaign exhausted is the wrong way round. A
    # seed is a few dozen requests; whatever budget it consumes after the reset
    # is negligible next to the campaign that follows.
    if config.hooks.pre_run:
        run_hook("pre_run", config.hooks.pre_run, config.repo_root, hook_env)
    if config.hooks.seed and not skip_seed:
        run_hook("seed", config.hooks.seed, config.repo_root, hook_env)

    parse_stats: ParseStats | None = None
    classify_result: ClassifyResult | None = None
    connection_errors: int | None = None
    unauthenticated: int | None = None
    total_tests: int | None = None
    headers_file: Path | None = None
    lock_fd: int | None = None
    fixtures: list[Fixture] = []
    try:
        token = resolve_token(identity, config.repo_root, hook_env)

        # Fixture gate #1, after seeding and before a single fuzz request: if the
        # fixtures are already gone there is no point running a campaign whose
        # every nested path would 404. Fails the run rather than warning —
        # a campaign against absent fixtures produces confident, worthless
        # findings, which is strictly worse than no campaign.
        if config.cats.fixtures is not None:
            fixtures = load_fixtures(config.cats.fixtures)
            missing = check_fixtures(
                fixtures,
                config.server,
                config.auth_header,
                config.auth_template.format(token=token),
            )
            if missing:
                raise FixtureError(
                    f"{len(missing)} of {len(fixtures)} seeded fixture(s) are missing "
                    "BEFORE fuzzing started, so the campaign would have run against "
                    "resources that do not exist:",
                    *describe_dead_fixtures(missing),
                )
            logger.info("fixture preflight: %d fixture(s) verified present", len(fixtures))

        scratch = runfiles.scratch(run, "run")
        lock_fd = _hold_run_lock(scratch)
        headers_file = write_headers_file(
            scratch,
            config.auth_header,
            config.auth_template.format(token=token),
            config.cats.headers,
        )
        argv = build_cats_argv(
            config,
            headers_file=headers_file,
            report_dir=report_dir,
            path_filter=path_filter,
            rate=rate,
            blackbox=blackbox,
        )
        logger.info("running: %s", redact(" ".join(argv), token))
        # CATS drops stray files (replay.env.example) into its working directory: keep them in the run's scratch.
        proc = subprocess.run(argv, cwd=str(scratch), check=False, pass_fds=() if lock_fd is None else (lock_fd,))
        cats_exit_code = proc.returncode

        if not skip_parse:
            run_meta = {
                "run_id": run_id,
                "started_at": started_at.isoformat(),
                "finished_at": None,
                "identity": identity.name,
                "spec_path": str(config.spec),
                "spec_sha256": hashlib.sha256(config.spec.read_bytes()).hexdigest(),
                "rules_sha256": hashlib.sha256(config.false_positives.read_bytes()).hexdigest(),
                "git_sha": _git_sha(config.repo_root),
                "cats_version": _cats_version(),
                "cats_args": redact(" ".join(argv), token),
                "server": config.server,
                "tool_version": TOOL_VERSION,
            }
            # The configured auth header is a credential by construction, so
            # add it to the names whose value is digested rather than stored
            # (#606). DEFAULT_SECRET_HEADERS already covers the usual suspects;
            # this catches a repo that authenticates with, say, X-Api-Key.
            parse_stats = parse_report(
                report_dir,
                db_path,
                run_meta,
                secret_headers=DEFAULT_SECRET_HEADERS | {config.auth_header.lower()},
            )
            classify_result = classify_db(
                db_path, load_rules(config.false_positives), allow_5xx=config.allow_suppressing_5xx
            )
            # Only reached once both parse and classify have returned successfully.
            _stamp_finished_at(db_path, run_id)
            connection_errors, unauthenticated, total_tests = _validity_stats(db_path)
    finally:
        if headers_file is not None:
            headers_file.unlink(missing_ok=True)
        if lock_fd is not None:
            os.close(lock_fd)

    # Fixture gate #2: did the fixtures survive the campaign? Deliberately uses a
    # FRESH token rather than the campaign's, so a fixture reported gone means
    # "the resource is gone" and not "the token that could see it expired" —
    # otherwise this gate would double-report whatever the credential gate
    # already covers. A token failure here is a warning, not a verdict: it
    # leaves dead_fixtures empty rather than inventing fixture deaths.
    dead_fixtures: list[tuple[Fixture, str]] = []
    if fixtures:
        try:
            verify_token = resolve_token(identity, config.repo_root, hook_env)
        except HookError as exc:
            logger.warning("could not mint a fresh token for the post-run fixture check, skipping it: %s", exc)
        else:
            dead_fixtures = check_fixtures(
                fixtures,
                config.server,
                config.auth_header,
                config.auth_template.format(token=verify_token),
            )
            if dead_fixtures:
                logger.error(
                    "%d of %d fixture(s) did not survive the campaign",
                    len(dead_fixtures),
                    len(fixtures),
                )
            else:
                logger.info("fixture integrity: all %d fixture(s) survived", len(fixtures))

    # Build the result up front so the validity gates live in exactly one place
    # (RunResult.contamination_reasons) rather than being restated here.
    result = RunResult(
        run_id=run_id,
        db_path=db_path,
        report_dir=report_dir,
        cats_exit_code=cats_exit_code,
        parse_stats=parse_stats,
        classify_result=classify_result,
        connection_errors=connection_errors,
        unauthenticated=unauthenticated,
        total_tests=total_tests,
        max_connection_error_pct=config.max_connection_error_pct,
        max_unauthenticated_pct=config.max_unauthenticated_pct,
        dead_fixtures=dead_fixtures,
    )
    contaminated = result.contaminated

    # A contaminated run's per-rule and per-path conclusions are meaningless (most
    # requests either never reached the API or never carried a credential), so it
    # must never become latest.db — a caller querying "the latest run" would
    # otherwise silently draw conclusions from a run that was never actually valid.
    # The --skip-parse path has no stats available (parse_stats is None) and keeps
    # its prior unconditional behavior.
    if db_path.exists() and parse_stats is not None and not contaminated:
        results.point_latest(config.results_dir, db_path)

    if config.hooks.post_run:
        post_env = {**hook_env, "CATS_DB": str(db_path), "CATS_EXIT_CODE": str(cats_exit_code)}
        try:
            run_hook("post_run", config.hooks.post_run, config.repo_root, post_env)
        except HookError as exc:
            # The database is already written by this point; a broken post_run hook
            # (notifications, cleanup, etc.) must not make an otherwise-successful
            # run look like a failure.
            logger.warning("post_run hook failed, continuing: %s", exc)

    if not config.retain_raw_report and parse_stats is not None:
        shutil.rmtree(report_dir, ignore_errors=True)

    # Same trustworthiness gate as the latest.db update above, plus the
    # pruning-specific opt-outs: a failed, skipped-parse, or contaminated run
    # must never delete history that might be the only evidence of what went
    # wrong. keep_runs == 0 means pruning is disabled entirely.
    if db_path.exists() and parse_stats is not None and not contaminated and config.keep_runs > 0 and not no_prune:
        protect = frozenset({db_path.name})
        # Stat candidate sizes before the real deletion — once prune_run_dbs
        # unlinks a file there is nothing left to stat, so this is the only
        # point at which "bytes reclaimed" can be computed for the caller.
        # One clock for both passes, so they agree on which runs are old enough; the bytes are those of the runs the
        # real pass removed.
        now = time.time()
        planned = prune_run_dbs(config.results_dir, config.keep_runs, protect=protect, dry_run=True, now=now)
        sizes = {p: _size_or_zero(p) for p in planned}
        result.pruned = prune_run_dbs(config.results_dir, config.keep_runs, protect=protect, now=now)
        result.pruned_bytes = sum(sizes.get(p, 0) for p in result.pruned)
        result.pruned_reports = prune_orphan_reports(config.results_dir, config.keep_runs, now=now)
        prune_leftovers(config.results_dir, now=now)

    return result
