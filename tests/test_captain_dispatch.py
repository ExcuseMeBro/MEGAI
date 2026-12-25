"""T3 journal + real Mac bridge in a private HOME with a disposable Git remote and board."""
import json
import os
import select
from pathlib import Path
import shutil
import sqlite3
import subprocess
import unittest
from contextlib import closing

import megai_captain as core
import test_captain_scheduler as queue

AGENTS = r"""
const agent = {try(name, options) {
  if (options.model.instanceId !== "pi" || options.model.model !== "default" ||
      options.runtimeMode !== "approval-required") throw Error("model");
  return Effect.gen(function* () {
    const value = yield* step(name, {returns: options.returns}, Effect.sync(() => {
      if (name.endsWith("writer")) {
        if (options.environment) return {decision:"worker disconnected", patch:""};
        if (options.workspace.type !== "worktree") throw Error("isolation");
        return {decision:"",patch:"diff --git a/tests/sample.py b/tests/sample.py\nnew file mode 100644\n--- /dev/null\n+++ b/tests/sample.py\n@@ -0,0 +1,5 @@\n+import unittest, sys\n+sys.path.insert(0, 'lib')\n+from captain_resources import backoff\n+class Check(unittest.TestCase):\n+    def test_answer(self): self.assertEqual(backoff(10), 300)\n"};
      }
      const data = JSON.parse(options.brief.split("\n").at(-1));
      if (data.writer || !data.diff.includes("test_answer")) throw Error("review");
      return {sha:data.sha, passed:true, evidence:"checked diff"};
    }));
    return {outcome:"done",value,thread:{threadId:name}};
  });
}};
"""

class Dispatch(unittest.TestCase):
    server = core.CaptainTest.server
    cli = core.CaptainTest.cli
    start = core.CaptainTest.start
    question = core.CaptainTest.question
    answer = core.CaptainTest.answer

    def setUp(self):
        core.CaptainTest.setUp(self)
        self.root = self.home / "PROJECTS/MEGAI"
        self.root.mkdir(parents=True)
        root = core.SOURCE.parents[2]
        for src in [*root.glob("lib/captain_*.py"), root / "scripts/megai_deliver.py"]:
            (self.root / src.parent.name).mkdir(exist_ok=True)
            shutil.copy(src, self.root / src.parent.name)
        with (self.root / "lib/captain_resources.py").open("a") as f:
            f.write("""
def admission(state, host, base, attempt, *, direct=False):
    if (state / "STOP").exists():
        return {"capacity":0,"reason":"STOP"}
    return {"capacity":1, "project":str(state.parent), "environment":"fixture" if host=="worker" else None}
""")
        workflow = root / "t3/workflows/megai-dispatch.ts"
        source = workflow.read_text()
        self.assertEqual(source.count("step, agent, ask"), 1)
        self.assertNotIn("T3.agent", source)
        # Event barrier: real bridge subprocesses can outlive the start/signal CLI.
        pipe = self.home / "events"
        os.mkfifo(pipe)
        self.events = os.open(pipe, os.O_RDWR)
        self.addCleanup(os.close, self.events)
        source = source.replace('const answer = yield* ask', '''
          yield* step("about-to-" + name, { returns: Schema.String }, Effect.sync(() => {
            appendFileSync(join(homedir(), "events"), name); return name;
          }));
          const answer = yield* ask''')
        (self.home / "workflows" / workflow.name).write_text(
            'import { appendFileSync } from "node:fs";\n' +
            source.replace("step, agent, ask", "step, ask") + AGENTS)
        for args in (["init", "-q", "-b", "dev"], ["config", "user.name", "fixture"],
                     ["config", "user.email", "fixture@example.invalid"], ["add", "."],
                     ["commit", "-qm", "base"], ["init", "-q", "--bare", "-b", "dev", str(self.home / "remote")],
                     ["remote", "add", "origin", str(self.home / "remote")], ["push", "-q", "origin", "dev"]):
            subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)
        board = queue.Scheduler()
        board.setUp()
        self.addCleanup(board.doCleanups)
        board.sql("INSERT INTO tasks (id) VALUES (4),(5);")
        self.board = self.home / "brokan/brokan.db"
        self.board.parent.mkdir()
        shutil.copy(board.b, self.board)

    def ask(self, run, name):
        if not select.select([self.events], [], [], 8)[0]:
            info = self.cli("show", run, "--json")
            self.fail(str((info["run"]["detail"], info["steps"][-1:]))[-1100:])
        self.assertEqual(os.read(self.events, 100).decode(), name)
        questions = self.cli("questions", "--json")
        if not questions:
            self.fail(str(self.cli("show", run, "--json"))[-1300:])
        self.assertEqual(questions[0]["name"], name)

    def test_cancel_between_claim_and_checkpoint(self):
        run = "b" * 32
        state = self.home / ".megai/captain"
        state.mkdir(parents=True, mode=0o700)
        lease = state / "leases.db"
        card = "megai#1"
        approved = dict(card=card, host="mac", dependencies=[],
                        fingerprint=queue.s.snapshot(self.board, card)["fingerprint"])
        old = queue.s.claim(self.board, lease, [approved], run + "-1", "mac", 30)
        for _ in range(2):
            subprocess.run(["python3", "-B", "lib/captain_dispatch.py"], cwd=self.root,
                           env=self.env, check=True, capture_output=True, text=True, timeout=10,
                           input=json.dumps(dict(id=run, action="end", data={})))
        with self.assertRaisesRegex(RuntimeError, "stale"):
            queue.s.heartbeat(self.board, lease, old, 30)
        self.assertEqual(queue.s.snapshot(self.board, card)["status"], "doing")
        with closing(sqlite3.connect(self.board)) as db:
            self.assertEqual(db.execute("select count(*) from comments").fetchone(), (2,))

    def test_no_journal_no_claim(self):
        card = "megai#1"
        approval = dict(card=card, host="mac", dependencies=[],
                        fingerprint=queue.s.snapshot(self.board, card)["fingerprint"])
        plan = dict(goal="forged", acceptance=["test"], host="mac",
                    items=[dict(approval=approval, title="test", description="", task={"check":"x"})])
        result = subprocess.run(["python3", "-B", "lib/captain_dispatch.py"], cwd=self.root,
                                env=self.env, capture_output=True, text=True, timeout=15,
                                input=json.dumps(dict(id="c"*32, action="acquire",
                                                      data=dict(n=1, plan=plan, attempt=1))))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(queue.s.snapshot(self.board, card)["status"], "todo")

    def test_worker_replay_and_real_factory(self):
        self.factory(False)

    def test_revoke_after_verification(self):
        self.factory(True)

    def install_factory(self, revoke):
        root = core.SOURCE.parents[2]
        guard = self.home / ".pi/agent/extensions/megai-test-guard/guard.mjs"
        guard.parent.mkdir(parents=True)
        shutil.copy(root / "pi-config/agent/extensions/megai-test-guard/guard.mjs", guard)
        review = self.home / ".pi/agent/skills/megai-change-review/review.mjs"
        review.parent.mkdir(parents=True)
        review.write_text('if (!process.argv.includes("critical")) process.exit(1);\n')
        binary = self.home / ".local/bin/megai-deliver"
        binary.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.root / "scripts/megai_deliver.py", binary)
        if revoke:
            script = binary.read_text()
            line = "        flags = push_guard("
            self.assertIn(line, script)
            binary.write_text(script.replace(line, '        (Path.home() / ".megai/captain/STOP").touch()\n' + line))
        binary.chmod(0o700)
        return binary

    def factory(self, revoke):
        # A disconnected worker only proposes text. The Mac holds the only delivery lease.
        run = "a" * 32
        binary = self.install_factory(revoke)
        t3 = binary.with_name("t3")
        t3.write_text('#!/bin/sh\nexec /bin/cat "$HOME/journal"\n')
        t3.chmod(0o700)
        self.env["PATH"] = str(binary.parent) + ":" + self.env["PATH"]
        steps = []

        def record(name, result, kind="step"):
            steps.append(dict(name=name, status="completed", kind=kind, result=result))
            (self.home / "journal").write_text(json.dumps(dict(
                run=dict(workflow="megai-dispatch", version=1, runId=run, status="running"), steps=steps)))

        def call(action, fail=False, **data):
            result = subprocess.run(["python3", "-B", "lib/captain_dispatch.py"], cwd=self.root,
                                    env=self.env, capture_output=True, text=True, timeout=40,
                                    input=json.dumps(dict(id=run, action=action, data=dict(n=1, **data))))
            if fail:
                self.assertNotEqual(result.returncode, 0)
                return result.stderr
            self.assertEqual(result.returncode, 0, result.stderr[-1300:])
            return json.loads(result.stdout)

        approval = dict(card="megai#1", host="worker", dependencies=[],
                        fingerprint=queue.s.snapshot(self.board, "megai#1")["fingerprint"])
        plan = dict(goal="Stable dedup", acceptance=["Keep first occurrence"], host="worker",
                    items=[dict(approval=approval, title="example", description="", task={"check":"test"})])
        record("dashboard", json.dumps(plan))
        self.assertIn("approval", call("acquire", fail=True, plan=plan, attempt=1))
        record("approve-1", dict(choice="approve"), "ask")
        acquired = call("acquire", plan=plan, attempt=1)
        self.assertEqual(call("acquire", plan=plan, attempt=1), acquired)
        patch = ("diff --git a/lib/dedup.py b/lib/dedup.py\n"
                 "new file mode 100644\n--- /dev/null\n+++ b/lib/dedup.py\n"
                 "@@ -0,0 +1,2 @@\n+def unique(rows):\n+    return list(dict.fromkeys(rows))\n"
                 "diff --git a/tests/test_captain_sample.py b/tests/test_captain_sample.py\n"
                 "new file mode 100644\n--- /dev/null\n+++ b/tests/test_captain_sample.py\n"
                 "@@ -0,0 +1,6 @@\n+import sys, unittest\n+sys.path.insert(0, 'lib')\n"
                 "+from dedup import unique\n+class Sample(unittest.TestCase):\n"
                 "+    def test_first_occurrence(self):\n"
                 "+        self.assertEqual(unique(['β', 'a', 'β']), ['β', 'a'])\n")
        record("task-1-proposal", json.dumps(dict(writer="remote", patch=patch)))
        candidate = call("stage", patch=patch, writer="remote")
        self.assertEqual(call("stage", patch=patch, writer="remote"), candidate)
        call("review", attempt=1)
        proof = dict(reviewer="independent", verdict=dict(sha=candidate["sha"], passed=True, evidence="scope"))
        record("task-1-verdict", json.dumps(proof))
        call("seal", **proof)
        self.assertIn("approval", call("deliver", fail=True, **proof))
        record("task-1-factory-1", dict(choice="deliver"), "ask")
        with closing(sqlite3.connect(self.home / ".megai/captain/leases.db")) as db:
            db.execute("update leases set expires=0")
            db.commit()
        if revoke:
            self.assertIn("megai-deliver exit", call("deliver", fail=True, **proof))
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "dev"], cwd=self.home / "remote",
                                                     env=self.env, text=True).strip(), acquired["base"])
            return
        receipt = call("deliver", **proof)
        self.assertEqual(receipt["sha"], candidate["sha"])
        self.assertEqual(call("deliver", **proof), receipt)
        self.assertEqual(queue.s.snapshot(self.board, "megai#1")["status"], "review")
        self.assertEqual(subprocess.check_output(["git", "rev-parse", "dev"], cwd=self.home / "remote",
                                                 env=self.env, text=True).strip(), candidate["sha"])
        with closing(sqlite3.connect(self.board)) as db:
            self.assertEqual(db.execute("select count(*) from comments").fetchone(), (2,))

    def test_interruption_releases_capacity_before_ack(self):
        with self.server():
            plan = self.start("interrupted")
            self.answer(plan, "review-1", "save")
            data = dict(plan=plan, host="worker", cards={f"T{i}": f"megai#{i}" for i in range(1, 6)})
            run = self.cli("start", "megai-dispatch", "--input", json.dumps(data),
                           "--key", "lost", "--json")["run"]["runId"]
            self.ask(run, "approve-1")
            self.answer(run, "approve-1", "approve")
            self.ask(run, "task-1-blocked")
            state = json.loads((self.home / f".megai/captain/{run}-1.json").read_text())
            self.assertEqual((state["phase"], state["thread"]), ("interrupted", "task-1-writer"))
            self.answer(run, "task-1-blocked", "acknowledge")
            steps = self.cli("show", run, "--json")["steps"]
            self.assertEqual([s["name"] for s in steps if s["name"].endswith("-writer")], ["task-1-writer"])

    def test_dispatch(self):
        with self.server():
            plan = self.start("demo")
            self.answer(plan, "review-1", "save")
            data = dict(plan=plan, cards={f"T{i}": f"megai#{i}" for i in range(1, 6)})
            run = self.cli("start", "megai-dispatch", "--input", json.dumps(data),
                           "--key", "one", "--json")["run"]["runId"]
            self.ask(run, "approve-1")
            self.answer(run, "approve-1", "pause")
            self.ask(run, "approve-hold-1")
        with self.server():
            self.answer(run, "approve-hold-1", "resume")
            self.ask(run, "approve-2")
            marker = self.home / ".megai/captain/STOP"
            marker.touch()
            self.answer(run, "approve-2", "approve")
            self.ask(run, "task-1-queue-1")
            marker.unlink()
            self.answer(run, "task-1-queue-1", "retry")
            self.ask(run, "task-1-factory-1")
            self.answer(run, "task-1-factory-1", "cancel")
            self.assertEqual(self.cli("show", run, "--json")["run"]["status"], "stopped")
            state = json.loads((marker.parent / f"{run}-1.json").read_text())
            self.assertEqual(state["phase"], "held")
            self.assertEqual(state["job"]["card"], "megai#2")
            with closing(sqlite3.connect(self.board)) as db:
                self.assertEqual(db.execute("select id from tasks where status!='todo'").fetchall(), [(2,)])
                self.assertEqual(db.execute("select count(*) from comments").fetchone(), (2,))
            with closing(sqlite3.connect(marker.parent / "leases.db")) as db:
                self.assertIsNone(db.execute("SELECT card FROM leases").fetchone()[0])
            self.assertFalse((self.root / "tests/sample.py").exists())


if __name__ == "__main__":
    unittest.main()
