"""Trusted Mac side of megai-dispatch. Invoked by T3 steps, not by either model."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

import captain_quality as quality
import captain_scheduler as scheduler
import captain_resources as resources

ROOT = Path.home() / "PROJECTS/MEGAI"
BOARD = Path.home() / "brokan/brokan.db"
STATE = Path.home() / ".megai/captain"
LEDGER = STATE / "leases.db"
RUN = re.compile("[a-f0-9]{32}")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def command(*args, cwd=ROOT, stdin=None):
    return subprocess.run(args, cwd=cwd, input=stdin, text=True, capture_output=True,
                          check=True, timeout=120).stdout


@contextmanager
def locked(name, *, wait=True):
    with (STATE / (name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def save(path, state):
    payload = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
    require(len(payload) <= 1_000_000, "checkpoint too large")
    with tempfile.NamedTemporaryFile(mode="wb", dir=STATE, delete=False) as file:
        file.write(payload)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)


def preview(plan, cards, host="mac"):
    require(RUN.fullmatch(plan) and host in ("mac", "worker"), "invalid run or host")
    run = json.loads(command("t3", "workflow", "show", plan, "--json"))["run"]
    require(run["runId"] == plan and run["workflow"] == "megai-captain"
            and run["status"] == "completed" and run["version"] == 3, "save a Captain v3 plan first")
    result = run["result"]
    require(set(cards) == {t["id"] for t in result["tasks"]}
            and len(set(cards.values())) == len(cards), "map each task once to a distinct card")
    items = []
    for task in result["tasks"]:
        card = cards[task["id"]]
        row = scheduler.snapshot(BOARD, card)
        require(len(row["title"]) <= 300 and len(row["description"]) <= 6000 and row["status"] == "todo"
                and scheduler._clear(row), "not an eligible todo: " + card)
        approval = dict(card=card, host=host, fingerprint=row["fingerprint"],
                        dependencies=[cards[i] for i in task["dependsOn"]])
        items.append(dict(approval=approval, task=task, title=row["title"],
                          description=row["description"], priority=row["priority"]))
    return dict(root=str(ROOT), plan=plan, goal=result["goal"], acceptance=result["acceptance"],
                host=host, provider="pi/default", items=items)


def authorize(run_id, action, data):
    """Trust the live T3 journal, not a reconstructed request on stdin."""
    journal = json.loads(command("t3", "workflow", "show", run_id, "--json"))
    run = journal["run"]
    require(run["runId"] == run_id and run["workflow"] == "megai-dispatch"
            and run["version"] == 1 and run["status"] == "running", "inactive dispatch")
    steps = {s["name"]: s for s in journal["steps"] if s["status"] == "completed"}

    def confirmed(name, choice):
        return any(re.fullmatch(name + "-[0-9]+", key) and s["kind"] == "ask"
                   and (s["result"] or {}).get("choice") == choice for key, s in steps.items())

    def record(name):
        require(name in steps and steps[name]["kind"] == "step", "missing journal evidence")
        return json.loads(steps[name]["result"])

    require(confirmed("approve", "approve"), "missing approval")
    prefix = f"task-{data['n']}-"
    if action == "acquire":
        require(data["plan"] == record("dashboard"), "approval changed")
    if action in ("stage", "seal", "deliver"):
        expected = record(prefix + ("proposal" if action == "stage" else "verdict"))
        require(expected == {k: v for k, v in data.items() if k != "n"}, "journal mismatch")
    if action == "deliver":
        require(confirmed(prefix + "factory", "deliver"), "missing delivery approval")


def reconcile(path, state):
    # Only non-executing waits can renew an expired grant, and only under the
    # original run lock. claim rechecks board fingerprint, dependencies and host.
    job = state["job"]
    if state.get("batch"):
        cards, lease = scheduler.group(BOARD, LEDGER, path.stem, job["scope"], state["ttl"])
        require(cards == state["batch"] and lease["card"] == job["card"], "wrong group")
        state["lease"] = lease
        save(path, state)
        return
    approval = job["scope"]["item"]["approval"]
    lease = scheduler.claim(BOARD, LEDGER, [approval], path.stem, job["host"], state["ttl"])
    require(lease and lease["card"] == job["card"], "lost reservation")
    state["lease"] = lease
    save(path, state)


def fence(state):
    require(not resources._stopped() and not (STATE / "STOP").exists(), "emergency stop")
    require(not (STATE / (state["lease"]["owner"].split("-")[0] + ".ended")).exists(), "run ended")
    state["lease"] = scheduler.heartbeat(BOARD, LEDGER, state["lease"], state["ttl"])


def acquire(path, state, owner, plan, attempt, n, *, direct=False):
    if state:
        require(state["phase"] == "writer", "inspect the existing checkpoint")
        fence(state)
        return state["job"]
    host = plan["host"]
    command("git", "fetch", "origin", "refs/heads/dev:refs/remotes/origin/dev")
    with locked("admission"):
        base = command("git", "rev-parse", "refs/remotes/origin/dev").strip()
        info = resources.admission(STATE, host, base, attempt, direct=direct)
        if not info["capacity"]:
            return info
        # One active writer per run; parallel runs share admission and card fences.
        pending = [i for i in plan["items"] if scheduler.snapshot(BOARD, i["approval"]["card"])["status"] != "review"]
        if not pending:
            return dict(reason="No remaining approved todo", capacity=0)
        windows = {i["approval"]["card"]: resources.estimate(STATE, i) for i in pending}
        ttl = max(w["max"] for w in windows.values()) + 300
        lease = scheduler.claim(BOARD, LEDGER, [i["approval"] for i in pending], owner, host, ttl)
        if not lease:
            return dict(reason="Card changed, already claimed or dependency pending", capacity=0)
        require(not lease["recovery"], "expired claim: inspect before restarting")
        card = lease["card"]
        item = next(i for i in pending if i["approval"]["card"] == card)
        job = dict(info, card=card, base=base, host=host, provider="pi/default",
                   scope=dict(goal=plan["goal"], acceptance=plan["acceptance"], item=item),
                   window=windows[card])
        state.update(lease=lease, job=job, phase="writer", ttl=ttl, started=time.time())
        if direct:
            state["direct"] = True
        save(path, state)
        return job


def stage(path, state, writer, patch, n):
    fence(state)
    if state["phase"] == "queued-review":
        require(state["writer"] == writer, "writer changed")
        return state["candidate"]
    require(state["phase"] == "writer" and writer and 0 < len(patch.encode()) <= 80000,
            "invalid proposal or interrupted stage; inspect checkpoint")
    job = state["job"]
    name = "captain-" + path.stem
    tree = ROOT.with_name("MEGAI-wt") / name
    branch = "task/" + name
    state.update(writer=writer, phase="staging", branch=branch)
    save(path, state)
    command("git", "coworktree", "add", "-b", branch, str(tree), job["base"])

    def git(*args, **kw):
        return command("git", *args, cwd=tree, **kw)

    # Inspect Git's actual index, not file names parsed from model text.
    git("apply", "--cached", "--whitespace=error", "-", stdin=patch)
    changes = git("diff", "--cached", "--raw", "-z", "--no-renames").strip("\0").split("\0")
    require(changes and len(changes) % 2 == 0, "empty proposal")
    files = []
    for header, file in zip(changes[::2], changes[1::2]):
        fields = header.split()
        require(fields[0] in (":100644", ":000000") and fields[1] == "100644"
                and fields[-1] in ("A", "M") and re.fullmatch(
                    r"(?:lib|tests)/[a-zA-Z][a-zA-Z0-9_]*\.py|docs/[a-zA-Z0-9_-]+\.md", file),
                "only ordinary Python, test and documentation files allowed")
        files.append(file)
    require(any(f.startswith("tests/") for f in files), "missing regression test")
    diff = git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--binary")
    require(len(diff.encode()) <= 80000 and "GIT binary patch" not in diff and
            not any(line.startswith("-\t-\t") for line in git("diff", "--cached", "--numstat").splitlines()),
            "diff not reviewable")
    git("checkout-index", "-f", "--", *files)
    index = git("write-tree").strip()
    fence(state)
    git("commit", "-m", job["card"] + ": Captain proposal")
    sha = git("rev-parse", "HEAD").strip()
    require(git("rev-parse", "HEAD^{tree}").strip() == index and
            git("rev-parse", "HEAD^").strip() == job["base"], "candidate changed")
    state.update(phase="queued-review", candidate=dict(sha=sha, diff=diff),
                 ready=time.time(), duration=time.time() - state["started"])
    fence(state)
    save(path, state)
    return state["candidate"]


def review_slot(path, state, attempt, n):
    require(state["phase"] in ("queued-review", "review"), "unexpected reviewer checkpoint")
    if state["phase"] == "queued-review":
        reconcile(path, state)
    fence(state)
    if state["phase"] == "review":
        return state["slot"]
    with locked("admission"):
        info = resources.admission(STATE, "mac", state["job"]["base"], attempt, direct=state.get("direct", False))
        if info["capacity"]:
            info["window"] = resources.estimate(
                STATE, state["job"]["scope"]["item"], elapsed=time.time()-state["started"],
                idle=time.time()-state["ready"], review=True)
            state.update(phase="review", slot=info, ttl=info["window"]["max"] + 300)
            fence(state)
            save(path, state)
        return info


def seal(path, state, reviewer, verdict, n):
    require(state["phase"] in ("review", "sealed"), "unexpected verdict")
    quality.validate(state["branch"], state["candidate"]["sha"], state["writer"], reviewer, verdict)
    require(len(verdict["evidence"]) <= 4000, "oversize verdict")
    fence(state)
    require(state["phase"] != "sealed" or (reviewer == state["reviewer"] and verdict == state["verdict"]),
            "different verdict on replay")
    state.update(phase="sealed", reviewer=reviewer, verdict=verdict)
    save(path, state)
    return {"sha": verdict["sha"], "reviewer": reviewer}


def deliver(path, state, reviewer, verdict, n):
    if state["phase"] == "delivered":
        return state["receipt"]
    sha = state["candidate"]["sha"]
    quality.validate(state["branch"], sha, state["writer"], reviewer, verdict)
    require(reviewer == state["reviewer"] and verdict == state["verdict"], "sealed proof changed")
    if state["phase"] == "sealed":
        reconcile(path, state)
        fence(state)
        state.update(phase="delivering")
        save(path, state)
        receipt = quality.deliver(ROOT, state["branch"], sha, state["writer"], reviewer,
                                  verdict, lambda: fence(state))
        state.update(phase="verified", receipt=receipt)
        save(path, state)
    require(state["phase"] == "verified" and reviewer == state["reviewer"],
            "inspect origin/dev before reconciling interrupted delivery; never repush")
    scheduler.finish(BOARD, LEDGER, state["lease"], "review",
                     f"{sha} · PASS blind Pi, regression + Factory, origin/dev ancestry. "
                     "NOT CHECKED: main (dev only).")
    state.update(phase="delivered", ended=time.time())
    save(path, state)
    return state["receipt"]


def ensure_state():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not STATE.is_symlink() and STATE.stat().st_uid == os.getuid()
            and not STATE.stat().st_mode & 0o077, "unsafe Captain state directory")


def dispatch(id, action, data):
    require(RUN.fullmatch(id), "invalid run")
    ensure_state()
    if action == "preview":
        return preview(**data)
    marker = STATE / (id + ".ended")
    if action == "end":
        marker.touch()
    with locked(id):
        if action == "end":
            states = {p: json.loads(p.read_text()) for p in STATE.glob(id + "-*.json")}
            scheduler.hold_run(BOARD, LEDGER, id, {p.stem: s["phase"] for p, s in states.items()})
            for path, state in states.items():
                if state["phase"] not in ("delivered", "held"):
                    state.update(phase="held", stopped=state["phase"])
                    save(path, state)
            return {}
        require(not marker.exists(), "run ended")
        n = data["n"]
        require(type(n) is int and 1 <= n <= 32, "invalid ordinal")
        authorize(id, action, data)
        owner = f"{id}-{n}"
        path = STATE / (owner + ".json")
        state = json.loads(path.read_text()) if path.exists() else {}
        if action == "interrupted":
            if state["phase"] in ("writer", "review"):
                state.update(phase="interrupted", stopped=state["phase"], thread=data.get("thread"))
                save(path, state)
            return {}
        if action == "acquire":
            return acquire(path, state, owner, **data)
        if action == "stage":
            return stage(path, state, **data)
        if action == "review":
            return review_slot(path, state, **data)
        if action == "seal":
            return seal(path, state, **data)
        if action == "deliver":
            return deliver(path, state, **data)
        raise ValueError("invalid action")


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) in (4, 6) and sys.argv[1] == "fence":
        branch, sha = sys.argv[2:4]
        require(re.fullmatch(r"task/captain-[a-f0-9]{32}-[0-9]+", branch), "invalid branch")
        current = json.loads((STATE / (branch.removeprefix("task/captain-") + ".json")).read_text())
        require(current["phase"] == "delivering" and current["candidate"]["sha"] == sha
                and current["branch"] == branch, "not the delivering candidate")
        fence(current)
    else:
        print(json.dumps(dispatch(**json.load(sys.stdin)), allow_nan=False))
