#!/usr/bin/env python3
"""End-to-end checks for megai-deliver against a bare "remote" and real worktrees.

    python3 -m unittest tests.megai_deliver
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/megai_deliver.py"
TASK = "task/demo"

# The hook moves remote dev from a second clone, as another session pushing at the same
# moment would. It runs only on pushes to dev; `once` limits it to the first one.
MOVE_DEV_HOOK = """#!/bin/sh
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX
read -r _local _sha remote_ref _rest || exit 0
[ "$remote_ref" = refs/heads/dev ] || exit 0
if [ "{mode}" = once ] && [ -e "{marker}" ]; then exit 0; fi
n=$(cat "{marker}" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{marker}"
other="{other}-$n"
git clone -q -b dev "{remote}" "$other" || exit 1
echo "other $n" > "$other/other-$n.txt"
git -C "$other" add . && git -C "$other" commit -qm "other session $n" && git -C "$other" push -q origin dev
exit 0
"""


class DeliverTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        home = self.base / "home"
        home.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        (home / ".gitconfig").write_text("[init]\n\tdefaultBranch = dev\n[advice]\n\tdetachedHead = false\n")
        self.remote = self.base / "remote.git"
        self.git(self.base, "init", "-q", "--bare", "-b", "dev", str(self.remote))
        seed = self.base / "seed"
        self.git(self.base, "clone", "-q", str(self.remote), str(seed))
        (seed / "app.txt").write_text("one\n")
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-qm", "seed")
        self.git(seed, "push", "-q", "origin", "HEAD:refs/heads/dev", "HEAD:refs/heads/main")
        self.repo = self.base / "repo"
        self.git(self.base, "clone", "-q", "-b", "dev", str(self.remote), str(self.repo))
        self.wt = self.base / "wt-demo"
        self.git(self.repo, "worktree", "add", "-q", "-b", TASK, str(self.wt), "origin/dev")
        (self.wt / "feature.txt").write_text("feature\n")
        self.git(self.wt, "add", ".")
        self.git(self.wt, "commit", "-qm", "feature")
        self.git(self.wt, "push", "-q", "-u", "origin", TASK)

    def git(self, cwd, *args):
        result = subprocess.run(["git", "-C", str(cwd), *args], env=self.env, text=True,
                                capture_output=True, timeout=60, check=False)
        if result.returncode:
            self.fail(f"git {' '.join(args)} failed: {result.stderr}")
        return result.stdout.strip()

    def remote_sha(self, branch):
        return self.git(self.remote, "rev-parse", f"refs/heads/{branch}")

    def deliver(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.wt, env=self.env,
                              text=True, capture_output=True, timeout=120, check=False)

    def push_to_remote_dev(self, name, content):
        other = self.base / f"other-{name}"
        self.git(self.base, "clone", "-q", "-b", "dev", str(self.remote), str(other))
        (other / name).write_text(content)
        self.git(other, "add", ".")
        self.git(other, "commit", "-qm", f"remote {name}")
        self.git(other, "push", "-q", "origin", "dev")

    def install_hook(self, mode):
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text(MOVE_DEV_HOOK.format(mode=mode, marker=self.base / "hook-count",
                                             other=self.base / "hook-other", remote=self.remote))
        hook.chmod(0o755)

    def test_happy_path_with_main_delivers_and_cleans_up(self):
        self.push_to_remote_dev("upstream.txt", "upstream\n")  # forces a real rebase
        result = self.deliver("--main", TASK)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha = self.remote_sha("dev")
        self.assertEqual(self.remote_sha("main"), sha)
        self.assertEqual(self.git(self.repo, "rev-parse", "dev"), sha)
        self.assertEqual(self.git(self.remote, "show", f"{sha}:feature.txt"), "feature")
        self.assertEqual(self.git(self.remote, "show", f"{sha}:upstream.txt"), "upstream")
        self.assertEqual(result.stdout.strip().splitlines()[-1], f"delivered {sha} dev,main cleanup:ok")
        self.assertFalse(self.wt.exists())
        self.assertEqual(self.git(self.repo, "branch", "--list", TASK), "")
        self.assertEqual(self.git(self.remote, "branch", "--list", TASK), "")

    def test_keep_leaves_worktree_and_branches(self):
        result = self.deliver("--keep", TASK, cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha = self.remote_sha("dev")
        self.assertEqual(result.stdout.strip().splitlines()[-1], f"delivered {sha} dev cleanup:kept")
        self.assertNotEqual(self.remote_sha("main"), sha)
        self.assertTrue(self.wt.exists())
        self.assertNotEqual(self.git(self.remote, "branch", "--list", TASK), "")

    def test_branch_without_worktree_is_rebased_in_a_private_one(self):
        self.git(self.repo, "worktree", "remove", str(self.wt))
        self.push_to_remote_dev("upstream.txt", "upstream\n")
        result = self.deliver(TASK, cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha = self.remote_sha("dev")
        self.assertEqual(self.git(self.remote, "show", f"{sha}:feature.txt"), "feature")
        self.assertEqual(self.git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)
        self.assertEqual(self.git(self.repo, "branch", "--list", TASK), "")

    def test_dirty_task_worktree_is_refused(self):
        before = self.remote_sha("dev")
        (self.wt / "feature.txt").write_text("unsaved\n")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 2)
        self.assertIn("uncommitted", result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)
        self.assertTrue(self.wt.exists())

    def test_option_like_remote_is_refused(self):
        before = self.remote_sha("dev")
        result = self.deliver("--remote=--force", TASK)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("not a configured remote", result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_missing_branch_is_refused(self):
        result = self.deliver("task/nope")
        self.assertEqual(result.returncode, 2)
        self.assertIn("task/nope", result.stderr)

    def test_dirty_dev_checkout_that_blocks_prints_wip_fallback(self):
        before = self.remote_sha("dev")
        (self.repo / "feature.txt").write_text("local scratch\n")  # untracked, would be overwritten
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("switch -c wip/", result.stderr)
        self.assertIn("switch dev", result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)
        self.assertEqual((self.repo / "feature.txt").read_text(), "local scratch\n")

    def test_ignored_file_at_incoming_path_is_refused(self):
        before = self.remote_sha("dev")
        (self.repo / ".git/info/exclude").write_text("feature.txt\n")
        (self.repo / "feature.txt").write_text("ignored local\n")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)
        self.assertEqual((self.repo / "feature.txt").read_text(), "ignored local\n")

    def test_follow_tags_does_not_publish_local_tags(self):
        self.git(self.repo, "config", "push.followTags", "true")
        self.git(self.wt, "tag", "-a", "v9.9.9", "-m", "local only")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git(self.remote, "tag", "--list"), "")

    def test_remote_task_branch_with_undelivered_commits_is_kept(self):
        other = self.base / "other-task"
        self.git(self.base, "clone", "-q", "-b", TASK, str(self.remote), str(other))
        (other / "late.txt").write_text("late\n")
        self.git(other, "add", ".")
        self.git(other, "commit", "-qm", "late remote commit")
        self.git(other, "push", "-q", "origin", TASK)
        late = self.remote_sha(TASK)
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
        self.assertIn("not delivered", result.stderr + result.stdout)
        self.assertEqual(self.remote_sha(TASK), late)

    def test_rebase_conflict_stops_with_exit_3(self):
        (self.wt / "app.txt").write_text("task side\n")
        self.git(self.wt, "commit", "-qam", "task edits app")
        self.push_to_remote_dev("app.txt", "remote side\n")
        before = self.remote_sha("dev")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("app.txt", result.stderr)
        self.assertIn("rebase --continue", result.stderr)
        rebase_dir = Path(self.git(self.wt, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge"))
        self.assertTrue(rebase_dir.is_dir(), "rebase must be left in progress")
        self.assertEqual(self.remote_sha("dev"), before)

    def test_remote_dev_moving_before_push_gets_one_retry(self):
        self.install_hook("once")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha = self.remote_sha("dev")
        self.assertEqual(self.git(self.remote, "show", f"{sha}:other-1.txt"), "other 1")
        self.assertEqual(self.git(self.remote, "show", f"{sha}:feature.txt"), "feature")
        self.assertIn("retry", result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], f"delivered {sha} dev cleanup:ok")

    def test_remote_dev_moving_twice_gives_up(self):
        self.install_hook("always")
        result = self.deliver(TASK)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertEqual((self.base / "hook-count").read_text().strip(), "2")
        self.assertTrue(self.wt.exists())
        self.assertNotIn("delivered", result.stdout)


if __name__ == "__main__":
    unittest.main()
