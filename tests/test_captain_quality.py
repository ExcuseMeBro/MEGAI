#!/usr/bin/env python3
"""Captain quality gate tests: local bare-remote fixtures, mocked runners, no live pushes."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
# Loaded by path under another name: tests/ is sys.path[0], so `import captain_quality` would find this file.
_spec = importlib.util.spec_from_file_location("captain_quality_lib", ROOT / "lib/captain_quality.py")
cq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cq)


def g(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(path, **files):
    for name, text in files.items():
        (Path(path) / name.replace("__", "/")).parent.mkdir(exist_ok=True)
        (Path(path) / name.replace("__", "/")).write_text(text)
    g(path, "add", "-A")
    g(path, "commit", "-qm", "change")
    return g(path, "rev-parse", "HEAD")


class Quality(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        g(self.base, "init", "-q", "--bare", "-b", "dev", "origin.git")
        self.dev = self.base / "dev"
        g(self.base, "init", "-q", "-b", "dev", "dev")
        for key, value in (("user.email", "a@example.invalid"), ("user.name", "fixture")):
            g(self.dev, "config", key, value)
        g(self.dev, "remote", "add", "origin", str(self.base / "origin.git"))
        commit(self.dev, README="base\n")
        g(self.dev, "push", "-q", "-u", "origin", "dev")
        g(self.dev, "worktree", "add", "-q", "-b", "task/x", str(self.base / "task"))
        self.task = self.base / "task"
        self.sha = commit(self.task, lib__x_py="x=1\n", **{"tests__quality_x.py": "pass\n"})
        self.calls, self.review_code, self.test_code, self.deliver_code = [], 0, 0, 0
        self.fence = mock.Mock()
        for patcher in (mock.patch.object(cq, "run", self.fake), mock.patch.object(cq, "MAC", True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake(self, argv, cwd, fence, timeout=0):
        self.calls.append([str(a) for a in argv])
        if argv[0] == cq.DELIVER:  # stand-in for the push megai-deliver would do
            g(self.dev, "push", "-q", "origin", f"{self.sha}:refs/heads/dev")
            return self.deliver_code
        return self.review_code if argv[0] == "node" else self.test_code

    def go(self, **kw):
        args = dict(root=self.dev, branch="task/x", sha=self.sha, writer="thr-w", reviewer="thr-r", fence=self.fence,
                    verdict={"sha": kw.get("sha", self.sha), "passed": True, "evidence": "blind review ok"})
        return cq.deliver(**{**args, **kw})

    def blocked(self, pattern, **kw):
        with self.assertRaisesRegex(cq.Blocked, pattern):
            self.go(**kw)
        self.assertFalse(any(c[0] == str(cq.DELIVER) for c in self.calls))

    def test_valid_delivery_uses_fixed_trusted_commands(self):
        result = self.go()
        json.dumps(result)
        self.assertEqual((result["sha"], result["main"], result["cleanup"], result["target"]), (self.sha, False, "ok", "origin/dev"))
        self.assertEqual(cq.SUITE, ("python3", "-B", "-I", str(ROOT / "lib/captain_quality.py"), "*captain*.py"))
        self.assertEqual(self.calls[0], [*cq.SUITE[:-1], "quality_x.py"])
        self.assertEqual(self.calls[1], ["node", str(cq.REVIEW), "--base", "origin/dev", "--fail-on", "critical",
                                         "--fallback-model", "off"])
        self.assertEqual(self.calls[2][1:], ["--remote", "origin", "--factory", self.sha, "task/x", "--verify", *cq.SUITE, "task/x", self.sha])
        self.assertTrue(self.fence.called)

    def test_real_regression_runner_rejects_empty_or_red(self):
        for body, ok in (("pass", False), ("self.fail()", False), ("self.assertTrue(True)", True)):
            source = ("pass" if body == "pass" else
                      "import unittest\nclass Example(unittest.TestCase):\n    def test_one(self): " + body)
            (self.task / "tests/quality_x.py").write_text(source)
            result = subprocess.run([*cq.SUITE[:-1], "quality_x.py"], cwd=self.task, capture_output=True)
            self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_empty_changed_captain_test_not_masked_by_green_suite(self):
        (self.task / "tests/test_captain_other.py").write_text(
            "import unittest\nclass Other(unittest.TestCase):\n    def test_other(self): pass\n")
        (self.task / "tests/test_captain_changed.py").write_text("pass\n")
        result = subprocess.run([*cq.SUITE, "task/x", self.sha, "test_captain_changed.py"],
                                cwd=self.task, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"test_captain_changed.py", result.stderr)

    def test_cleanup_only_exit_is_delivered_not_retried(self):
        self.deliver_code = 5
        result = self.go()
        self.assertEqual((result["cleanup"], result["cleanup_only"]), ("pending", True))
        self.assertEqual(g(self.base / "origin.git", "rev-parse", "dev"), self.sha)

    def test_self_review_and_bad_verdicts_block_before_any_step(self):
        self.blocked("self-review", reviewer=" THR-W ")
        for verdict in (None, {}, {"sha": self.sha, "passed": False, "evidence": "x"}, {"sha": "0" * 40, "passed": True, "evidence": "x"},
                        {"sha": self.sha, "passed": True, "evidence": " "}):
            with self.subTest(verdict=verdict):
                self.blocked("verdict", verdict=verdict)
        self.assertEqual((self.calls, self.fence.called), ([], False))

    def test_stale_sha_and_moved_dev_block(self):
        newer = commit(self.task, lib__y_py="y=1\n")
        self.blocked("stale", sha=self.sha)
        self.sha = newer
        commit(self.dev, OTHER="dev moved\n")
        g(self.dev, "push", "-q", "origin", "dev")
        self.blocked("stale: origin/dev moved")

    def test_dirty_worktree_and_missing_regression_test_block(self):
        (self.task / "scratch").write_text("x")
        self.blocked("uncommitted")
        (self.task / "scratch").unlink()
        g(self.dev, "worktree", "add", "-q", "-b", "task/y", str(self.base / "y"))
        only_lib = commit(self.base / "y", lib__z_py="z=1\n")
        self.blocked("no regression test", branch="task/y", sha=only_lib)

    def test_fence_failure_blocks_before_running_anything(self):
        self.fence.side_effect = RuntimeError("lease expired")
        self.blocked("fence refused: lease expired")
        self.assertEqual(self.calls, [])

    def test_red_regression_test_or_review_blocks(self):
        self.test_code = 1
        self.blocked("exit 1")
        self.test_code, self.review_code = 0, 3
        self.blocked("change review failed \\(exit 3\\)")


class Heartbeat(unittest.TestCase):
    def test_fence_failure_stops_running_child(self):
        with mock.patch.object(cq, "HEARTBEAT", 0.05), self.assertRaisesRegex(cq.Blocked, "fence refused: stale"):
            cq.run([sys.executable, "-c", "import time; time.sleep(60)"], ".", mock.Mock(side_effect=RuntimeError("stale")))


if __name__ == "__main__":
    unittest.main()
