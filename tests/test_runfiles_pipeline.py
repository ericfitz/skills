"""The whole chain, one stage per task, against the real scripts (#156).

Each stage runs from a working directory that is neither the target nor the run root, and then nothing may have
been written under either. Stages are added as the conversion proceeds; the second-run pass comes last.
"""

from pipeline_fixtures import elsewhere, open_run, script, target


def listing(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def test_stage_scan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd)
    done = script("discover", "depscan.py", "--run", run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{run['directory']}/depscan.{run['run_id']}.json"
    assert listing(cwd) == []
    assert listing(repo) == before
