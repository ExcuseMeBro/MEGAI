#!/usr/bin/env python3
"""Captain quality gate (MEGAI, Mac only): independent verdict, then trusted Factory delivery to dev.

deliver() never accepts a command, a ref beyond the pinned task branch/SHA, --main or a done state.
Every failure raises Blocked; a Blocked after the Factory step starts says whether the SHA is on origin/dev.
"""
import fnmatch
import importlib.util
import os
import shlex
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Callable

_spec = importlib.util.spec_from_file_location("megai_deliver", Path(__file__).resolve().parents[1] / "scripts/megai_deliver.py")
md = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(md)  # reuse its audited git helpers; importing has no side effects

MAC = sys.platform == "darwin"
REVIEW = Path.home() / ".pi/agent/skills/megai-change-review/review.mjs"
DELIVER = Path.home() / ".local/bin/megai-deliver"
# The verifier comes from trusted dev, not from the patch or the card.
SUITE = ("python3", "-B", "-I", str(Path(__file__).resolve()), "*captain*.py")
HEARTBEAT = 30  # seconds between fence calls while a child runs; keep well under the lease
FULL_SHA = re.compile(r"[0-9a-f]{40}")
BRANCH = re.compile(r"task/[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*")
TEST_FILE = re.compile(r"tests/([A-Za-z0-9_]+\.py)")


class Blocked(Exception):
    """The gate refused or failed; nothing was delivered unless the message says the SHA is on origin/dev."""


def check(fence: Callable[[], None]) -> None:
    try:
        fence()
    except Exception as exc:  # any fence failure (stale lease, token mismatch, crash) blocks
        raise Blocked(f"fence refused: {exc}") from exc


def run(argv, cwd, fence, timeout=3900):
    """Run argv (no shell) while heartbeating the fence; a failing fence or timeout stops the child."""
    deadline = time.monotonic() + timeout
    env = os.environ.copy()
    if argv[0] == DELIVER:
        # Append, never replace, Git's existing hooks and Factory pin. Only this
        # delivery process receives the lease hook. Fail closed on invalid config.
        branch, sha = argv[5], argv[4]
        cmd = shlex.join(["python3", "-B", "-E", str(Path(__file__).with_name("captain_dispatch.py")),
                          "fence", branch, sha])
        i = int(env.get("GIT_CONFIG_COUNT", "0"))
        for key, value in (("event", "pre-push"), ("command", cmd)):
            env[f"GIT_CONFIG_KEY_{i}"] = "hook.megai-captain." + key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
            i += 1
        env["GIT_CONFIG_COUNT"] = str(i)
    with subprocess.Popen([str(a) for a in argv], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, stdout=sys.stderr) as child:
        while True:
            try:
                return child.wait(timeout=HEARTBEAT)
            except subprocess.TimeoutExpired:
                pass
            try:
                if time.monotonic() > deadline:
                    raise Blocked(f"{Path(str(argv[0])).name} exceeded {timeout} s")
                check(fence)
            except Blocked:
                child.terminate()  # megai-deliver forwards SIGTERM to its suite
                try:
                    child.wait(60)
                except subprocess.TimeoutExpired:
                    child.kill()
                raise


def validate(branch, sha, writer, reviewer, verdict):
    if not MAC:
        raise Blocked("Captain quality delivery runs on the Mac only")
    if not (isinstance(branch, str) and BRANCH.fullmatch(branch) and ".." not in branch):
        raise Blocked(f"refusing branch {branch!r}: pass the task branch task/<slug>")
    if not (isinstance(sha, str) and FULL_SHA.fullmatch(sha)):
        raise Blocked("sha must be a full 40-character lowercase commit id")
    ids = [x.strip() for x in (writer, reviewer) if isinstance(x, str)]
    if len(ids) != 2 or not all(ids):
        raise Blocked("writer and reviewer must be non-empty T3 thread ids")
    if ids[0].casefold() == ids[1].casefold():
        raise Blocked("reviewer must be a different T3 thread than the writer (self-review)")
    if not (isinstance(verdict, dict) and set(verdict) == {"sha", "passed", "evidence"}):
        raise Blocked("missing or malformed verdict; need {sha, passed, evidence}")
    if verdict["sha"] != sha:
        raise Blocked("stale verdict: it reviewed a different SHA")
    if verdict["passed"] is not True or not (isinstance(verdict["evidence"], str) and verdict["evidence"].strip()):
        raise Blocked("verdict failed or has no evidence")


def inspect(root, branch, sha):
    """Prove the pinned tip is current and clean; return (dev checkout, task worktree, regression tests)."""
    md.git(root, "fetch", "origin", "refs/heads/dev:refs/remotes/origin/dev", network=True)
    trees = md.worktrees(root)
    dev, task = trees.get("dev"), trees.get(branch)
    if dev is None or task is None:
        raise Blocked("need the dev checkout and the task's own worktree")
    base = md.sha_of(dev, "refs/remotes/origin/dev")
    if (md.sha_of(dev, f"refs/heads/{branch}") != sha or md.sha_of(task, "HEAD") != sha
            or md.out(task, "symbolic-ref", "-q", "HEAD", check=False) != f"refs/heads/{branch}"):
        raise Blocked(f"stale: {branch} is no longer the pinned {sha[:12]}")
    if not base or not md.is_ancestor(dev, base, sha):
        raise Blocked("stale: origin/dev moved; sync, review the new SHA and requeue")
    if md.dirty_paths(task) or md.operation_in_progress(task) or md.operation_in_progress(dev):
        raise Blocked(f"uncommitted changes or an operation in progress in {task} or {dev}")
    if md.out(task, "rev-parse", "HEAD^") != base or len(md.out(task, "rev-list", "--parents", "-1", "HEAD").split()) != 2:
        raise Blocked("stale: expected one reviewed change on origin/dev")
    changed = md.out(task, "diff", "--name-only", "-z", "--diff-filter=AMR", base, sha).split("\0")
    tests = sorted(m.group(1) for p in changed if (m := TEST_FILE.fullmatch(p)))
    if not tests:
        raise Blocked("no regression test changes (tests/*.py) in the branch")
    return dev, task, tests


def landed(dev, sha):
    try:
        md.git(dev, "fetch", "origin", network=True)
        result = md.git(dev, "merge-base", "--is-ancestor", sha, "refs/remotes/origin/dev", check=False)
        return {0: True, 1: False}.get(result.returncode)
    except md.Stop:
        return None  # unknown


def deliver(root: Path, branch: str, sha: str, writer: str, reviewer: str, verdict: dict,
            fence: Callable[[], None]) -> dict:
    validate(branch, sha, writer, reviewer, verdict)
    try:
        return _deliver(Path(root), branch, sha, writer, reviewer, verdict, fence)
    except (md.Stop, OSError) as exc:
        raise Blocked(str(exc)) from exc


def _deliver(root, branch, sha, writer, reviewer, verdict, fence):
    check(fence)
    dev, task, tests = inspect(root, branch, sha)

    def step(label, argv, cwd):
        check(fence)
        code = run(argv, cwd, fence)
        if code:
            raise Blocked(f"{label} failed (exit {code}); not delivered")

    required = [name for name in tests if fnmatch.fnmatch(name, SUITE[-1])]
    for name in tests:
        if name not in required:
            step(f"regression test {name}", [*SUITE[:-1], name], task)
    step("change review", ["node", REVIEW, "--base", "origin/dev", "--fail-on", "critical",
                           "--fallback-model", "off"], task)
    check(fence)
    inspect(root, branch, sha)  # tests/review must not have moved or dirtied anything
    try:
        code = run([DELIVER, "--remote", "origin", "--factory", sha, branch, "--verify",
                    *SUITE, branch, sha, *required], dev, fence, 7500)
    except Blocked as exc:
        raise Blocked(f"{exc}; sha on origin/dev: {landed(dev, sha)} (reconcile, never replay blindly)") from exc
    on_dev = landed(dev, sha)
    if code not in (0, 5) or on_dev is not True:
        raise Blocked(f"megai-deliver exit {code}; sha on origin/dev: {on_dev}; reconcile, never replay blindly")
    return {
        "ok": True, "sha": sha, "branch": branch, "target": "origin/dev", "main": False,
        "cleanup": "ok" if code == 0 else "pending", "cleanup_only": code == 5,
        "proof": {
            "writer": writer, "reviewer": reviewer, "verdict": dict(verdict), "regression_tests": tests,
            "review": "review.mjs --base origin/dev --fail-on critical exit 0",
            "suite": list(SUITE), "ancestry": "sha is an ancestor of origin/dev after fetch",
        },
    }


def verify(pattern, required):
    missing = set(required)

    class Result(unittest.TextTestResult):
        def addSuccess(self, test):
            missing.discard(type(test).__module__ + ".py")
            super().addSuccess(test)

    suite = unittest.defaultTestLoader.discover("tests", pattern=pattern)
    result = unittest.TextTestRunner(resultclass=Result).run(suite)
    if missing:
        raise SystemExit("no passing regression in: " + ", ".join(sorted(missing)))
    if not result.wasSuccessful() or result.testsRun <= len(result.skipped):
        raise SystemExit("regression suite failed or empty")


if __name__ == "__main__":
    # A test may use disposable Git remotes; do not leak the real push hook.
    if len(sys.argv) >= 4:
        count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
        if count >= 2 and os.environ.get(f"GIT_CONFIG_KEY_{count-1}") == "hook.megai-captain.command":
            os.environ["GIT_CONFIG_COUNT"] = str(count - 2)
            for i in (count-2, count-1):
                for field in ("KEY", "VALUE"):
                    os.environ.pop(f"GIT_CONFIG_{field}_{i}", None)
    verify(sys.argv[1], sys.argv[4:])
    if len(sys.argv) >= 4:
        # Fresh process so test imports cannot replace the final lease check.
        subprocess.run(["python3", "-B", "-E", str(Path(__file__).with_name("captain_dispatch.py")),
                        "fence", *sys.argv[2:4]], check=True)
