"""Check Factory run, result and audit against a stub T3 and a throwaway database."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

TOOL = Path(__file__).resolve().parents[1] / "bin/factory"

# Stands in for ~/.local/bin/t3: one thread per start, settled at once.
STUB = """#!/usr/bin/python3
import json, os, sys
from pathlib import Path
home = Path(os.environ["HOME"])
state, args = home / "stub.json", sys.argv[1:]
threads = json.loads(state.read_text()) if state.exists() else []
flag = lambda name: args[args.index(name) + 1]
def row(t):
    return dict(threadId=t["id"], title=t["title"], projectId=os.environ.get("STUB_LIST_PROJECT", "p1"))
if args[:2] == ["thread", "start"]:
    t = dict(id="mcp:%d" % len(threads), title=flag("--title"), prompt=sys.stdin.read(),
             model=flag("--model"), option=flag("--option"))
    state.write_text(json.dumps(threads + [t]))
    print(json.dumps(dict(threadId=t["id"], runId="run:1", status="completed")))
elif args[:2] == ["thread", "list"]:
    print(json.dumps([row(t) for t in threads]))
else:
    t = next(t for t in threads if t["id"] == args[2])
    meta = dict(row(t), projectId="p1", latestRunId="run:1", status="completed", providerInstanceId="pi",
                model=t["model"], runCount=1, pendingRequestCount=0, activeRunId=None,
                pendingBackgroundTasks=[], link="https://example.invalid/t")
    print(json.dumps(dict(thread=meta, messages=[
        dict(runId="run:1", role="user", text=t["prompt"]),
        dict(runId="run:1", role="assistant", text="done")])))
"""

with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    stub = home / ".local/bin/t3"
    stub.parent.mkdir(parents=True)
    stub.write_text(STUB)
    stub.chmod(0o700)
    env = dict(HOME=tmp, PATH="/usr/bin:/bin")

    def factory(*args, text=None, **extra):
        return subprocess.run([sys.executable, "-B", str(TOOL), *args], input=text, text=True,
                              capture_output=True, env=dict(env, **extra), timeout=60)

    job = factory("run", "one", "--brief", text="do it")
    assert job.returncode == 0, job.stderr
    assert json.loads(job.stdout)["reply"] == "done"
    assert json.loads((home / "stub.json").read_text())[0]["option"] == "thinking=medium"

    job = factory("result", "one", "--status-only")
    report = json.loads(job.stdout)
    assert job.returncode == 0 and report["replyAvailable"] and "reply" not in report

    for text, reason in (("do it", "already claimed"), ("other", "ID conflict")):
        job = factory("run", "one", text=text)
        assert job.returncode and reason in job.stderr, job.stderr
    job = factory("run", "big", "--brief", text="x" * 2049)
    assert job.returncode and "nothing submitted" in job.stderr
    assert len(json.loads((home / "stub.json").read_text())) == 1

    job = factory("result", "one", STUB_LIST_PROJECT="someone-else")
    assert job.returncode and "Unexpected Factory run" in job.stderr and "done" not in job.stdout
    print("PASS run, result, claims and project binding")

    root = home / ("Library/Application Support" if sys.platform == "darwin" else ".config")
    (root / "OpenBot").mkdir(parents=True)
    with sqlite3.connect(root / "OpenBot/openbot.db") as db:
        db.executescript("""
            CREATE TABLE projection_agents(agent_id TEXT, agent_json TEXT);
            CREATE TABLE projection_agent_routines(active INT);
            CREATE TABLE projection_channel_routines(active INT);
            CREATE TABLE agent_usage_records(agent_id TEXT, occurred_at TEXT, turn_id TEXT, tokens_json TEXT);
            INSERT INTO projection_agents VALUES('a', '{"name":"Ursa"}');
            INSERT INTO projection_agent_routines VALUES(1);
            INSERT INTO agent_usage_records VALUES('a', datetime('now','-1 day'), 't', '{"output":5}');
        """)
    db.close()
    report = json.loads(factory("audit").stdout)
    assert report["activeOpenBotRoutines"] == 1 and report["ursaLast7d"]["output"] == 5
    assert report["ursaPrior7d"] is None
    print("PASS audit counters")
