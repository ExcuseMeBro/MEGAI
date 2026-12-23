#!/usr/bin/env python3
"""Deliver a finished task branch to dev (and optionally main), then clean up.

    megai-deliver [--main] [--remote origin] [--keep] <task-branch>
    megai-deliver --factory REVIEWED_SHA task/name --verify COMMAND [ARG ...]

Calls in one Git checkout family serialize. Factory requires an existing worktree,
a reviewed commit already containing remote dev and a successful final check on
that exact commit. A new upstream requires a fresh candidate, never a blind retry.

Runs from anywhere inside the repository and replaces the manual delivery steps:
fetch, rebase the task branch on <remote>/dev, fast-forward dev in the checkout that
has it, push dev (one retry from fetch when remote dev moved), optionally push the same
SHA to main, verify both with `git merge-base --is-ancestor`, then remove the task
worktree and delete the branch locally and on the remote. Nothing is ever forced.

The SHA is pushed before the local dev checkout is fast-forwarded to it, so a push that
loses a race leaves local dev untouched and the retry can still fast-forward.

Exit codes: 0 delivered, 2 refused before any push, 3 rebase conflict (left in
progress), 4 git failure or timeout, 5 delivered but cleanup failed.
"""
import argparse
import datetime
import fcntl
import os
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

NETWORK_TIMEOUT = 120
LOCAL_TIMEOUT = 600
PROTECTED = {"dev", "main", "master"}


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def log(message):
    print(f"megai-deliver: {message}", file=sys.stderr, flush=True)


def git(cwd, *args, network=False, check=True):
    """Run git; network calls get a 120 s budget and never wait on a credential prompt."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"} if network else None
    timeout = NETWORK_TIMEOUT if network else LOCAL_TIMEOUT
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], text=True, capture_output=True,
                                timeout=timeout, env=env, check=False)
    except subprocess.TimeoutExpired:
        raise Stop(4, f"git {' '.join(args)} timed out after {timeout} s in {cwd}") from None
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise Stop(4, f"git {' '.join(args)} failed in {cwd}:\n{detail}")
    return result


def out(cwd, *args, **kwargs):
    raw = git(cwd, *args, **kwargs).stdout
    return raw if "-z" in args else raw.strip()


def worktrees(cwd):
    """Map branch name -> worktree path; the first entry is the main worktree."""
    found, path = {}, None
    for line in out(cwd, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
        elif line.startswith("branch refs/heads/") and path is not None:
            found[line[len("branch refs/heads/"):]] = path
    return found


def dirty_paths(checkout):
    """Paths with uncommitted changes, untracked files included (rename sources too)."""
    raw = out(checkout, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    paths, entries = set(), iter(raw.split("\0"))
    for entry in entries:
        if not entry:
            continue
        paths.add(entry[3:])
        if entry[0] in "RC":
            paths.add(next(entries, ""))
    return paths


def ignored_paths(checkout, paths):
    """Ignored (untracked) files at the given paths: a fast-forward would overwrite them."""
    if not paths:
        return set()
    raw = out(checkout, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *sorted(paths))
    return set(raw.split("\0")) - {""}


def operation_in_progress(checkout):
    for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD"):
        if Path(out(checkout, "rev-parse", "--path-format=absolute", "--git-path", name)).exists():
            return name
    return None


def wip_fallback(dev_checkout, task, remote, sha, blocked):
    slug = task.removeprefix("task/").replace("/", "-")
    wip = f"wip/{datetime.date.today():%Y-%m-%d}-{slug}"
    c = f"git -C {dev_checkout}"
    return (f"the dev checkout {dev_checkout} has uncommitted changes the fast-forward would overwrite: "
            f"{', '.join(sorted(blocked))}\n"
            f"Save them on a wip/ branch, then rerun megai-deliver {task}:\n"
            f"  {c} switch -c {wip}\n"
            f"  {c} add -A\n"
            f"  {c} commit -m \"WIP: auto-saved uncommitted changes\"\n"
            f"  {c} switch dev\n"
            f"Or leave that checkout alone and push the tip directly: git push {remote} {sha}:refs/heads/dev")


def rebase(task_checkout, task, remote):
    result = git(task_checkout, "rebase", f"{remote}/dev", check=False)
    if result.returncode == 0:
        return
    conflicts = out(task_checkout, "diff", "--name-only", "--diff-filter=U")
    if operation_in_progress(task_checkout) in ("rebase-merge", "rebase-apply"):
        raise Stop(3, f"rebase of {task} on {remote}/dev stopped on conflicts in {task_checkout}:\n"
                      + "".join(f"  {path}\n" for path in conflicts.splitlines())
                      + f"Resolve them, `git add` each file and run `git -C {task_checkout} rebase --continue`"
                        f" (or `git rebase --abort`), run the tests, then rerun megai-deliver {task}.")
    raise Stop(4, f"git rebase {remote}/dev failed in {task_checkout}:\n{(result.stderr or result.stdout).strip()}")


def sha_of(cwd, ref):
    return out(cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)


def is_ancestor(cwd, ancestor, descendant):
    return git(cwd, "merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


def push_guard(checkout, base, sha, factory, origin):
    """Add a one-push hook alongside existing hooks; never replace or skip them."""
    module = "extensions/megai-test-guard/guard.mjs"
    guard = Path(__file__).resolve().parents[1] / "pi-config/agent" / module
    if not guard.is_file():
        guard = Path.home() / ".pi/agent" / module
    if not factory and not guard.is_file():
        return []  # Legacy standalone installation without MEGAI.
    # Git will compare the advertised old ID again on the server. This also rejects
    # deletion or an intervening fast-forward without authorising a force push.
    check = """
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
const [module, base, head, origin, , url] = process.argv.slice(1);
if (origin && (!url || createHash('sha256').update(url).digest('hex') !== origin)) {
  console.error('delivery destination changed; requeue');
  process.exit(1);
}
const lines = readFileSync(0, 'utf8').trim().split('\\n');
const [, src, ref, old] = lines[0].split(' ');
if (lines.length !== 1 || src !== head || ref !== 'refs/heads/dev' || old !== base) {
  console.error('delivery base changed; requeue');
  process.exit(1);
}
(await import(module)).checkDelivery(base, head);
"""
    command = shlex.join(["node", "--input-type=module", "-e", check, guard.as_uri(), base, sha, origin or ""])
    flags = ["-c", "hook.megai-pin.event=pre-push", "-c", f"hook.megai-pin.command={command}"]
    if "megai-pin" not in out(checkout, *flags, "hook", "list", "pre-push", check=False).splitlines():
        raise Stop(2, "need Git with configured pre-push hook support for guarded delivery")
    return flags


def run_suite(checkout, command, lock_fd):
    child = None
    interrupted = None

    def forward(signum, _frame):
        nonlocal interrupted
        interrupted = signum
        if child is not None:
            try:
                os.killpg(child.pid, signum)
            except ProcessLookupError:
                pass

    previous = {s: signal.signal(s, forward) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        # The foreground verifier and forked slot guardian share the lease even if
        # the launcher dies. Give supervising wrappers time to drain on cancellation.
        with subprocess.Popen(command, cwd=checkout, stdin=subprocess.DEVNULL,
                              pass_fds=(lock_fd,), start_new_session=True) as child:
            if interrupted:
                forward(interrupted, None)
            try:
                code = child.wait(timeout=3600)
            except subprocess.TimeoutExpired:
                forward(signal.SIGTERM, None)
                try:
                    child.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    forward(signal.SIGKILL, None)
                raise
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Stop(4, f"Factory check could not complete ({type(exc).__name__}); not pushed") from None
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if interrupted or code:
        raise Stop(4, f"Factory check interrupted or exited {code}; not pushed")


def verify_candidate(checkout, task, sha, command, lock_fd):
    def check_tip():
        if (sha_of(checkout, "HEAD") != sha or
                out(checkout, "symbolic-ref", "-q", "HEAD", check=False) != f"refs/heads/{task}" or
                dirty_paths(checkout) or operation_in_progress(checkout) or
                any(p and (p[0].islower() or p[0] == "S")
                    for p in out(checkout, "ls-files", "-v", "-z").split("\0"))):
            raise Stop(2, "Factory candidate changed or dirty; review the current task before delivery")

    check_tip()
    log(f"Factory checking {sha} in {checkout}")
    run_suite(checkout, command, lock_fd)
    check_tip()
    log(f"Factory check passed: {sha}")


def deliver_dev(task, task_checkout, dev_checkout, remote, reviewed, verify, lock_fd, origin, reviewed_base):
    """Push a pinned SHA. Only ordinary deliveries may rebase or retry."""
    for attempt in (1, 2):
        upstream = f"refs/remotes/{remote}/dev"
        if reviewed is not None:
            git(dev_checkout, "fetch", remote, f"refs/heads/dev:{upstream}", network=True)
        else:
            git(dev_checkout, "fetch", remote, network=True)
        base = sha_of(dev_checkout, upstream)
        if not base:
            raise Stop(2, f"{remote}/dev does not exist")
        if reviewed is None:
            rebase(task_checkout, task, remote)
        sha = sha_of(dev_checkout, f"refs/heads/{task}")
        if reviewed is not None:
            if (reviewed_base is not None and base != reviewed_base) or not sha or sha != reviewed or not is_ancestor(dev_checkout, base, sha):
                raise Stop(2, f"stale Factory candidate: sync {task} with {remote}/dev, review the new SHA and requeue")
            verify_candidate(task_checkout, task, sha, verify, lock_fd)
            if (out(dev_checkout, "symbolic-ref", "-q", "HEAD", check=False) != "refs/heads/dev" or
                    operation_in_progress(dev_checkout)):
                raise Stop(2, "dev checkout changed during verification; not pushed")
        else:
            git(dev_checkout, "merge", "--ff-only", "--quiet", f"{remote}/dev", check=False)
        if not is_ancestor(dev_checkout, "dev", sha):
            raise Stop(2, f"local dev in {dev_checkout} has commits that are not on {remote}/dev "
                          f"(see `git -C {dev_checkout} log {remote}/dev..dev`); push or move them first")
        changed = set(out(dev_checkout, "diff", "--name-only", "-z", "dev", sha).split("\0")) - {""}
        blocked = changed & (dirty_paths(dev_checkout) | ignored_paths(dev_checkout, changed))
        if blocked:
            if reviewed is not None:
                raise Stop(2, f"save conflicting changes in {dev_checkout} on a wip/ branch, then requeue Factory")
            raise Stop(2, wip_fallback(dev_checkout, task, remote, sha, blocked))
        if origin and len(out(dev_checkout, "remote", "get-url", "--push", "--all", remote).splitlines()) != 1:
            raise Stop(2, "delivery destination changed; require a single push URL")
        flags = push_guard(dev_checkout, base, sha, reviewed is not None, origin)
        pushed = git(dev_checkout, *flags, "push", "--no-follow-tags", remote, f"{sha}:refs/heads/dev",
                     network=True, check=False)
        if pushed.returncode == 0:
            if out(dev_checkout, "symbolic-ref", "-q", "HEAD", check=False) != "refs/heads/dev":
                raise Stop(5, f"pushed {sha} to {remote}/dev; checkout switched, reconcile dev and clean up")
            git(dev_checkout, "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", sha)
            return sha
        git(dev_checkout, "fetch", remote, network=True)
        if reviewed is not None and "delivery base changed; requeue" in pushed.stderr:
            raise Stop(2, f"{remote}/dev moved or disappeared; review and requeue")
        if sha_of(dev_checkout, upstream) == base:
            raise Stop(4, f"git push {remote} dev failed:\n{(pushed.stderr or pushed.stdout).strip()}")
        if reviewed is not None:
            raise Stop(2, f"{remote}/dev moved; sync, review the new SHA and requeue Factory delivery")
        if attempt == 1:
            log(f"{remote}/dev moved while pushing; retry 1/1 from fetch")
    raise Stop(4, f"{remote}/dev moved again during the retry; {task} was not delivered, rerun megai-deliver {task}")


def cleanup(task, task_checkout, dev_checkout, remote, pre_tip=None):
    problems = []
    if task_checkout is not None and Path(task_checkout).exists():
        if Path(task_checkout).resolve() == Path(dev_checkout).resolve():
            problems.append(f"{task} is checked out in the dev checkout; not removing it")
        else:
            result = git(dev_checkout, "worktree", "remove", str(task_checkout), check=False)
            if result.returncode:
                problems.append(f"git worktree remove {task_checkout}: {result.stderr.strip()}")
    if not problems:
        # A pushed task branch tracks its pre-rebase remote copy, which `branch -d` would
        # compare against; unset it so -d checks the dev HEAD that now contains the SHA.
        git(dev_checkout, "branch", "--unset-upstream", task, check=False)
        result = git(dev_checkout, "branch", "-d", task, check=False)
        if result.returncode:
            problems.append(f"git branch -d {task}: {result.stderr.strip()}")
    listed = git(dev_checkout, "ls-remote", "--exit-code", "--heads", remote, f"refs/heads/{task}",
                 network=True, check=False)
    remote_tip = listed.stdout.split()[0] if listed.returncode == 0 and listed.stdout.split() else ""
    if listed.returncode == 0 and not (remote_tip and any(t and is_ancestor(dev_checkout, remote_tip, t) for t in (pre_tip or ()))):
        problems.append(f"{remote}/{task} has commits that were not delivered ({remote_tip[:12] or '?'}); kept it")
    elif listed.returncode == 0:
        result = git(dev_checkout, "push", "--no-follow-tags", remote, "--delete", task, network=True, check=False)
        if result.returncode:
            problems.append(f"git push {remote} --delete {task}: {result.stderr.strip()}")
    elif listed.returncode != 2:
        problems.append(f"git ls-remote {remote}: {listed.stderr.strip()}")
    return problems


def run(args):
    if args.task in PROTECTED or not args.task.strip():
        raise Stop(2, f"refusing to deliver {args.task!r}: pass the task branch, e.g. task/<slug>")
    probe = git(Path.cwd(), "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if probe.returncode:
        raise Stop(2, "not inside a git repository")
    # Linked worktrees share this directory. Lock before inspecting branch ownership,
    # and hold through confirmation and cleanup. The kernel releases it on exit.
    lock = Path(probe.stdout.strip()) / "megai-deliver.lock"

    def expired(*_):
        raise Stop(4, "delivery queue timed out; no changes made")

    with lock.open("a") as handle:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.alarm(3600)
        try:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("waiting for the repository delivery queue")
                fcntl.flock(handle, fcntl.LOCK_EX)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        return deliver_locked(args, handle.fileno())


def deliver_locked(args, lock_fd):
    here = Path.cwd()
    # The remote lands in `git push <remote> ...` argv; only a configured remote name may
    # get there (`--remote=--force` must never become a force push).
    if args.remote.startswith("-") or args.remote not in out(here, "remote").splitlines():
        raise Stop(2, f"{args.remote!r} is not a configured remote of this repository")
    if not sha_of(here, f"refs/heads/{args.task}"):
        raise Stop(2, f"branch {args.task} does not exist")
    trees = worktrees(here)
    dev_checkout = trees.get("dev")
    if dev_checkout is None:
        raise Stop(2, "no checkout has dev checked out; create one (`git worktree add <path> dev`) and rerun")
    if operation_in_progress(dev_checkout):
        raise Stop(2, f"the dev checkout {dev_checkout} has a merge or rebase in progress; finish it first")
    task_checkout, temporary = trees.get(args.task), False
    if args.factory is not None and task_checkout is None:
        raise Stop(2, "Factory requires the task's own worktree")
    if task_checkout is not None:
        dirty = dirty_paths(task_checkout)
        if dirty:
            raise Stop(2, f"the task worktree {task_checkout} has uncommitted changes: "
                          f"{', '.join(sorted(dirty)[:10])}\nCommit them on {args.task} and rerun.")
        busy = operation_in_progress(task_checkout)
        if busy:
            raise Stop(2, f"the task worktree {task_checkout} has {busy} in progress; finish it first")
    else:
        # No worktree holds the branch: rebase it in a private one. It is removed after
        # delivery and left in place on a conflict so the rebase can be finished there.
        temporary = True
        task_checkout = Path(tempfile.mkdtemp(prefix="megai-deliver-")) / "task"
        git(dev_checkout, "worktree", "add", "--quiet", str(task_checkout), args.task)

    pre_tip = sha_of(dev_checkout, f"refs/heads/{args.task}")
    sha = deliver_dev(args.task, task_checkout, dev_checkout, args.remote, args.factory, args.verify, lock_fd,
                      args.factory_origin, args.factory_base)
    log(f"pushed {sha} to {args.remote}/dev")
    targets = ["dev"]
    if args.main:
        pushed = git(dev_checkout, "push", "--no-follow-tags", args.remote, f"{sha}:refs/heads/main", network=True, check=False)
        if pushed.returncode:
            raise Stop(4, f"{sha} is on {args.remote}/dev, but the push to main was rejected (main is not an "
                          f"ancestor, or a hook refused); nothing was forced:\n{pushed.stderr.strip()}")
        targets.append("main")
    git(dev_checkout, "fetch", args.remote, network=True)
    for branch in targets:
        if not is_ancestor(dev_checkout, sha, f"refs/remotes/{args.remote}/{branch}"):
            raise Stop(4, f"verification failed: {sha} is not an ancestor of {args.remote}/{branch}")

    if args.keep:
        status, code = "kept", 0
        if temporary:
            git(dev_checkout, "worktree", "remove", str(task_checkout), check=False)
    else:
        problems = cleanup(args.task, task_checkout, dev_checkout, args.remote, (pre_tip, sha))
        for problem in problems:
            log(f"cleanup: {problem}")
        status, code = ("failed", 5) if problems else ("ok", 0)
    if temporary and not task_checkout.exists():
        task_checkout.parent.rmdir()
    print(f"delivered {sha} {','.join(targets)} cleanup:{status}", flush=True)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(prog="megai-deliver", allow_abbrev=False, description=__doc__.split("\n\n")[0])
    parser.add_argument("--main", action="store_true", help="also push the same SHA to main (never forced)")
    parser.add_argument("--remote", default="origin", help="remote to deliver to (default: origin)")
    parser.add_argument("--keep", action="store_true", help="keep the task worktree and branches")
    parser.add_argument("task", help="task branch, e.g. task/<slug>")
    parser.add_argument("--factory", metavar="REVIEWED_SHA", help="require exact reviewed task tip on current dev")
    parser.add_argument("--factory-base", metavar="SHA", help="require the exact reviewed dev base under the lock")
    parser.add_argument("--factory-origin", metavar="SHA256", help="pin the authorized Factory push URL digest")
    parser.add_argument("--verify", nargs=argparse.REMAINDER, help="final test argv in task worktree (must come last)")
    args = parser.parse_args(argv)
    if args.factory_base is not None and not args.factory:
        parser.error("--factory-base requires --factory")
    if args.factory_origin is not None and (not args.factory or len(args.factory_origin) != 64 or
                                            any(c not in "0123456789abcdef" for c in args.factory_origin)):
        parser.error("--factory-origin requires --factory and a lowercase SHA-256 digest")
    if args.factory is not None:
        if args.main or not args.task.startswith("task/") or not args.verify:
            parser.error("use --factory REVIEWED_SHA task/name --verify COMMAND [ARG ...] (dev only)")
    elif args.verify is not None:
        parser.error("--verify requires --factory REVIEWED_SHA")
    try:
        return run(args)
    except OSError as exc:
        log(f"delivery I/O error: {exc}")
        return 4
    except Stop as stop:
        log(str(stop))
        return stop.code


if __name__ == "__main__":
    sys.exit(main())
