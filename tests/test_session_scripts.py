# tests/test_session_scripts.py
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path

from repobuilder import moved_submodule, QUIET_GIT

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "session"
SCRIPTS = [
    PLUGIN / "scripts" / "repo-state.sh",
    PLUGIN / "scripts" / "handoff-hint.sh",
    PLUGIN / "scripts" / "apply-title.sh",
    PLUGIN / "scripts" / "idle-handoff.sh",
]
PRIVATE = re.compile(r"efitz|eric|tmi|/Users|_lib|\.claude/skills", re.IGNORECASE)


def _ids(paths):
    return [p.name for p in paths]


class TestSessionScripts(unittest.TestCase):
    def test_exist(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                self.assertTrue(script.is_file(), f"{script} does not exist")

    def test_executable(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                self.assertTrue(script.stat().st_mode & stat.S_IXUSR, f"{script} is not executable")

    def test_syntax(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, f"bash -n failed:\n{result.stderr}")

    def test_self_test_passes_and_leaves_cwd_clean(self):
        for script in SCRIPTS:
            with (
                self.subTest(script=script.name),
                tempfile.TemporaryDirectory() as tmp,
                tempfile.TemporaryDirectory() as home,
            ):
                result = subprocess.run(
                    ["bash", str(script), "--self-test"],
                    cwd=tmp,
                    env={**os.environ, "XDG_STATE_HOME": home},
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    f"self-test failed:\nstdout: {result.stdout}\nstderr: {result.stderr}",
                )
                self.assertEqual(os.listdir(tmp), [], "self-test left files in its cwd")
                scratch = Path(home) / "session-plugin" / "scratch"
                self.assertEqual(os.listdir(scratch) if scratch.exists() else [], [], "self-test left scratch")

    @staticmethod
    def _state_scratch_text(script):
        lines = script.read_text(encoding="utf-8").splitlines()
        start = lines.index("state_scratch() {")
        end = lines.index("}", start)
        return "\n".join(lines[start : end + 1])

    def test_state_scratch_is_identical_in_every_script(self):
        texts = {s.name: self._state_scratch_text(s) for s in SCRIPTS}
        self.assertEqual(len(set(texts.values())), 1, texts)

    def test_no_script_names_a_temp_directory(self):
        for script in SCRIPTS:
            text = script.read_text(encoding="utf-8")
            for word in ("mktemp", "TMPDIR", "/tmp"):
                with self.subTest(script=script.name, word=word):
                    self.assertNotIn(word, text)

    def test_self_test_fails_when_the_state_home_is_unusable(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name), tempfile.TemporaryDirectory() as d:
                blocker = Path(d) / "file"
                blocker.write_text("x")
                result = subprocess.run(
                    ["bash", str(script), "--self-test"],
                    cwd=d,
                    env={**os.environ, "XDG_STATE_HOME": str(blocker)},
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(os.listdir(d), ["file"])

    def test_self_test_passes_when_the_state_home_is_inside_a_repository(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name), tempfile.TemporaryDirectory() as d:
                repo = Path(d).resolve()
                subprocess.run(["git", "init", "-q", str(repo)], check=True)
                home = repo / "home"
                home.mkdir()
                result = subprocess.run(
                    ["bash", str(script), "--self-test"],
                    cwd=d,
                    env={**os.environ, "XDG_STATE_HOME": str(home)},
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                self.assertEqual(result.returncode, 0, f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def _call_state_scratch(self, body, *, cwd, **env):
        """Run ``body`` in bash with state_scratch defined as in handoff-hint.sh; returns the CompletedProcess."""
        text = self._state_scratch_text(PLUGIN / "scripts" / "handoff-hint.sh")
        return subprocess.run(
            ["bash", "-c", f"{text}\n{body}"],
            cwd=cwd,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_a_second_call_with_one_name_replaces_the_first_directory(self):
        with tempfile.TemporaryDirectory() as home:
            body = 'a=$(state_scratch n) && : >"$a/f" && b=$(state_scratch n) && echo "$a" "$b" && ls "$b"'
            result = self._call_state_scratch(body, cwd=home, XDG_STATE_HOME=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            first, second = result.stdout.split()[:2]
            self.assertEqual(first, second)
            self.assertEqual(result.stdout.split()[2:], [])  # the file the first call's directory held is gone

    def test_the_sweep_keeps_other_state_and_never_follows_a_link(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as outside:
            plugin = Path(home) / "session-plugin"
            scratch = plugin / "scratch"
            scratch.mkdir(parents=True)
            (plugin / "idle").mkdir()
            (plugin / "idle" / "sid").write_text("state")
            (Path(outside) / "keep").write_text("precious")
            link = scratch / "old-link.1"
            link.symlink_to(outside)
            past = time.time() - 2 * 86400
            os.utime(link, (past, past), follow_symlinks=False)
            result = self._call_state_scratch("state_scratch n", cwd=home, XDG_STATE_HOME=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(link.is_symlink())
            self.assertEqual((Path(outside) / "keep").read_text(), "precious")
            self.assertEqual((plugin / "idle" / "sid").read_text(), "state")

    def test_a_symlinked_scratch_base_is_refused_and_its_target_untouched(self):
        for level in ("scratch", "session-plugin"):
            with (
                self.subTest(level=level),
                tempfile.TemporaryDirectory() as home,
                tempfile.TemporaryDirectory() as outside,
            ):
                target = Path(outside) / "target"
                (target / "scratch").mkdir(parents=True)
                os.chmod(target, 0o755)
                os.chmod(target / "scratch", 0o755)
                plugin = Path(home) / "session-plugin"
                if level == "scratch":
                    plugin.mkdir()
                    (plugin / "scratch").symlink_to(target / "scratch")
                else:
                    plugin.symlink_to(target)
                result = self._call_state_scratch("state_scratch n", cwd=home, XDG_STATE_HOME=home)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertEqual((target / "scratch").stat().st_mode & 0o777, 0o755)
                self.assertEqual(os.listdir(target / "scratch"), [])

    def test_a_relative_state_home_is_ignored(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            result = self._call_state_scratch("state_scratch n", cwd=cwd, XDG_STATE_HOME="rel/state", HOME=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            made = Path(result.stdout.strip())
            self.assertTrue(made.is_dir())
            self.assertEqual(made.parent, Path(home).resolve() / ".local" / "state" / "session-plugin" / "scratch")
            self.assertEqual(os.listdir(cwd), [])

    def test_state_scratch_sweeps_only_old_leftovers(self):
        script = PLUGIN / "scripts" / "handoff-hint.sh"
        with tempfile.TemporaryDirectory() as home:
            scratch = Path(home) / "session-plugin" / "scratch"
            scratch.mkdir(parents=True)
            old, new = scratch / "old.1", scratch / "new.1"
            old.mkdir()
            new.mkdir()
            past = time.time() - 2 * 86400
            os.utime(old, (past, past))
            result = subprocess.run(
                ["bash", str(script), "--self-test"],
                env={**os.environ, "XDG_STATE_HOME": home},
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())

    def _repo_with_checks(self, root, body):
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / ".local").mkdir()
        checks = root / ".local" / "state-checks.sh"
        checks.write_text(body)
        return root

    def _repo_state(self, repo, home, **extra):
        env = {**os.environ, "XDG_STATE_HOME": str(home), "REPO_STATE_GH": "gh-absent", **extra}
        return subprocess.run(
            ["bash", str(PLUGIN / "scripts" / "repo-state.sh")],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_state_checks_survive_an_unusable_state_home(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo_with_checks(Path(d) / "repo", "echo hi\n")
            blocker = Path(d) / "file"
            blocker.write_text("x")
            result = self._repo_state(repo, blocker)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("== state-checks", result.stdout)
            self.assertIn("STATE-CHECKS: FAILED (state directory)", result.stdout)

    def test_a_timeout_that_is_not_a_positive_whole_number_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo_with_checks(Path(d) / "repo", "echo hi\n")
            for value in ("0", "1.5", "soon"):
                with self.subTest(value=value):
                    result = self._repo_state(repo, Path(d) / "home", REPO_STATE_TIMEOUT=value)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertIn("REPO_STATE_TIMEOUT", result.stderr)

    def test_state_checks_that_came_with_the_repository_are_not_run(self):
        for how in (
            "tracked",
            "a link to a tracked script",
            "a link to a tracked directory",
            "a tracked link",
            "git cannot say",
            "a moved submodule",
            "a moved, then removed submodule",
            "a moved, returned, then removed submodule",
            "a live submodule",
        ):
            with self.subTest(how=how), tempfile.TemporaryDirectory() as d:
                repo = self._repo_with_checks(Path(d) / "repo", "echo RAN >&2\ntouch ran\n")
                local = repo / ".local"
                if how == "a link to a tracked script":
                    (local / "state-checks.sh").rename(repo / "shipped.sh")
                    (local / "state-checks.sh").symlink_to(repo / "shipped.sh")
                    add = "shipped.sh"
                elif how == "a link to a tracked directory":
                    local.rename(repo / "shipped")
                    local.symlink_to(repo / "shipped")
                    add = "shipped"
                elif how == "a tracked link":  # to a place no index lists
                    local.rename(repo.with_name("elsewhere"))
                    local.symlink_to("../elsewhere")
                    add = ".local"
                else:
                    add = ".local/state-checks.sh"
                left = {
                    "a moved submodule": None,
                    "a moved, then removed submodule": "removed",
                    "a moved, returned, then removed submodule": "returned and removed",
                    "a live submodule": "live",
                }
                if how in left:
                    moved_submodule(repo, left[how])
                else:
                    subprocess.run(["git", "-C", str(repo), "add", "-f", add], check=True)
                if how == "git cannot say":
                    (repo / ".git" / "index").write_bytes(b"not an index")
                result = self._repo_state(repo, Path(d) / "home")
                self.assertEqual(result.returncode, 0, result.stderr)
                unsure = how == "git cannot say" or left.get(how, "live") != "live"
                reason = "git cannot say whether" if unsure else "git tracks"
                self.assertRegex(result.stdout, rf"STATE-CHECKS: FAILED \({reason} .*; not run\)")
                self.assertFalse((repo / "ran").exists())

    def test_state_checks_run_in_a_linked_worktree_that_lies_under_a_directory_called_local(self):
        with tempfile.TemporaryDirectory() as d:
            main, wt = Path(d) / "main", Path(d) / ".local" / "src" / "wt"
            git = ["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
            subprocess.run(["git", "init", "-q", str(main)], check=True)
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
            subprocess.run([*git, "worktree", "add", "-q", str(wt)], check=True)
            (wt / ".local").mkdir()
            (wt / ".local" / "state-checks.sh").write_text("echo RAN\n")
            result = self._repo_state(wt, Path(d) / "home")
            self.assertIn("STATE-CHECKS: exit 0", result.stdout, result.stderr)

    def test_state_checks_leave_no_scratch_behind(self):
        cases = [
            ("echo hi\n", {}, "STATE-CHECKS: exit 0"),
            ("echo bad\nexit 3\n", {}, "STATE-CHECKS: FAILED (exit 3)"),
            ("sleep 30\n", {"REPO_STATE_TIMEOUT": "1"}, "STATE-CHECKS: TIMEOUT"),
        ]
        for body, extra, want in cases:
            with self.subTest(want=want), tempfile.TemporaryDirectory() as d:
                repo = self._repo_with_checks(Path(d) / "repo", body)
                home = Path(d) / "home"
                home.mkdir()
                result = self._repo_state(repo, home, **extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(want, result.stdout)
                scratch = home / "session-plugin" / "scratch"
                self.assertEqual(os.listdir(scratch), [])

    def test_a_worktree_with_its_own_local_and_no_script_is_not_configured(self):
        with tempfile.TemporaryDirectory() as d:
            env = {
                **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                **QUIET_GIT,
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.com",
            }
            main = self._repo_with_checks(Path(d) / "main", "echo from-main\n")
            subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "i"], check=True, env=env)
            wt = Path(d) / "wt"
            subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(wt)], check=True, env=env)
            (wt / ".local").mkdir()
            home = Path(d) / "home"
            home.mkdir()
            result = self._repo_state(wt, home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("STATE-CHECKS: not configured", result.stdout)
            self.assertNotIn("from-main", result.stdout)

    def test_hint_names_plugin_qualified_skill(self):
        text = (PLUGIN / "scripts" / "handoff-hint.sh").read_text(encoding="utf-8")
        self.assertIn("/session:go", text)
        self.assertNotIn("/usr/bin/python3", text)

    def test_repo_state_uses_path_python(self):
        text = (PLUGIN / "scripts" / "repo-state.sh").read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/python3", text)


class TestSessionHooks(unittest.TestCase):
    def test_hooks_json_points_at_existing_script(self):
        data = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        idle = "scripts/idle-handoff.sh"
        # event -> (matcher, [(script, args)])
        expected = {
            "SessionStart": ("startup|resume", [("scripts/handoff-hint.sh", "")]),
            "UserPromptSubmit": (
                None,
                [
                    ("scripts/apply-title.sh", ""),
                    (idle, "cancel --harness claude"),
                    (idle, "cancel --harness codex"),
                ],
            ),
            "Stop": (None, [(idle, "arm --harness claude"), (idle, "arm --harness codex")]),
            "SessionEnd": (None, [(idle, "end --harness claude"), (idle, "end --harness codex")]),
        }
        self.assertEqual(set(data["hooks"]), set(expected))
        for event, (matcher, scripts) in expected.items():
            entries = data["hooks"][event]
            self.assertEqual(len(entries), 1, event)
            if matcher is None:
                self.assertIn(entries[0].get("matcher", ""), ("", None), event)
            else:
                self.assertEqual(entries[0]["matcher"], matcher, event)
            hooks = entries[0]["hooks"]
            self.assertEqual(len(hooks), len(scripts), event)
            for hook, (script, args) in zip(hooks, scripts, strict=True):
                command = hook["command"]
                match = re.fullmatch(r"bash \"\$\{CLAUDE_PLUGIN_ROOT\}/(\S+?)\"(?: (.*))?", command)
                self.assertIsNotNone(match, f"no ${{CLAUDE_PLUGIN_ROOT}} script in {command!r}")
                self.assertEqual(match.group(1), script, event)
                self.assertEqual(match.group(2) or "", args, event)
                self.assertEqual(hook.get("shell"), "bash", event)
                self.assertTrue((PLUGIN / match.group(1)).is_file(), f"hook script {match.group(1)} missing")
                if event == "UserPromptSubmit":
                    self.assertLessEqual(hook["timeout"], 10)
        claude_stop, codex_stop = data["hooks"]["Stop"][0]["hooks"]
        self.assertIs(claude_stop["asyncRewake"], True)
        self.assertEqual(claude_stop["timeout"], 3300)
        self.assertIs(codex_stop["async"], True)
        self.assertEqual(codex_stop["timeout"], 3000)
        self.assertNotIn("asyncRewake", codex_stop)
        for hook in data["hooks"]["SessionEnd"][0]["hooks"]:
            self.assertEqual(hook["timeout"], 3)


class TestSessionSkills(unittest.TestCase):
    def test_waiting_heading_in_sync(self):
        handoff = (PLUGIN / "skills" / "handoff" / "SKILL.md").read_text(encoding="utf-8")
        cont = (PLUGIN / "skills" / "go" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("WAITING ON USER:", handoff)
        self.assertIn("Waiting on the user", cont)
        self.assertIn("WAITING ON USER:", cont)
        self.assertIn("WAITING ON ERIC:", cont)  # legacy heading still accepted
        self.assertNotIn("WAITING ON ERIC:", handoff)

    def test_defaults_heading_in_sync(self):
        handoff = (PLUGIN / "skills" / "handoff" / "SKILL.md").read_text(encoding="utf-8")
        cont = (PLUGIN / "skills" / "go" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("DEFAULTS I CHOSE:", handoff)
        self.assertIn("DEFAULTS I CHOSE:", cont)
        self.assertIn("**Defaults I chose:**", cont)

    def test_go_hands_off_to_backlog(self):
        cont = (PLUGIN / "skills" / "go" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("issues:backlog", cont)
        self.assertIn("No queued work", cont)
        self.assertIn("unavailable: issues plugin not installed", cont)
        backlog = REPO / "issues" / "skills" / "backlog" / "SKILL.md"
        self.assertTrue(backlog.is_file(), f"{backlog} missing: go invokes issues:backlog")
        self.assertRegex(backlog.read_text(encoding="utf-8"), r"(?m)^name: backlog$")

    def test_go_names_session(self):
        cont = (PLUGIN / "skills" / "go" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("CLAUDE_CODE_SESSION_ID", cont)
        self.assertIn("${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/titles/", cont)
        self.assertIn("50 characters", cont)
        rules = re.search(r"(?ms)^## Rules\n.*", cont)
        self.assertIsNotNone(rules, "go Rules section missing")
        self.assertRegex(rules.group(0), r"title file")
        self.assertRegex(rules.group(0), r"The one write exception is the step 8\s+title file")
        self.assertIn("must not contain `'`", cont)
        step7 = re.search(r"(?ms)^7\. \*\*Stop.*?(?=^8\. )", cont)
        self.assertIsNotNone(step7, "go step 7 missing")
        self.assertIn("step 8", step7.group(0))

    def test_go_classifies_next(self):
        cont = (PLUGIN / "skills" / "go" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("NEXT done:", cont)
        self.assertIn("**done** or **open**", cont)
        self.assertIn("neither done nor open", cont)
        for text in ("--raw-field", "--output", "--ext-diff", "--textconv", "--web", "`://`", "Never run `gh auth`"):
            self.assertIn(text, cont)
        self.assertIn("It contains none of these characters", cont)
        self.assertIn("no `VAR=value` prefix", cont)
        self.assertIn("At most one such query runs per item", cont)
        # Issue 112: attached flag forms, multi-query items, header ban, IN FLIGHT proposal
        for text in ("`--method=POST`", "`-XPOST`", "`-H`/`--header`", "quotes more than one query is open"):
            self.assertIn(text, cont)
        step5 = re.search(r"(?ms)^5\. \*\*Print.*?(?=^6\. )", cont)
        self.assertIsNotNone(step5, "go step 5 missing")
        self.assertIn("first IN FLIGHT item", step5.group(0))
        plan = (REPO / "docs" / "superpowers" / "plans" / "2026-11-21-go-rename-and-backlog.md").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("list|view|status", plan)
        self.assertNotIn("git log|show|status", plan)
        self.assertNotIn("exactly one simple command", cont)
        self.assertNotRegex(cont, r"`gh \.\.\. list\|view\|status`")
        self.assertIn("never a pick-from-backlog item", cont)
        step = re.search(r"(?ms)^6\. \*\*No queued work.*?(?=^7\. )", cont)
        self.assertIsNotNone(step, "go step 6 missing")
        self.assertIn("no open items", step.group(0))

    def test_handoff_sets_idle_before_park(self):
        handoff = (PLUGIN / "skills" / "handoff" / "SKILL.md").read_text(encoding="utf-8")
        step = re.search(r"(?ms)^6\. \*\*Go quiet.*?(?=^7\. )", handoff)
        self.assertIsNotNone(step, "handoff step 6 (Go quiet) missing")
        text = step.group(0)
        self.assertIn("status to idle", text)
        self.assertIn("lowest-attention mode", text)
        self.assertIn("Do this last", text)
        self.assertLess(text.index("status to idle"), text.index("lowest-attention mode"))
        # Services are named as examples only; the skill must not hardcode their CLI commands.
        self.assertNotRegex(handoff, r"`(agentbus2?|agentmesh) park`")
        self.assertNotIn("agentbus2", handoff)
        # Issue 103: a park failure other than "nothing to park" is reported in step 7
        self.assertIn("any other park failure", text)
        step7 = re.search(r"(?ms)^7\. \*\*End with a report.*?(?=^## )", handoff)
        self.assertIsNotNone(step7, "handoff step 7 missing")
        self.assertIn("park failure", step7.group(0))

    def test_scripts_resolved_via_plugin_root(self):
        for skill in ("go", "handoff"):
            with self.subTest(skill=skill):
                text = (PLUGIN / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/repo-state.sh", text)

    def test_no_private_names_in_plugin(self):
        legacy = "WAITING ON ERIC:"
        for path in sorted(PLUGIN.rglob("*")):
            if not path.is_file():
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if legacy in line:
                    continue
                with self.subTest(path=str(path.relative_to(REPO)), line=lineno):
                    self.assertIsNone(PRIVATE.search(line), f"{path}:{lineno}: {line}")


IDLE_SCRIPT = PLUGIN / "scripts" / "idle-handoff.sh"


def _usage_line(h1=0, m5=0, ts=None):
    cc = {"ephemeral_1h_input_tokens": h1, "ephemeral_5m_input_tokens": m5}
    entry = {"type": "assistant", "message": {"usage": {"cache_creation": cc}}}
    if ts is not None:
        entry["timestamp"] = ts
    return json.dumps(entry) + "\n"


def _iso(offset=0.0):
    """ISO-8601 UTC timestamp, offset seconds from now."""
    t = datetime.now(UTC) + timedelta(seconds=offset)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _poll(cond, timeout=5.0, step=0.02):
    """Poll cond() until it is truthy or the deadline passes; return its last value."""
    deadline = time.monotonic() + timeout
    while True:
        value = cond()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(step)


def _which(tool):
    return subprocess.run(["bash", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()


class TestIdleHandoff(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.idle = self.tmp / "state" / "session-plugin" / "idle"
        self.tx = self.tmp / "tx1h.jsonl"
        self.tx.write_text(_usage_line(h1=100))
        self.procs = []
        self.addCleanup(self._reap)

    def _reap(self):
        for p, _ in self.procs:
            self.kill(p)

    @staticmethod
    def kill(p):
        """Kill the script and its sleep child (each start runs in its own session)."""
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                p.kill()
        p.wait()

    def env(self, **over):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GROK_")}
        env.update(
            XDG_STATE_HOME=str(self.tmp / "state"),
            SESSION_IDLE_SLICE="1",
            SESSION_IDLE_TTL_1H="3",
            SESSION_IDLE_TRANSCRIPT_WAIT="1",
            CLAUDE_PID=str(os.getpid()),
            CLAUDE_CODE_ENTRYPOINT="cli",
        )
        env.update(over)
        return env

    def start(self, sub, payload=None, args=None, env=None, bash="bash"):
        """Spawn the script as a direct child of pytest; payload is a dict or raw string."""
        if payload is None:
            payload = {}
        if isinstance(payload, dict):
            payload = json.dumps(payload)
        n = len(self.procs)
        stdin = self.tmp / f"in{n}"
        stdin.write_text(payload)
        argv = [bash, str(IDLE_SCRIPT), sub, *(["--harness", "claude"] if args is None else args)]
        proc = subprocess.Popen(
            argv,
            stdin=stdin.open("rb"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env or self.env(),
            start_new_session=True,
        )
        self.procs.append((proc, None))
        return proc

    def finish(self, proc, timeout=15):
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out.decode(), err.decode()

    def run_hook(self, sub, sid="s1", tx=None, **kw):
        payload = kw.pop("payload", None)
        if payload is None:
            payload = {"session_id": sid, "transcript_path": str(tx or self.tx)}
        return self.finish(self.start(sub, payload, **kw))

    def arm(self, sid="s1", tx=None, **kw):
        return self.run_hook("arm", sid, tx, **kw)

    def assert_arm_returns_at_once(self, **over):
        """The arm never sleeps: one slice would outlast ``finish``'s timeout."""
        self.assertEqual(self.arm(env=self.env(SESSION_IDLE_SLICE="60", **over)), (0, "", ""))

    def sdir(self, sid="s1"):
        return self.idle / sid

    def wait_armed(self, sid="s1", timeout=5.0):
        """Poll until the sleeper has written armed (python3 latency varies by machine)."""
        if not _poll(lambda: (self.sdir(sid) / "armed").exists(), timeout):
            self.fail("armed was never written")

    def wait_dir(self, sid="s1", timeout=5.0):
        if not _poll(lambda: self.sdir(sid).is_dir(), timeout):
            self.fail("state dir was never created")

    def armed_deadline(self, sid="s1"):
        self.wait_armed(sid)
        return int((self.sdir(sid) / "armed").read_text().split()[1])

    def test_fires_once_on_1h(self):
        rc, out, err = self.arm()
        self.assertEqual(rc, 2, err)
        self.assertEqual(out, "")
        self.assertIn("Invoke the session:handoff skill now (Skill tool)", err)
        self.assertIn("about 0 minutes", err)
        self.assertIn("expires in about 0 minutes. The user is away.", err)
        self.assertTrue((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "armed").exists())
        delivered = (self.sdir() / "delivered").read_text().strip()
        self.assertLessEqual(abs(int(delivered) - time.time()), 5)
        self.assert_arm_returns_at_once()

    def test_no_arm_on_5m(self):
        self.tx.write_text(_usage_line(m5=100))
        self.assertEqual(self.arm(), (0, "", ""))
        self.assertFalse((self.sdir() / "armed").exists())

    def test_no_arm_unknown_bucket(self):
        self.tx.write_text(_usage_line() + json.dumps({"type": "user"}) + "\n")
        self.assertEqual(self.arm(), (0, "", ""))
        self.assertFalse((self.sdir() / "armed").exists())

    def test_transcript_garbage(self):
        cases = {
            "garbage": "not json\n{\n",
            "huge": "x" * 1_000_000 + "\n",
            "huge_json": json.dumps({"type": "user", "text": "y" * 1_000_000}) + "\n",
            "missing": None,
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                tx = self.tmp / f"{name}.jsonl"
                if content is not None:
                    tx.write_text(content)
                self.assertEqual(self.arm(sid=name, tx=tx), (0, "", ""))
                self.assertFalse((self.sdir(name) / "armed").exists())

    def test_bucket_from_newest_nonzero(self):
        self.tx.write_text(_usage_line(h1=100) + _usage_line(0, 0))
        rc, _, err = self.arm()
        self.assertEqual(rc, 2, err)

    def test_cancel_stops_sleeper(self):
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.wait_armed()
        self.assertEqual(self.run_hook("cancel")[0], 0)
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_race_cancel_during_transcript_wait(self):
        late = self.tmp / "late.jsonl"
        env = self.env(SESSION_IDLE_TRANSCRIPT_WAIT="3")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(late)}, env=env)
        self.wait_dir()
        self.assertEqual(self.run_hook("cancel")[0], 0)
        late.write_text(_usage_line(h1=100))
        rc, out, err = self.finish(p)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse((self.sdir() / "armed").exists())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_cancel_between_probe_and_armed_write(self):
        # A mv shim stands in for a cancel that lands after the probe but before armed
        # is written: it records the cancel, then performs the real mv a moment later.
        shim = self.tmp / "shim"
        shim.mkdir()
        real_mv = subprocess.run(["bash", "-c", "command -v mv"], capture_output=True, text=True).stdout.strip()
        canceled = self.sdir() / "canceled-at"
        (shim / "mv").write_text(
            f'#!/bin/bash\ncase "$3" in */armed) echo 1 > {canceled}; sleep 1.1; touch "$2" ;; esac\nexec {real_mv} "$@"\n'
        )
        (shim / "mv").chmod(0o755)
        env = self.env(PATH=f"{shim}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual(self.arm(env=env), (0, "", ""))
        self.assertTrue(canceled.exists())
        self.assertFalse((self.sdir() / "armed").exists())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_supersede(self):
        a = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.wait_armed()
        b = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.assertEqual(self.finish(a), (0, "", ""))
        rc, _, err = self.finish(b)
        self.assertEqual(rc, 2, err)

    def test_end_mid_sleep(self):
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.wait_armed()
        self.assertEqual(self.run_hook("end")[0], 0)
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_wallclock_jump(self):
        rc, _, err = self.arm(env=self.env(SESSION_IDLE_TTL_1H="0"))
        self.assertEqual(rc, 2, err)

    def test_cancel_clears_fired(self):
        self.assertEqual(self.arm()[0], 2)
        (self.sdir() / "delivered").write_text(f"{int(time.time()) - 600}\n")
        self.assertEqual(self.run_hook("cancel")[0], 0)
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertEqual(self.arm()[0], 2)

    def test_task_notification_keeps_fired(self):
        notif = '{"session_id":"s1","prompt":"<task-notification>\\n<summary>Stop hook feedback</summary>"}'
        spaced = '{"session_id":"s1", "prompt" : "<task-notification>x"}'
        self.assertEqual(self.arm()[0], 2)
        for payload in (notif, spaced):
            with self.subTest(payload=payload):
                # test the prefix, not the delivered marker
                (self.sdir() / "delivered").unlink(missing_ok=True)
                self.assertEqual(self.run_hook("cancel", payload=payload), (0, "", ""))
                self.assertTrue((self.sdir() / "fired").exists())
                self.assert_arm_returns_at_once()
        # A user prompt that merely mentions the tag later in its text still cancels
        mention = '{"session_id":"s1","prompt":"see <task-notification> above"}'
        self.assertEqual(self.run_hook("cancel", payload=mention)[0], 0)
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_task_notification_cancels_sleeper(self):
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.wait_armed()
        notif = '{"session_id":"s1","prompt":"<task-notification>\\nbg task done"}'
        self.assertEqual(self.run_hook("cancel", payload=notif)[0], 0)
        self.assertFalse((self.sdir() / "armed").exists())
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertTrue((self.sdir() / "canceled-at").exists())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_no_fire_when_transcript_active(self):
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="0.3", SESSION_IDLE_TTL_1H="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(_usage_line(h1=100, ts=_iso(2)))
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_fires_when_transcript_vanishes(self):
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)})
        self.wait_armed()
        self.tx.unlink()
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)

    def test_zero_slice_is_rejected(self):
        env = self.env(SESSION_IDLE_SLICE="0")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        # TTL 3 gives a 2 s deadline: a spinning or exited sleeper shows within 3.5 s
        still_running = not _poll(lambda: p.poll() is not None, 3.5)
        self.kill(p)
        self.assertTrue(still_running, "SLICE=0 must fall back to the default, not spin")

    def test_open_stdin_does_not_block_rejections(self):
        envs = [("arm", ["--harness", "codex"], self.env()), ("frob", ["--harness", "claude"], self.env())]
        envs.append(("arm", ["--harness", "claude"], self.env(CLAUDE_CODE_ENTRYPOINT="sdk-cli")))
        for sub, args, env in envs:
            with self.subTest(sub=sub, args=args):
                proc = subprocess.Popen(
                    ["bash", str(IDLE_SCRIPT), sub, *args],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                )
                self.procs.append((proc, None))
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.fail("blocked reading stdin")
                self.assertEqual(proc.returncode, 0)

    def fake_codex_start(self, sub, payload, args=("--harness", "codex"), extra="x", wrap=False, env=None, inner=None):
        """Start the script as a child of a fake Codex TUI: a symlink named codex to bash.

        The two-command -c string keeps bash from exec-ing, so the script's parent stays the
        fake TUI. extra becomes $0 (and so a word in the TUI's args). wrap inserts an sh;
        inner replaces the whole -c string."""
        fake = self.tmp / "fakebin"
        fake.mkdir(exist_ok=True)
        if not (fake / "codex").exists():
            (fake / "codex").symlink_to("/bin/bash")
        if inner is None:
            inner = """sh -c 'bash "$@"; exit $?' sh "$@"; exit $?""" if wrap else 'bash "$@"; exit $?'
        n = len(self.procs)
        stdin = self.tmp / f"in{n}"
        stdin.write_text(json.dumps(payload))
        proc = subprocess.Popen(
            [str(fake / "codex"), "-c", inner, extra, str(IDLE_SCRIPT), sub, *args],
            stdin=stdin.open("rb"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env or self.env(),
            start_new_session=True,
        )
        self.procs.append((proc, None))
        return proc

    def fake_codex(self, sub, payload, **kw):
        return self.finish(self.fake_codex_start(sub, payload, **kw))

    def test_codex_guard_accepts_codex_parent(self):
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"})
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_codex_guard_accepts_shell_wrapped_parent(self):
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, wrap=True)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_codex_guard_accepts_other_login_shell_wrapper(self):
        # fish is not exec-ing its last command here, so the guard must step over it
        fake = self.tmp / "fakebin"
        fake.mkdir(exist_ok=True)
        (fake / "fish").symlink_to("/bin/bash")
        inner = f"""{fake}/fish -c 'bash "$@"; exit $?' fish "$@"; exit $?"""
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, inner=inner)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_codex_guard_rejects_exec(self):
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, extra="exec")
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_codex_guard_rejects_non_tui_subcommands(self):
        for word in (
            "app-server",
            "e",
            "review",
            "exec-server",
            "remote-control",
            "cloud",
            "sandbox",
            "debug",
            "mcp",
            "mcp-server",
        ):
            with self.subTest(word=word):
                rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, extra=word)
                self.assertEqual((rc, out, err), (0, "", ""))
                self.assertFalse(self.sdir().exists())

    def test_codex_deadline_clamped_below_hook_timeout(self):
        before = int(time.time())
        env = self.codex_env(SESSION_IDLE_TTL_1H="10000", SESSION_IDLE_FACTOR="0.85")
        self.fake_codex_start("arm", self.codex_payload(), env=env)
        deadline = self.armed_deadline()
        self.assertLessEqual(deadline, int(time.time()) + 2900)
        self.assertGreaterEqual(deadline, before + 2900 - 1)

    def test_codex_guard_rejects_non_codex_parent(self):
        for sub in ("arm", "cancel", "end"):
            with self.subTest(sub=sub):
                rc, out, err = self.run_hook(sub, args=["--harness", "codex"])
                self.assertEqual((rc, out, err), (0, "", ""))
                self.assertFalse(self.sdir().exists())

    def test_claude_guard_rejects_codex_parent(self):
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, args=("--harness", "claude"))
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_codex_open_stdin_does_not_block_rejections(self):
        for sub in ("arm", "cancel", "end"):
            with self.subTest(sub=sub):
                proc = subprocess.Popen(
                    ["bash", str(IDLE_SCRIPT), sub, "--harness", "codex"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=self.env(),
                )
                self.procs.append((proc, None))
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.fail("blocked reading stdin")
                self.assertEqual(proc.returncode, 0)

    def test_codex_end_removes_state(self):
        self.sdir().mkdir(parents=True)
        (self.sdir() / "armed").write_text("tok 9999999999")
        rc, out, err = self.fake_codex("end", {"session_id": "s1"})
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_codex_guard_rejects_two_shells_deep(self):
        # The one-level rule: codex -> sh -> sh -> script. The script's parent is the inner sh,
        # one step reaches the outer sh (not codex), so the guard must reject; a multi-step
        # walk would reach codex and wrongly accept. Neither sh execs its last command.
        (self.tmp / "mid.sh").write_text('bash "$@"; exit $?\n')
        inner = f"""sh -c 'sh {self.tmp}/mid.sh "$@"; exit $?' sh "$@"; exit $?"""
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1"}, inner=inner)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_claude_cancel_and_end_leave_state_when_pid_mismatch(self):
        for sub in ("cancel", "end"):
            with self.subTest(sub=sub):
                self.sdir().mkdir(parents=True, exist_ok=True)
                (self.sdir() / "armed").write_text("tok 9999999999\n")
                env = self.env(CLAUDE_PID=str(os.getpid() + 1))
                self.assertEqual(self.run_hook(sub, env=env), (0, "", ""))
                self.assertEqual((self.sdir() / "armed").read_text(), "tok 9999999999\n")
                self.assertFalse((self.sdir() / "canceled-at").exists())

    # --- Codex arm: timing, activity and delivery ---

    def codex_env(self, with_codex=True, ps_marker=None, lstart_marker=None, ps_count=None, path=None, **over):
        """Env for a codex arm: a fake codex on PATH that records its arguments (separate from
        the fake TUI; FAKE_CODEX_SLEEP makes it wait), optionally a fake ps that reports vim for
        comm once ps_marker exists, a different start time for lstart once lstart_marker exists,
        and one line appended to ps_count per comm lookup. path replaces the real PATH as the
        base (default os.environ["PATH"]); any codex on it is filtered out."""
        dirs = []
        if with_codex:
            q = self.tmp / "qbin"
            q.mkdir(exist_ok=True)
            (q / "codex").write_text(
                f"#!/bin/bash\nprintf '%s\\n' \"$@\" >> {self.tmp}/queued\n"
                '[ -n "$FAKE_CODEX_SLEEP" ] && exec sleep "$FAKE_CODEX_SLEEP"\n'
                f'if [ -n "$FAKE_CODEX_HOLD" ]; then touch {self.tmp}/in-queue; '
                f"for _ in $(seq 100); do [ -e {self.tmp}/release ] && break; sleep 0.1; done; fi\n"
                "exit ${FAKE_CODEX_RC:-0}\n"
            )
            (q / "codex").chmod(0o755)
            dirs.append(str(q))
        if ps_marker is not None or lstart_marker is not None or ps_count is not None:
            pb = self.tmp / "psbin"
            pb.mkdir(exist_ok=True)
            lines = ["#!/bin/bash"]
            if ps_count is not None:
                lines.append(f'[[ "$*" == *comm=* ]] && echo x >> {ps_count}')
            if ps_marker is not None:
                lines.append(f'if [ -e {ps_marker} ] && [[ "$*" == *comm=* ]]; then echo vim; exit 0; fi')
            if lstart_marker is not None:
                lines.append(
                    f'if [ -e {lstart_marker} ] && [[ "$*" == *lstart=* ]]; then echo "Thu Jan  1 00:00:00 1970"; exit 0; fi'
                )
            lines.append('exec /bin/ps "$@"')
            (pb / "ps").write_text("\n".join(lines) + "\n")
            (pb / "ps").chmod(0o755)
            dirs.insert(0, str(pb))
        rest = self.path_without_codex(os.environ["PATH"] if path is None else path)
        return self.env(PATH=os.pathsep.join(dirs + rest), **over)

    def path_without_codex(self, path):
        """The PATH entries of path with no codex on them: a directory that holds an executable
        codex is replaced by a scratch directory of symlinks to every other executable in it,
        so the tools that share its directory (python3, perl) stay reachable."""
        out = []
        for d in path.split(os.pathsep):
            if not os.access(os.path.join(d, "codex"), os.X_OK):
                out.append(d)
                continue
            n = len(list(self.tmp.glob("nocodex-*")))
            scratch = self.tmp / f"nocodex-{n}"
            scratch.mkdir()
            for entry in sorted(os.listdir(d)):
                src = os.path.join(d, entry)
                if entry != "codex" and os.path.isfile(src) and os.access(src, os.X_OK):
                    (scratch / entry).symlink_to(src)
            out.append(str(scratch))
        return out

    @staticmethod
    def wake_text(n=0):
        return (
            f"Idle watchdog (session plugin): this session has been idle about {n} minutes. "
            "The user is away. Run the session:handoff skill now as an end-of-session handoff, "
            "including its go-quiet step. Do not start other work."
        )

    def codex_payload(self, sid="s1"):
        return {"session_id": sid, "transcript_path": str(self.tx)}

    def queued(self):
        f = self.tmp / "queued"
        return f.read_text().split("\n")[:-1] if f.exists() else None

    def test_codex_arm_queues_wake(self):
        rc, out, err = self.fake_codex("arm", self.codex_payload(), env=self.codex_env())
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertEqual(self.queued(), ["queue", "--thread", "s1", "--message", self.wake_text()])
        self.assertTrue((self.sdir() / "fired").exists())
        self.assertTrue((self.sdir() / "delivered").exists())
        self.assertFalse((self.sdir() / "armed").exists())

    def test_codex_wake_text(self):
        self.fake_codex("arm", self.codex_payload(), env=self.codex_env())
        text = self.queued()[-1]
        self.assertEqual(text, self.wake_text(0))
        self.assertNotIn("Skill tool", text)
        self.assertNotIn("cache", text)

    def test_codex_arm_needs_no_cache_bucket(self):
        self.tx.write_text(json.dumps({"timestamp": _iso(0), "type": "event_msg"}) + "\n")
        rc, out, err = self.fake_codex("arm", self.codex_payload(), env=self.codex_env())
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertIsNotNone(self.queued())

    def test_codex_no_queue_when_tui_dead(self):
        p = self.fake_codex_start("arm", self.codex_payload(), env=self.codex_env())
        self.wait_armed()
        p.kill()
        p.wait()
        out, err = p.communicate(timeout=15)
        self.assertEqual((out, err), (b"", b""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "armed").exists())
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_no_queue_when_pid_not_codex(self):
        marker = self.tmp / "ps-marker"
        env = self.codex_env(ps_marker=marker)
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        self.wait_armed()
        marker.touch()
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_codex_queue_failure_backs_out(self):
        rc, out, err = self.fake_codex("arm", self.codex_payload(), env=self.codex_env(FAKE_CODEX_RC="1"))
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertIsNotNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_delivered_write_failure_backs_out(self):
        # Model `end` running between the token re-check and the delivered write: a ps shim
        # removes the state directory on the delivery liveness check (the last ps call before
        # the write), once the marker exists.
        marker = self.tmp / "rm-marker"
        pb = self.tmp / "psbin"
        pb.mkdir(exist_ok=True)
        (pb / "ps").write_text(
            f'#!/bin/bash\nif [ -e {marker} ] && [[ "$*" == *comm=* ]]; then rm -rf {self.sdir()}; fi\nexec /bin/ps "$@"\n'
        )
        (pb / "ps").chmod(0o755)
        base = self.codex_env()
        env = dict(base, PATH=f"{pb}{os.pathsep}{base['PATH']}")
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        self.wait_armed()
        marker.touch()
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse(self.sdir().exists())

    def test_codex_missing_binary_backs_out(self):
        p = self.fake_codex_start("arm", self.codex_payload(), env=self.codex_env(with_codex=False))
        self.wait_armed()
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_no_queue_when_rollout_active(self):
        p = self.fake_codex_start("arm", self.codex_payload(), env=self.codex_env())
        self.wait_armed()
        later = time.time() + 60
        os.utime(self.tx, (later, later))
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_codex_cancel_after_delivery_keeps_fired(self):
        env = self.codex_env()
        self.fake_codex("arm", self.codex_payload(), env=env)
        self.assertEqual(len(self.queued()), 5)
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1", "prompt": self.wake_text()}, env=env)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "fired").exists())
        # one slice would outlast finish's timeout: the arm must not sleep
        env["SESSION_IDLE_SLICE"] = "60"
        self.assertEqual(self.fake_codex("arm", self.codex_payload(), env=env), (0, "", ""))
        self.assertEqual(len(self.queued()), 5)

    def test_codex_queue_timeout_backs_out(self):
        env = self.codex_env(SESSION_IDLE_QUEUE_TIMEOUT="1", FAKE_CODEX_SLEEP="30")
        t0 = time.monotonic()
        rc, out, err = self.fake_codex("arm", self.codex_payload(), env=env)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIsNotNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_invalid_queue_timeout_reads_as_30(self):
        # a timeout that read as 0 or garbage must not abort a fast queue call
        for bad in ("abc", "", "0", "-1"):
            with self.subTest(value=bad):
                shutil.rmtree(self.sdir(), ignore_errors=True)
                (self.tmp / "queued").unlink(missing_ok=True)
                env = self.codex_env(SESSION_IDLE_QUEUE_TIMEOUT=bad)
                self.assertEqual(self.fake_codex("arm", self.codex_payload(), env=env), (0, "", ""))
                self.assertEqual(len(self.queued()), 5)
                self.assertTrue((self.sdir() / "fired").exists())

    def test_codex_typed_prompt_after_delivery_clears_fired(self):
        env = self.codex_env()
        self.fake_codex("arm", self.codex_payload(), env=env)
        self.assertTrue((self.sdir() / "delivered").exists())
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1", "prompt": "typed"}, env=env)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_typed_prompt_quoting_the_wake_text_clears_fired(self):
        # only a prompt that starts with the wake text is the wake turn; one that quotes it later is typed
        env = self.codex_env()
        self.fake_codex("arm", self.codex_payload(), env=env)
        self.assertTrue((self.sdir() / "delivered").exists())
        prompt = "why did this say: Idle watchdog (session plugin): this session has been idle about 48 minutes"
        rc, out, err = self.fake_codex("cancel", {"session_id": "s1", "prompt": prompt}, env=env)
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_claude_cancel_after_delivery_is_unchanged(self):
        self.sdir().mkdir(parents=True)
        (self.sdir() / "fired").touch()
        (self.sdir() / "delivered").write_text(f"{int(time.time())}\n")
        rc, out, err = self.run_hook("cancel", payload={"session_id": "s1", "prompt": "typed"})
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "fired").exists())

    def test_codex_no_queue_when_pid_was_reused(self):
        marker = self.tmp / "lstart-marker"
        env = self.codex_env(lstart_marker=marker)
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        self.wait_armed()
        marker.touch()
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_codex_guard_runs_once_per_arm(self):
        count = self.tmp / "ps-count"
        env = self.codex_env(ps_count=count)
        self.assertEqual(self.fake_codex("arm", self.codex_payload(), env=env), (0, "", ""))
        self.assertIsNotNone(self.queued())
        # one comm lookup for the guard, one for the liveness check at the deadline
        self.assertEqual(len(count.read_text().split()), 2)

    def test_codex_env_path_keeps_the_tools_next_to_codex(self):
        fake = self.tmp / "fakepath"
        fake.mkdir()
        for name in ("codex", "python3", "perl"):
            (fake / name).write_text("#!/bin/sh\nexit 0\n")
            (fake / name).chmod(0o755)
        (fake / "data.txt").write_text("not executable")
        built = self.path_without_codex(os.pathsep.join(["/nonexistent-dir", str(fake)]))
        joined = os.pathsep.join(built)
        self.assertIsNotNone(shutil.which("python3", path=joined))
        self.assertIsNotNone(shutil.which("perl", path=joined))
        self.assertIsNone(shutil.which("codex", path=joined))
        self.assertIsNone(shutil.which("data.txt", path=joined))
        self.assertEqual(built[0], "/nonexistent-dir")
        # codex_env filters its base PATH through path_without_codex: a codex on it is gone,
        # the tools beside it stay
        env = self.codex_env(with_codex=False, path=os.pathsep.join(["/nonexistent-dir", str(fake)]))
        self.assertIsNone(shutil.which("codex", path=env["PATH"]))
        self.assertIsNotNone(shutil.which("python3", path=env["PATH"]))
        self.assertIsNotNone(shutil.which("perl", path=env["PATH"]))
        # the real PATH: no codex at all without with_codex, and its tools remain
        env = self.codex_env(with_codex=False)
        self.assertIsNone(shutil.which("codex", path=env["PATH"]))
        self.assertIsNotNone(shutil.which("python3", path=env["PATH"]))

    def test_codex_cancel_during_the_queue_call(self):
        env = self.codex_env(FAKE_CODEX_HOLD="1")
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        if not _poll(lambda: (self.tmp / "in-queue").exists(), 10):
            self.fail("the queue call never started")
        self.assertEqual(
            self.fake_codex("cancel", {"session_id": "s1", "prompt": "typed"}, env=env),
            (0, "", ""),
        )
        (self.tmp / "release").touch()
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertEqual(len(self.queued()), 5)
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_codex_end_during_the_sleep(self):
        env = self.codex_env()
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        self.wait_armed()
        self.assertEqual(self.fake_codex("end", {"session_id": "s1"}, env=env), (0, "", ""))
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse(self.sdir().exists())

    def test_codex_cancel_stops_sleeper(self):
        env = self.codex_env()
        p = self.fake_codex_start("arm", self.codex_payload(), env=env)
        self.wait_armed()
        self.assertEqual(self.fake_codex("cancel", {"session_id": "s1"}, env=env), (0, "", ""))
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertIsNone(self.queued())
        self.assertFalse((self.sdir() / "fired").exists())

    def test_open_stdin_does_not_block_cancel_and_end_rejections(self):
        for sub in ("cancel", "end"):
            for entry in ("sdk-cli", None):
                with self.subTest(sub=sub, entrypoint=entry):
                    env = self.env()
                    if entry is None:
                        del env["CLAUDE_CODE_ENTRYPOINT"]
                    else:
                        env["CLAUDE_CODE_ENTRYPOINT"] = entry
                    proc = subprocess.Popen(
                        ["bash", str(IDLE_SCRIPT), sub, "--harness", "claude"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=env,
                    )
                    self.procs.append((proc, None))
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.fail("blocked reading stdin")
                    self.assertEqual(proc.returncode, 0)

    def test_guard_rejects(self):
        envs = {
            "grok": {"GROK_HOOK_EVENT": "stop"},
            "entrypoint": {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"},
            "pid": {"CLAUDE_PID": str(os.getpid() + 1)},
        }
        for name, over in envs.items():
            with self.subTest(case=name):
                self.assert_arm_returns_at_once(**over)
                self.assertFalse((self.tmp / "state").exists())

    def test_cancel_and_end_reject_non_cli_entrypoints(self):
        sid_dir = self.idle / "s1"
        for entry in ("sdk-cli", None):
            for sub in ("cancel", "end"):
                with self.subTest(entrypoint=entry, sub=sub):
                    sid_dir.mkdir(parents=True, exist_ok=True)
                    (sid_dir / "armed").write_text("tok 9999999999\n")
                    env = self.env()
                    if entry is None:
                        del env["CLAUDE_CODE_ENTRYPOINT"]
                    else:
                        env["CLAUDE_CODE_ENTRYPOINT"] = entry
                    self.assertEqual(self.run_hook(sub, env=env), (0, "", ""))
                    self.assertTrue((sid_dir / "armed").exists())
                    self.assertFalse((sid_dir / "canceled-at").exists())

    def test_rejects_bad_input(self):
        good = {"session_id": "ok", "transcript_path": str(self.tx)}
        cases = []
        for payload in (
            {"session_id": "../x", "transcript_path": str(self.tx)},
            {"session_id": 5, "transcript_path": str(self.tx)},
            "[]",
            "not json",
            "",
        ):
            for sub in ("arm", "cancel", "end"):
                cases.append((sub, payload, None))
        for args in (["--harness", "codex"], [], ["--harness"]):
            cases.append(("arm", good, args))
        cases.append(("frob", good, None))
        for sub, payload, args in cases:
            with self.subTest(sub=sub, payload=payload, args=args):
                self.assertEqual(self.finish(self.start(sub, payload, args=args)), (0, "", ""))
                self.assertFalse((self.tmp / "state").exists())
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith("tx")), ["tx1h.jsonl"])

    def test_cancel_without_python(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for tool in ("bash", "mkdir", "date", "rm", "cat"):
            found = subprocess.run(["bash", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()
            (bindir / tool).symlink_to(found)
        env = self.env(PATH=str(bindir))
        rc, out, err = self.finish(self.start("cancel", {"session_id": "s1"}, env=env, bash=str(bindir / "bash")))
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "canceled-at").is_file())
        # the delivered branch (read, date, arithmetic) is also python3 and perl free
        self._fire_state(delivered_age=5)
        payload = {"session_id": "s1", "prompt": "typed"}
        rc, out, err = self.finish(self.start("cancel", payload, env=env, bash=str(bindir / "bash")))
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertTrue((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_prunes_old_state(self):
        old, recent = self.sdir("old"), self.sdir("recent")
        old.mkdir(parents=True)
        recent.mkdir(parents=True)
        now = time.time()
        os.utime(old, (now - 8 * 86400,) * 2)
        os.utime(recent, (now - 86400,) * 2)
        self.tx.write_text(_usage_line(m5=1))
        self.assertEqual(self.arm(), (0, "", ""))
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_prune_keeps_own_stale_dir_contents(self):
        # regression (#123): removing the `! -name "$sid"` exclusion deletes this marker
        self.sdir().mkdir(parents=True)
        marker = self.sdir() / "canceled-at"
        marker.write_text("1")
        old = time.time() - 8 * 86400
        os.utime(marker, (old, old))
        os.utime(self.sdir(), (old, old))
        self.tx.write_text(_usage_line(m5=1))
        self.assertEqual(self.arm(), (0, "", ""))
        self.assertTrue(marker.exists())

    def test_prune_keeps_dir_with_recent_file(self):
        # regression (#123): the directory mtime is old but a file inside is fresh
        live = self.sdir("live")
        live.mkdir(parents=True)
        (live / "fired").write_text("")
        os.utime(live, (time.time() - 8 * 86400,) * 2)
        self.tx.write_text(_usage_line(m5=1))
        self.assertEqual(self.arm(), (0, "", ""))
        self.assertTrue((live / "fired").exists())

    # ---- hardening (issue #121) ----

    def _cancel(self, prompt, sid="s1"):
        return self.run_hook("cancel", payload={"session_id": sid, "prompt": prompt})

    def _fire_state(self, delivered_age=None):
        d = self.sdir()
        d.mkdir(parents=True, exist_ok=True)
        (d / "fired").write_text("")
        if delivered_age is not None:
            (d / "delivered").write_text(f"{int(time.time()) - delivered_age}\n")

    def test_fresh_delivered_marker_keeps_fired(self):
        self._fire_state(delivered_age=5)
        self.assertEqual(self._cancel("hello there"), (0, "", ""))
        self.assertTrue((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())
        self.assertTrue((self.sdir() / "canceled-at").exists())

    def test_stale_delivered_marker_does_not_keep_fired(self):
        self._fire_state(delivered_age=300)
        self.assertEqual(self._cancel("hello there"), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_garbage_delivered_marker_does_not_keep_fired(self):
        self._fire_state()
        (self.sdir() / "delivered").write_text("soon\n")
        self.assertEqual(self._cancel("hello there"), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_cancel_removes_delivered_even_without_fired(self):
        self.sdir().mkdir(parents=True)
        (self.sdir() / "delivered").write_text(f"{int(time.time())}\n")
        self.assertEqual(self._cancel("hi"), (0, "", ""))
        self.assertFalse((self.sdir() / "delivered").exists())

    def test_delivered_wake_turn_keeps_fired_end_to_end(self):
        self.assertEqual(self.arm()[0], 2)
        self.assertEqual(self._cancel("some future wake prefix"), (0, "", ""))
        self.assert_arm_returns_at_once()

    def test_cross_session_message_keeps_fired(self):
        self._fire_state()
        msg = '{"session_id":"s1","prompt":"<cross-session-message from=\\"a\\" from-name=\\"b\\">hi"}'
        self.assertEqual(self.run_hook("cancel", payload=msg), (0, "", ""))
        self.assertTrue((self.sdir() / "fired").exists())
        mention = '{"session_id":"s1","prompt":"see <cross-session-message in text"}'
        self.assertEqual(self.run_hook("cancel", payload=mention), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_end_during_transcript_wait(self):
        late = self.tmp / "late.jsonl"
        env = self.env(SESSION_IDLE_TRANSCRIPT_WAIT="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(late)}, env=env)
        self.wait_dir()
        self.assertEqual(self.run_hook("end")[0], 0)
        self.assertFalse(self.sdir().exists())
        late.write_text(_usage_line(h1=100))
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse(self.sdir().exists())

    def test_cancel_racing_fired_write(self):
        # A date shim stands in for a cancel landing after the final token check: when the
        # deadline reading is taken it removes armed, as cancel would. The sleeper has
        # already passed its token check, writes fired, and must notice and undo it.
        shim = self.tmp / "shim"
        shim.mkdir()
        armed = self.sdir() / "armed"
        (shim / "date").write_text(
            "#!/bin/bash\n"
            f'out=$({_which("date")} "$@")\n'
            'printf "%s\\n" "$out"\n'
            f"if [[ $1 == +%s && -e {armed} ]]; then\n"
            f"  read -r tok dl <{armed}\n"
            f"  ((out >= dl)) && rm -f {armed}\n"
            "fi\n"
        )
        (shim / "date").chmod(0o755)
        env = self.env(PATH=f"{shim}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual(self.arm(env=env), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())
        self.assertFalse((self.sdir() / "delivered").exists())
        self.assertFalse(armed.exists())

    def test_probe_reads_only_the_tail(self):
        junk = "x" * (5 * 1024 * 1024) + "\n"
        # newest-first bucket lives in the last 4 MiB: still arms, garbage before it ignored
        tail = self.tmp / "tail.jsonl"
        tail.write_text("not json\n" + junk + _usage_line(h1=100))
        rc, _, err = self.arm(sid="tail", tx=tail)
        self.assertEqual(rc, 2, err)
        # a bucket entry only in the first bytes, older than the window, is not seen
        head = self.tmp / "head.jsonl"
        head.write_text(_usage_line(h1=100) + junk)
        self.assertEqual(self.arm(sid="head", tx=head), (0, "", ""))
        self.assertFalse((self.sdir("head") / "armed").exists())
        # a transcript just under the window is read whole
        small = self.tmp / "small.jsonl"
        small.write_text(_usage_line(h1=100) + "y" * (3 * 1024 * 1024) + "\n")
        self.assertEqual(self.arm(sid="small", tx=small)[0], 2)

    def test_non_turn_entry_does_not_suppress_fire(self):
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="0.3", SESSION_IDLE_TTL_1H="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "queue-operation", "timestamp": _iso(2)}) + "\n")
            f.write(json.dumps({"type": "ai-title", "timestamp": _iso(2)}) + "\n")
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)

    def test_user_entry_after_slack_suppresses_fire(self):
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="0.3", SESSION_IDLE_TTL_1H="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "user", "timestamp": _iso(2)}) + "\n")
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_old_and_unparseable_timestamps_are_not_activity(self):
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="0.3", SESSION_IDLE_TTL_1H="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "user", "timestamp": _iso(-3600)}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": "yesterday-ish"}) + "\n")
            f.write(json.dumps({"type": "assistant", "timestamp": 12345}) + "\n")
            f.write(json.dumps({"type": "user"}) + "\n")
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)

    def test_activity_slack_covers_late_entries(self):
        # Entries stamped within the slack of the hook start are the finished turn's own
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="30", SESSION_IDLE_TTL_1H="5")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": _iso(5)}) + "\n")
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)

    def test_activity_check_falls_back_to_mtime_without_python(self):
        # The probe's python3 call works; the later activity check's python3 call fails.
        shim = self.tmp / "shim"
        shim.mkdir()
        counter = self.tmp / "py-calls"
        (shim / "python3").write_text(
            f'#!/bin/bash\nif [[ -e {counter} ]]; then exit 127; fi\n: >{counter}\nexec {sys.executable} "$@"\n'
        )
        (shim / "python3").chmod(0o755)
        env = self.env(
            PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", SESSION_IDLE_ACTIVITY_SLACK="0", SESSION_IDLE_TTL_1H="5"
        )
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        # a non-turn write: only the mtime fallback counts it as activity
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "queue-operation", "timestamp": _iso(2)}) + "\n")
        self.assertEqual(self.finish(p), (0, "", ""))
        self.assertFalse((self.sdir() / "fired").exists())

    def test_activity_fallback_fires_when_transcript_untouched(self):
        shim = self.tmp / "shim"
        shim.mkdir()
        counter = self.tmp / "py-calls"
        (shim / "python3").write_text(
            f'#!/bin/bash\nif [[ -e {counter} ]]; then exit 127; fi\n: >{counter}\nexec {sys.executable} "$@"\n'
        )
        (shim / "python3").chmod(0o755)
        env = self.env(PATH=f"{shim}{os.pathsep}{os.environ['PATH']}")
        rc, _, err = self.arm(env=env)
        self.assertEqual(rc, 2, err)

    def test_factor_is_clamped_to_point_eight_five(self):
        for factor, expect in (("0.99", 850), ("0.9", 850), ("5", 850), ("0.85", 850), ("0.5", 500), ("abc", 800)):
            with self.subTest(factor=factor):
                sid = "f" + factor.replace(".", "_")
                env = self.env(SESSION_IDLE_TTL_1H="1000", SESSION_IDLE_FACTOR=factor, SESSION_IDLE_SLICE="30")
                p = self.start("arm", {"session_id": sid, "transcript_path": str(self.tx)}, env=env)
                left = self.armed_deadline(sid) - time.time()
                self.kill(p)
                self.assertLessEqual(left, expect + 0.5)
                self.assertGreater(left, expect - 5)

    def test_claude_deadline_not_clamped_to_codex_limit(self):
        # the 2900 s clamp is Codex-only: Claude with factor 0.85 and TTL 10000 arms about 8500 s out
        before = int(time.time())
        env = self.env(SESSION_IDLE_TTL_1H="10000", SESSION_IDLE_FACTOR="0.85", SESSION_IDLE_SLICE="30")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        deadline = self.armed_deadline()
        self.kill(p)
        self.assertGreater(deadline, before + 2900)

    def test_invalid_ttl_falls_back_to_default(self):
        env = self.env(SESSION_IDLE_TTL_1H="abc", SESSION_IDLE_SLICE="30")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        left = self.armed_deadline() - time.time()
        self.kill(p)
        self.assertGreater(left, 2870)
        self.assertLessEqual(left, 2880.5)

    def test_invalid_slice_falls_back_to_default(self):
        env = self.env(SESSION_IDLE_SLICE="abc")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        # a 30 s slice sleeps well past the 2 s deadline
        self.assertFalse(_poll(lambda: p.poll() is not None, 3.5))
        self.kill(p)

    def test_invalid_transcript_wait_falls_back_to_default(self):
        late = self.tmp / "late.jsonl"
        env = self.env(SESSION_IDLE_TRANSCRIPT_WAIT="abc")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(late)}, env=env)
        self.wait_dir()
        # a bad wait falls back to the 10 s default: the sleeper must still be waiting for the
        # transcript after the 1 s stand-in wait would have expired (a negative can only be
        # observed over a bounded window)
        self.assertFalse(_poll(lambda: p.poll() is not None, 1.5))
        late.write_text(_usage_line(h1=100))
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)

    def test_invalid_activity_slack_falls_back_to_default(self):
        env = self.env(SESSION_IDLE_ACTIVITY_SLACK="abc")
        p = self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env)
        self.wait_armed()
        with self.tx.open("a") as f:
            f.write(json.dumps({"type": "user", "timestamp": _iso(5)}) + "\n")
        rc, _, err = self.finish(p)
        self.assertEqual(rc, 2, err)  # inside the default 10 s slack

    def test_arm_without_perl(self):
        bindir = self.tmp / "noperl"
        bindir.mkdir()
        for tool in ("bash", "sleep", "date", "mkdir", "rm", "mv", "find", "awk", "cat"):
            (bindir / tool).symlink_to(_which(tool))
        (bindir / "python3").write_text(f'#!/bin/bash\nexec {sys.executable} "$@"\n')
        (bindir / "python3").chmod(0o755)
        self.assertIsNone(shutil.which("perl", path=str(bindir)))
        env = self.env(PATH=str(bindir))
        rc, _, err = self.finish(
            self.start("arm", {"session_id": "s1", "transcript_path": str(self.tx)}, env=env, bash=str(bindir / "bash"))
        )
        self.assertEqual(rc, 2, err)

    # ---- review fixes (issue #121) ----

    def test_arm_survives_own_stale_state_dir(self):
        # a crash leftover or resumed session: its own dir is older than the 7-day prune
        self.sdir().mkdir(parents=True)
        old = time.time() - 8 * 86400
        os.utime(self.sdir(), (old, old))
        rc, _, err = self.arm()
        self.assertEqual(rc, 2, err)

    def test_leading_zero_delivered_marker_is_quiet(self):
        for marker in ("08", "09\n", "0000000000"):
            with self.subTest(marker=marker):
                self._fire_state()
                (self.sdir() / "delivered").write_text(marker)
                self.assertEqual(self._cancel("typed"), (0, "", ""))
                self.assertFalse((self.sdir() / "fired").exists())

    def test_activity_window_skips_entries_before_the_last_4_mib(self):
        junk = "x" * (5 * 1024 * 1024) + "\n"
        user = json.dumps({"type": "user", "timestamp": _iso(3600)}) + "\n"
        tx = self.tmp / "big.jsonl"
        tx.write_text(user + junk + _usage_line(h1=100))
        rc, _, err = self.arm(tx=tx)
        self.assertEqual(rc, 2, err)  # the fresh entry is outside the window

    def test_activity_check_counts_first_line_of_small_file(self):
        user = json.dumps({"type": "user", "timestamp": _iso(3600)}) + "\n"
        tx = self.tmp / "small-first.jsonl"
        tx.write_text(user + _usage_line(h1=100))
        self.assertEqual(self.arm(tx=tx), (0, "", ""))  # offset 0: line 1 is not skipped
        self.assertFalse((self.sdir() / "fired").exists())


if __name__ == "__main__":
    unittest.main()
