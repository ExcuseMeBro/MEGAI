#!/usr/bin/env python3
"""End-to-end checks for megai-deliver against a bare "remote" and real worktrees.

    python3 -m unittest tests.megai_deliver
"""
import fcntl
import hashlib
import os
import select
import signal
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
# The second clone belongs to an independent session, not this push's -c options.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX GIT_CONFIG_PARAMETERS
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

    def factory(self, *command, sha=None):
        return self.deliver("--factory", sha or self.git(self.wt, "rev-parse", "HEAD"),
                            TASK, "--verify", *command, cwd=self.repo)

    def test_factory_pins_enrolled_push_destination_even_during_verification(self):
        old = self.remote_sha("dev")
        other = self.base / "other.git"
        self.git(self.base, "clone", "-q", "--bare", str(self.remote), str(other))
        expected = hashlib.sha256(os.fsencode(self.remote)).hexdigest()
        head = self.git(self.wt, "rev-parse", "HEAD")
        pin = ["--factory-origin", expected, "--factory", head, TASK, "--verify"]
        failed = self.deliver(*pin, "git", "remote", "set-url", "--push", "origin", str(other))
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("destination changed", failed.stderr)
        self.assertEqual(self.remote_sha("dev"), old)
        self.assertEqual(self.git(other, "rev-parse", "dev"), old)
        self.git(self.repo, "remote", "set-url", "--push", "origin", str(self.remote))
        self.assertEqual(self.deliver(*pin, "true").returncode, 0)
        self.assertEqual(self.remote_sha("dev"), head)

    def test_factory_checks_combined_tree_under_shared_lock(self):
        self.push_to_remote_dev("upstream.txt", "upstream\n")
        before = self.remote_sha("dev")
        stale = self.factory(sys.executable, "-c", "raise AssertionError()")
        self.assertEqual(stale.returncode, 2, stale.stderr)
        self.assertIn("stale Factory", stale.stderr)
        self.assertEqual(self.remote_sha("dev"), before)
        # This task is already published. Keep that tip reachable for safe cleanup.
        self.git(self.wt, "merge", "-q", "--no-edit", "origin/dev")
        reviewed = self.git(self.wt, "rev-parse", "HEAD")
        result = self.factory(sys.executable, "-c", """
import fcntl, sys
from pathlib import Path
assert Path("feature.txt").read_text().strip() == "feature"
assert Path("upstream.txt").read_text().strip() == "upstream"
with open(sys.argv[1], 'a') as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(0)
    sys.exit(9)
""", str(self.repo / ".git/megai-deliver.lock"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Factory check passed: {reviewed}", result.stderr)
        self.assertEqual(self.remote_sha("dev"), reviewed)
        self.assertFalse(self.wt.exists())

    def test_factory_failure_keeps_branch_and_never_pushes(self):
        before = self.remote_sha("dev")
        for command, code in [([], 2), (["not-a-real-megai-command"], 4),
                              ([sys.executable, "-c", "raise SystemExit(7)"], 4)]:
            with self.subTest(command=command):
                result = self.factory(*command)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(self.remote_sha("dev"), before)
                self.assertTrue(self.wt.exists())
        self.assertEqual(self.factory("true", sha=before).returncode, 2)
        tip = self.git(self.wt, "rev-parse", "HEAD")
        main = self.deliver("--main", "--factory", tip, TASK, "--verify", "true")
        self.assertEqual(main.returncode, 2, main.stderr)
        self.assertIn("dev only", main.stderr)
        self.assertEqual(self.remote_sha("main"), before)
        self.assertEqual(self.deliver(TASK, "--verify", "true").returncode, 2)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_refuses_hidden_changes(self):
        before = self.remote_sha("dev")
        self.git(self.wt, "update-index", "--assume-unchanged", "feature.txt")
        (self.wt / "feature.txt").write_text("not committed\n")
        result = self.factory("true")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_checks_test_guard_on_pinned_range(self):
        self.push_to_remote_dev("test_calc.py", "def test_calc(): assert 2 + 2 == 4\n")
        before = self.remote_sha("dev")
        self.git(self.wt, "fetch", "origin")
        self.git(self.wt, "merge", "--no-edit", "origin/dev")
        self.git(self.wt, "rm", "test_calc.py")
        self.git(self.wt, "commit", "-qm", "remove regression coverage")
        result = self.factory("true")
        self.assertIn("megai-test-guard", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_refuses_ancestor_advance(self):
        mid = self.git(self.wt, "rev-parse", "HEAD")
        self.git(self.wt, "commit", "--allow-empty", "-qm", "tip")
        result = self.factory("git", "push", "origin", f"{mid}:refs/heads/dev")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.remote_sha("dev"), mid)

    def test_factory_never_recreates_deleted_dev(self):
        result = self.factory("git", "-C", str(self.remote), "update-ref", "-d", "refs/heads/dev")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.git(self.remote, "branch", "--list", "dev"), "")

    def test_factory_does_not_merge_into_switched_main(self):
        before = self.remote_sha("main")
        tip = self.git(self.wt, "rev-parse", "HEAD")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text("#!/bin/sh\ngit switch -q main\n")
        hook.chmod(0o755)
        result = self.factory("true")
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertEqual(self.remote_sha("dev"), tip)
        self.assertEqual(self.git(self.repo, "rev-parse", "main"), before)

    def test_factory_refuses_unstaged_dev_collision(self):
        before = self.remote_sha("dev")
        (self.repo / "app.txt").write_text("private")
        (self.wt / "app.txt").write_text("planned")
        self.git(self.wt, "commit", "-qam", "update app")
        result = self.factory("true")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_drains_cancelled_verifier(self):
        before = self.remote_sha("dev")
        tip = self.git(self.wt, "rev-parse", "HEAD")
        command = """
import signal, sys, time
from pathlib import Path
def drain(*args):
    time.sleep(.15)
    Path(sys.argv[1]).touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, drain)
print('ready', flush=True)
time.sleep(2)
"""
        marker = self.base / "drained"
        with subprocess.Popen([sys.executable, str(SCRIPT), "--factory", tip, TASK, "--verify",
                               sys.executable, "-c", command, str(marker)], cwd=self.repo,
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            self.assertTrue(select.select([proc.stdout], [], [], 10)[0])
            self.assertEqual(proc.stdout.readline().strip(), "ready")
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=10)
            self.assertNotEqual(proc.returncode, 0, err)
            self.assertTrue(marker.exists(), err)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_requires_own_checkout(self):
        before = self.remote_sha("dev")
        reviewed = self.git(self.wt, "rev-parse", "HEAD")
        self.git(self.repo, "worktree", "remove", str(self.wt))
        result = self.factory("true", sha=reviewed)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("own worktree", result.stderr)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_rejects_dirty_or_switched_checkout_after_check(self):
        before = self.remote_sha("dev")
        dirty = self.factory(sys.executable, "-c", "open('scratch', 'w').close()")
        self.assertEqual(dirty.returncode, 2, dirty.stderr)
        (self.wt / "scratch").unlink()
        switched = self.factory("git", "switch", "-c", "task/other")
        self.assertEqual(switched.returncode, 2, switched.stderr)
        self.assertEqual(self.remote_sha("dev"), before)

    def test_factory_does_not_reuse_success_after_push_race(self):
        self.install_hook("once")
        result = self.factory(sys.executable, "-c", "print('verified once')")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("requeue", result.stderr)
        self.assertEqual(result.stdout.strip(), "verified once")
        self.assertEqual(self.git(self.remote, "ls-tree", "--name-only", "dev"), "app.txt\nother-1.txt")
        self.assertTrue(self.wt.exists())

    def test_factory_rejects_rollback_of_exact_reviewed_base_while_queued(self):
        previous = self.remote_sha("dev")
        self.git(self.wt, "push", "-q", "origin", "HEAD:dev")
        base = self.remote_sha("dev")
        self.git(self.wt, "commit", "--allow-empty", "-qm", "reviewed")
        tip = self.git(self.wt, "rev-parse", "HEAD")
        marker = self.base / "ran"
        with (self.repo / ".git/megai-deliver.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with subprocess.Popen([sys.executable, str(SCRIPT), "--factory", tip, "--factory-base", base,
                                   TASK, "--verify", "touch", str(marker)], cwd=self.wt, env=self.env,
                                  stderr=subprocess.PIPE, text=True) as proc:
                try:
                    self.assertTrue(select.select([proc.stderr], [], [], 10)[0])
                    self.assertIn("waiting", proc.stderr.readline())
                    self.git(self.remote, "update-ref", "refs/heads/dev", previous, base)
                    # Another checkout fetched the rollback before our queued verifier.
                    self.git(self.repo, "fetch", "-q", "origin")
                    self.assertEqual(self.git(self.repo, "rev-parse", "origin/dev"), previous)
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                _, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 2, err)
                self.assertIn("stale Factory", err)
                self.assertFalse(marker.exists())
                self.assertEqual(self.remote_sha("dev"), previous)

    def test_waiting_factory_fetches_after_other_delivery(self):
        reviewed = self.git(self.wt, "rev-parse", "HEAD")
        with (self.repo / ".git/megai-deliver.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with subprocess.Popen([sys.executable, str(SCRIPT), "--factory", reviewed,
                                   TASK, "--verify", "true"], cwd=self.wt, env=self.env,
                                  stderr=subprocess.PIPE, text=True) as proc:
                try:
                    self.assertTrue(select.select([proc.stderr], [], [], 10)[0])
                    self.assertIn("waiting", proc.stderr.readline())
                    self.push_to_remote_dev("first.txt", "first")
                    first = self.remote_sha("dev")
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                _, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 2, err)
                self.assertIn("stale Factory", err)
                self.assertEqual(self.remote_sha("dev"), first)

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
