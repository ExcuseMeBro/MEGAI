"""Direct goal runs. Only the Mac coordinator touches Git, the ledger or Brokan."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

import captain_dispatch as d
from captain_dispatch import require

PATH = re.compile(r"(?:lib|tests)/[A-Za-z][A-Za-z0-9_]*\.py|docs/[A-Za-z0-9_-]+\.md")
IMAGE = "python@sha256:44a0a52367a650db49c0a09d2ecf3abf3940061538a3ec6ae456ba251bd3b149"
WRITE = ('Return {"files":{"lib/name.py":"full final UTF-8 contents with newlines", ...}}. '
         'Only lib/*.py, tests/*.py and docs/*.md at one level. No deletions. Preserve existing '
         'behavior and tests. Use standard library Python 3.11 unittest, insert lib on sys.path. '
         'Never edit the same file as a different step. If unsuitable return {"blocked":"why"}.')
PLAN = ('For MEGAI, return {"tasks":[{"title":"implementation scope and file names",'
        '"check":"verifiable result","dependsOn":[1]}]}. Use the goal language. '
        '1-8 concrete steps; dependencies are 1-based earlier steps only, [] for independent. '
        'Use one step for simple goals. Divide disjoint files only. Include meaningful unittest '
        'coverage in this plan. Only regular lib/*.py, tests/*.py, docs/*.md. '
        'If unsuitable return {"blocked":"why"}.')
REVIEW = ('Blind review against the entire goal, every step and criterion. Reject unsafe code, '
          'missing behavior or vacuous tests. Return {"sha":"exact sha","passed":true or false,'
          '"evidence":"specific evidence or what to correct; max 1200 chars"}.')


@contextmanager
def slots(base, count, seconds, emit):
    """Reserve a wave before starting any model. Crashed reservations expire."""
    grants, paths, reasons = [], [], []
    try:
        with d.locked("admission"):
            for host in ("mac", "worker"):
                if len(grants) == count or host == "worker" and d.resources._fleet_mode() == "mac":
                    break
                info = d.resources.admission(d.STATE, host, base, 1, direct=True)
                reasons.append(info["reason"])
                if info["reason"] == "emergency-stop":
                    grants.clear()
                    break
                grants.extend([info] * min(info["capacity"], count-len(grants)))
            for grant in grants:
                path = d.STATE / ("slot-" + secrets.token_hex(16) + ".json")
                d.save(path, dict(phase="planning", host=grant["host"],
                                  lease=dict(expires=time.time()+seconds+30)))
                paths.append(path)
        if not grants:
            emit("Pi kutmoqda: " + ", ".join(reasons) + ". Shu buyruqni qayta yuboring.")
        yield grants
    finally:
        with d.locked("admission"):
            for path in paths:
                path.unlink(missing_ok=True)


def validate(tasks):
    require(type(tasks) is list and 1 <= len(tasks) <= 8, "invalid task count")
    for i, task in enumerate(tasks, 1):
        require(type(task) is dict and set(task) == {"title", "check", "dependsOn"}, "invalid step")
        for key, limit in (("title", 200), ("check", 700)):
            s = task[key]
            require(isinstance(s, str) and s.strip() and s.isprintable() and len(s) <= limit, "invalid text")
        deps = task["dependsOn"]
        require(type(deps) is list and all(type(n) is int and 1 <= n < i for n in deps)
                and len(deps) == len(set(deps)), "invalid dependencies")


def manifest(base, *, probe=False):
    files = {}
    for entry in d.command("git", "--no-replace-objects", "ls-tree", "-rz", base).rstrip("\0").split("\0"):
        meta, name = entry.split("\t", 1)
        if probe and name == "scripts/megai_deliver.py" and meta.startswith(("100644 blob ", "100755 blob ")):
            files[name] = meta.split()[-1]
        elif PATH.fullmatch(name):
            files[name] = meta.split()[-1] if meta.startswith("100644 blob ") else None
    return files


def sources(files, names, limit):
    result = {}
    for name in names:
        blob = files[name]
        require(blob, "nonregular file")
        limit -= int(d.command("git", "--no-replace-objects", "cat-file", "-s", blob))
        require(limit >= 0, "context too large")
        result[name] = d.command("git", "--no-replace-objects", "cat-file", "blob", blob)
    return result


def changes(result, forbidden):
    files = result["files"]
    require(type(files) is dict and 1 <= len(files) <= 12, "invalid output")
    for name, content in files.items():
        require(len(name) <= 160 and PATH.fullmatch(name) and name.casefold() not in forbidden
                and isinstance(content, str) and content.strip() and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", content), "bad file")
    require(sum(len(v.encode()) for v in files.values()) <= 80000, "output too large")
    return files


def propose(model, plan, step, completed, files, slot, seconds):
    deadline = time.monotonic() + seconds
    data = dict(plan, step=step, completed=completed, available=list(files))
    brief = f"Implement only step {step}. " + WRITE
    writer, result = model(brief + ' For existing files request {"read":["lib/name.py"]} first, max 4.',
                           data, seconds, slot)
    read = {}
    if "read" in result:
        names = result["read"]
        require(type(names) is list and 1 <= len(names) <= 4, "bad file request")
        read = sources(files, names, 100000)
        writer, result = model(brief, dict(data, sources=read), deadline-time.monotonic(), slot)
    return writer, changes(result, {n.casefold() for n in files if n not in read})


def check_size(steps):
    require(sum(len(v.encode()) for files in steps for v in files.values()) <= 80000,
            "combined output too large")


def implement(path, state, model, emit):
    plan, base = state["job"]["scope"], state["job"]["base"]
    files = manifest(base)
    done = state["steps"]
    seconds = state["job"]["window"]["max"]
    while len(done) < len(plan["tasks"]):
        ready = [i for i, task in enumerate(plan["tasks"], 1) if str(i) not in done
                 and all(str(n) in done for n in task["dependsOn"])]
        require(ready, "invalid graph")
        d.fence(state)
        with slots(base, len(ready), seconds, emit) as grants:
            if not grants:
                return False
            with ThreadPoolExecutor(max_workers=len(grants)) as pool:
                pending = {}
                for n, grant in zip(ready, grants):
                    deps = {str(i): done[str(i)] for i in plan["tasks"][n-1]["dependsOn"]}
                    emit(f"{state['batch'][n-1]} · {grant['host']} · Pi/default")
                    pending[n] = pool.submit(propose, model, plan, n, deps, files, grant, seconds)
                for n, future in pending.items():
                    writer, edits = future.result()
                    used = {k.casefold() for step in done.values() for k in step}
                    require(not used.intersection(k.casefold() for k in edits), "parallel edit conflict")
                    d.fence(state)
                    check_size([*done.values(), edits])
                    done[str(n)] = edits
                    state["writers"].append(writer)
                    d.save(path, state)
    return True


def candidate(base, files, card):
    """Build a single-parent proposal without executing hooks or checking out model output."""
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"), GIT_NO_REPLACE_OBJECTS="1")

        def git(*args, data=None):
            return subprocess.run(["git", *args], env=env, cwd=d.ROOT, input=data, text=True,
                                  capture_output=True, timeout=30, check=True).stdout

        git("read-tree", base)
        for name, content in files.items():
            blob = git("hash-object", "-w", "--stdin", data=content).strip()
            git("update-index", "--add", "--cacheinfo", "100644", blob, name)
        git("diff", "--cached", "--check", base)
        tree = git("write-tree").strip()
        diff = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--binary", base, tree)
        require(0 < len(diff.encode()) <= 80000 and "GIT binary patch" not in diff, "unreviewable diff")
        changed = git("diff", "--no-renames", "--name-only", "-z", base, tree).rstrip("\0").split("\0")
        tests = [name for name in changed if name.startswith("tests/")]
        require(tests and set(changed) == set(files), "missing test or no-op")
        sha = git("commit-tree", tree, "-p", base, "-m", card + ": Captain Direct").strip()
        return dict(sha=sha, diff=diff), tests


# Offline scratch only. The approved Factory suite still runs against the exact SHA.
PROBE = """
import json,os,subprocess,sys
from pathlib import Path
data=json.load(sys.stdin)
for name,body in data["files"].items():
    p=Path(name)
    p.parent.mkdir(exist_ok=True)
    p.write_text(body, encoding="utf-8")
runner = '''
import os,sys,unittest
sys.path[:0]=['tests','.']
suite=unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
result=unittest.TextTestRunner().run(suite)
if not result.wasSuccessful() or result.testsRun <= len(result.skipped):
    sys.exit(1)
os.write(int(sys.argv[2]), b"done")
'''
for name in data["tests"]:
    # Exit zero during import is not evidence that the test runner finished.
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as receipt:
        with os.fdopen(w,"wb"):
            child=subprocess.run([sys.executable,"-ISB","-c",runner,Path(name).stem,str(w)],
                                 pass_fds=(w,),stdin=subprocess.DEVNULL)
        if child.returncode or receipt.read(5)!=b"done":
            sys.exit(1)
"""


def probe(owner, candidate, tests):
    files = manifest(candidate["sha"], probe=True)
    names = [name for name in files if name.startswith("lib/") and files[name]]
    names.append("scripts/megai_deliver.py")
    payload = dict(tests=tests, files=sources(files, names + tests, 2000000))
    labels = json.loads(d.command(d.resources.RESOURCE_BIN, "labels", "--repo", str(d.ROOT),
                                  "--task", "captain-" + owner))
    require(set(labels) == {"io.megai.task", "io.megai.repo", "io.megai.disposable"}
            and labels["io.megai.disposable"] == "true", "missing isolation labels")
    args = ["docker", "--context", "kiri", "run", "--pull=never", "--rm", "-i",
            "--read-only", "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user=65534:65534", "--cpus=1", "--memory=256m", "--pids-limit=16", "--log-driver=none",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=16m", "--workdir=/tmp", "--env=HOME=/tmp",
            *[f"--label={k}={v}" for k, v in labels.items()], IMAGE,
            "timeout", "-k", "2", "20", "python3", "-ISB", "-c", PROBE]
    result = subprocess.run(args, input=json.dumps(payload).encode(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=40)
    require(result.returncode in (0, 1), "Kiri unavailable")
    return result.returncode == 0


def verify(path, state, model, emit):
    base, plan = state["job"]["base"], state["job"]["scope"]
    files = state.get("fixed") or {k: v for step in state["steps"].values() for k, v in step.items()}
    while True:
        d.fence(state)
        if state.get("failure"):
            if state.get("repairStarted") and "fixed" not in state:
                emit("Tuzatish yakunlanmadi. Avtomatik takrorlanmaydi. Push yo‘q.", error=True)
                return False
            if "fixed" in state:
                emit("Tuzatishdan keyin ham tekshiruv o‘tmadi. Push yo‘q. " + state["failure"], error=True)
                return False
            seconds = state["job"]["window"]["max"]
            with slots(base, 1, seconds, emit) as grants:
                if not grants:
                    return False
                state["repairStarted"] = True
                d.save(path, state)
                emit("Pi · tuzatish va qayta tekshirish")
                writer, result = model(WRITE + " Correct the failing proposal, returning changed files only.",
                                       dict(plan, repair=state["failure"], proposal=files), seconds, grants[0])
                edits = changes(result, {n.casefold() for n in manifest(base) if n not in files})
                files.update(edits)
                check_size([files])
                state["writers"].append(writer)
                state.update(fixed=files, failure=None)
                d.save(path, state)
        require(len({n.casefold() for n in files}) == len(files), "case collision")
        check_size([files])
        item, tests = candidate(base, files, state["job"]["card"])
        emit("Kiri · " + ", ".join(tests))
        if not probe(path.stem, item, tests):
            state["failure"] = "Changed unittest files failed in offline Python 3.11: " + ", ".join(tests)
            d.save(path, state)
            continue
        d.fence(state)
        seconds = d.resources.window("review", len(item["diff"]), [])["max"]
        with slots(base, 1, seconds, emit) as grants:
            if not grants:
                return False
            emit("Test PASS · mustaqil Pi review")
            reviewer, verdict = model(REVIEW, dict(plan, **item), seconds, grants[0])
        branch = "task/captain-" + path.stem
        require(isinstance(reviewer, str) and reviewer.strip() and
                all(w.strip().casefold() != reviewer.strip().casefold() for w in state["writers"]),
                "writer reviewed own patch")
        if verdict.get("passed") is False and verdict.get("sha") == item["sha"]:
            state["failure"] = str(verdict.get("evidence") or "Rejected")[:1200]
            d.save(path, state)
            continue
        d.quality.validate(branch, item["sha"], state["writers"][-1], reviewer, verdict)
        require(len(verdict["evidence"]) <= 4000, "invalid review")
        d.fence(state)
        tree = d.ROOT.with_name("MEGAI-wt") / ("captain-" + path.stem)
        state.update(phase="staging", candidate=item, branch=branch, writer=state["writers"][-1])
        d.save(path, state)
        d.command("git", "coworktree", "add", "-b", branch, str(tree), item["sha"])
        state.update(phase="review")
        d.seal(path, state, reviewer, verdict, 1)
        return True


def start(goal, model, emit):
    """The goal itself is the idempotency key. Never adopt an existing todo."""
    run = hashlib.sha256(b"direct-v1:" + json.dumps(goal, sort_keys=True).encode()).hexdigest()[:32]
    path = d.STATE / (run + "-1.json")
    saved = d.STATE / (run + ".goal")
    with d.locked(run, wait=False):
        if path.exists():
            state = json.loads(path.read_text())
            require(state.get("batch") and state["direct"], "not a Direct goal")
            if state["phase"] == "delivered":
                emit("Avval yuborilgan · " + state["receipt"]["sha"])
                return
            if state["phase"] in ("sealed", "delivering", "verified"):
                return state["job"]["card"]
            if state["phase"] != "batch":
                emit(f"{state['job']['card']} · {state['phase']} · Qayta boshlanmadi.")
                return
            d.reconcile(path, state)
        else:
            if not saved.exists():
                emit("Captain · reja va ijro · Pi/default")
                d.command("git", "fetch", "origin", "refs/heads/dev:refs/remotes/origin/dev")
                base = d.command("git", "rev-parse", "refs/remotes/origin/dev").strip()
                seconds = d.resources.window("plan", len(goal["goal"]), [])["max"]
                with slots(base, 1, seconds, emit) as grants:
                    if not grants:
                        return
                    _, result = model(PLAN, dict(goal, available=list(manifest(base))), seconds, grants[0])
                if "blocked" in result:
                    emit("Reja tuzilmadi: " + str(result["blocked"])[:500])
                    return
                validate(result["tasks"])
                d.save(saved, dict(base=base, scope=dict(goal, tasks=result["tasks"])))
            spec = json.loads(saved.read_text())
            plan = spec["scope"]
            validate(plan["tasks"])
            require(not d.resources._stopped() and not (d.STATE / "STOP").exists(), "emergency stop")
            window = d.resources.window("code", len(json.dumps(plan)), [])
            ttl = window["max"] + 300
            cards, lease = d.scheduler.group(d.BOARD, d.LEDGER, path.stem, plan, ttl, create=True)
            job = dict(spec, card=cards[0], provider="pi/default", window=window)
            state = dict(batch=cards, job=job, direct=True, lease=lease, ttl=ttl,
                         phase="batch", steps={}, writers=[], started=time.time())
            d.save(path, state)
        emit("Brokan · " + ", ".join(state["batch"]))
        if implement(path, state, model, emit) and verify(path, state, model, emit):
            return state["job"]["card"]
