"""Real git repositories plus a fake ``gh`` on PATH, for the git:cleanup tests."""

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

FAKE_GH = """#!{python}
import json
import sys
from pathlib import Path

base = Path(__file__).resolve().parent.parent
state = json.loads((base / "gh-state.json").read_text())
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    sys.exit(0 if state["auth_ok"] else 1)
if args[:2] == ["repo", "view"]:
    with open(base / "gh-calls.log", "a") as log:
        log.write(args[2] + "\\n")
    print("o/r")
    sys.exit(0)
if args[:2] == ["pr", "list"]:
    if state.get("pr_list_fails"):
        print("network down", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(state["prs"]))
    sys.exit(0)
if args[:1] == ["api"]:
    print("\\n".join(state["protected"]))
    sys.exit(0)
print(" ".join(args), file=sys.stderr)
sys.exit(3)
"""


@dataclass
class Fixture:
    root: Path
    env: dict
    base: Path
    _counter: int = 0

    def git(self, *args, cwd=None) -> str:
        result = subprocess.run(
            ["git", *args], cwd=cwd or self.root, env=self.env, capture_output=True, text=True, check=True
        )
        return result.stdout

    def commit(self, msg, cwd=None) -> str:
        self._counter += 1
        where = Path(cwd or self.root)
        (where / f"file-{self._counter}.txt").write_text(msg)
        self.git("add", "-A", cwd=where)
        self.git("commit", "-q", "-m", msg, cwd=where)
        return self.git("rev-parse", "HEAD", cwd=where).strip()

    def set_gh(self, prs=None, protected=None, auth_ok=True, pr_list_fails=False):
        state = {"pr_list_fails": pr_list_fails, "prs": prs or [], "protected": protected or [], "auth_ok": auth_ok}
        (self.base / "gh-state.json").write_text(json.dumps(state))


def make_fixture(tmp_path) -> Fixture:
    base = Path(tmp_path).resolve()
    bin_dir = base / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    # The code under test inherits this process's environment (restored after each test by conftest).
    os.environ.update(env)
    root = base / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(base / "origin.git")], env=env, check=True)
    # a push does not hand the environment's git settings to the receiving side
    subprocess.run(["git", "--git-dir", str(base / "origin.git"), "config", "receive.autogc", "false"], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], env=env, check=True)
    fx = Fixture(root=root, env=env, base=base)
    fx.git("remote", "add", "origin", str(base / "origin.git"))
    fx.commit("initial")
    fx.git("push", "-q", "-u", "origin", "main")
    fx.git("fetch", "-q", "origin")
    fx.git("remote", "set-head", "origin", "main")
    fx.set_gh()
    return fx
