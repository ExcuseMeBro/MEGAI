"""Exercise the Pi input handler against a private T3 server."""
import json
import shutil
import sqlite3
from contextlib import closing
import subprocess
import sys
from unittest.mock import patch
import unittest

import megai_captain as core
import test_captain_dispatch as dispatch

ROOT = core.SOURCE.parents[2]
sys.path.insert(0, str(ROOT / "lib"))
try:
    import captain_chat as chat
finally:
    sys.path.pop(0)
PROMPT = (ROOT / "pi-config/agent/prompts/captain.md").read_text()
EXT = ROOT / "pi-config/agent/extensions/megai-captain/index.ts"
# Real Pi loads this observer after the command. Stop before any provider request.
OBSERVER = """
import {writeFileSync} from 'node:fs';
export default function(pi) {
  pi.on('input', (event) => {
    writeFileSync('observed', event.text);
    return {action:'handled'};
  });
}
"""


class Chat(unittest.TestCase):
    server = core.CaptainTest.server
    cli = core.CaptainTest.cli
    ask = dispatch.Dispatch.ask

    def setUp(self):
        dispatch.Dispatch.setUp(self)

    def chat(self, data, error=None):
        result = subprocess.run(["python3", "-I", self.root / "lib/captain_chat.py"], input=data,
                                cwd=self.home, env=self.env, text=True, capture_output=True, timeout=35)
        if error:
            self.assertNotEqual(result.returncode, 0, data)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_chat_controls_and_ambiguity(self):
        goal = "O‘zbekcha $(touch injected) $HOME 'test' | sinov o‘tsin"
        with self.server():
            run = self.chat("start " + goal)["runId"]
            self.assertEqual(self.chat("start " + goal)["runId"], run)
            plan = self.chat("status")["plan"]
            self.assertEqual(plan["goal"], "O‘zbekcha $(touch injected) $HOME 'test'")
            self.assertEqual(plan["acceptance"], ["sinov o‘tsin"])
            self.assertFalse((self.home / "injected").exists())
            self.assertEqual(self.chat("pause")["checkpoint"], "review-1")
            self.assertTrue(self.chat("status " + run)["hold"])
            self.chat("save", "tanlov")
            other = self.chat("start test")["runId"]
            self.assertEqual({r["runId"] for r in self.chat("status")["active"]}, {run, other})
            self.chat("stop", "aniq ID")
            self.assertEqual(self.chat("stop " + other)["status"], "cancelled")
            self.assertEqual(self.chat("resume")["checkpoint"], "paused-1")
            self.assertEqual(self.chat("save")["checkpoint"], "review-2")
            self.assertEqual(self.chat("status " + run)["plan"], plan)
            self.assertFalse(self.chat("status")["active"])
            self.chat("stop " + run, "yakunlangan")
            self.assertEqual((self.home / "calls").read_text().splitlines(), [plan["goal"], "test"])

    def test_dispatch_needs_exact_confirmation(self):
        with self.server():
            run = self.chat("start one")["runId"]
            self.chat("save " + run)
            prefix = "dispatch " + run + " worker "
            self.chat(prefix + "T1=megai#1", "barcha")
            self.chat(prefix + "T1=megai#1 T2=megai#1", "alohida")
            cards = " ".join(f"T{i}=megai#{i}" for i in range(1, 6))
            job = self.chat(prefix + cards)["runId"]
            self.ask(job, "approve-1")
            status = self.chat("status " + job)
            self.assertIn("approve", status["choices"])
            details = status["details"].removeprefix("/captain ")
            self.assertIn("megai#1", self.chat(details)["pageText"])
            self.chat(details + " 9999", "Sahifa")
            self.chat("approve " + job, "/captain")
            self.chat("deliver " + job, "/captain")
            self.chat("pause " + job)
            self.ask(job, "approve-hold-1")
            self.chat("resume " + job)
            self.ask(job, "approve-2")
            self.assertEqual(self.chat("stop " + job)["status"], "cancelled")
            self.assertFalse((self.home / ".megai/captain/leases.db").exists())

    def test_chat_approval_and_dev_delivery(self):
        # Exercise the real bridge and push only to the fixture's bare repo.
        dispatch.Dispatch.install_factory(self, False)
        src = self.home / "workflows/megai-dispatch.ts"
        src.write_text(src.read_text().replace("tests/sample.py", "tests/test_captain_sample.py")
                       .replace("if (options.environment)", 'if (name === "task-2-writer")'))
        with self.server():
            plan = self.chat("start test batch")["runId"]
            self.chat("save " + plan)
            job = self.chat(f"dispatch {plan} mac " + " ".join(f"T{i}=megai#{i}" for i in range(1, 6)))["runId"]
            self.ask(job, "approve-1")
            status = self.chat("status")
            self.assertEqual(status["cards"]["T2"], "megai#2")
            first = status["confirm"].removeprefix("/captain ")
            self.assertTrue(first.startswith(f"approve {job} "))
            self.chat(first.replace(job, plan), "status")
            self.chat(first.replace("approve", "deliver"), "status")
            self.chat("pause")
            self.ask(job, "approve-hold-1")
            self.chat("resume")
            self.ask(job, "approve-2")
            self.chat(first, "status")
            self.assertFalse((self.home / ".megai/captain/leases.db").exists())
            approval = self.chat("status")["confirm"].removeprefix("/captain ")
            self.assertEqual(self.chat(approval)["sent"], "approve")
            self.ask(job, "task-1-factory-1")
            self.chat(approval, "status")
            report = self.chat("status " + job)
            self.assertEqual(report["card"], "megai#2")
            self.assertEqual(report["target"], "origin/dev")
            self.assertEqual(report["evidence"], "checked diff")
            self.assertIn("test_answer", self.chat(report["details"].removeprefix("/captain "))["pageText"])
            deliver = report["confirm"].removeprefix("/captain ")
            self.assertTrue(deliver.startswith(f"deliver {job} "))
            self.chat(deliver[:-1] + "x", "status")
            self.chat(deliver + " main", "/captain")
            self.chat("pause")
            self.ask(job, "task-1-factory-hold-1")
            self.chat("resume")
            self.ask(job, "task-1-factory-2")
            self.chat(deliver, "status")
            current = self.chat("status")
            self.assertEqual(current["sha"], report["sha"])
            with patch.dict(self.env, MEGAI_DIFF_LIMIT="1"):
                refused = self.rpc("legacy status", ["Test va origin/dev’ga yuborish"])
            self.assertIn("megai-test-guard", refused)
            self.assertEqual(self.chat("status")["confirm"], current["confirm"])
            self.assertNotEqual(subprocess.check_output(["git", "rev-parse", "dev"], cwd=self.home / "remote",
                                                        env=self.env, text=True).strip(), report["sha"])
            self.assertEqual(self.chat(current["confirm"].removeprefix("/captain "))["sent"], "deliver")
            self.ask(job, "task-2-blocked")
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "dev"], cwd=self.home / "remote",
                                                     env=self.env, text=True).strip(), report["sha"])
            self.chat(deliver, "status")
            self.chat("stop " + job)

    def test_foreign_run(self):
        src = self.home / "workflows/megai-captain.ts"
        (src.parent / "other.ts").write_text(src.read_text().replace('"megai-captain"', '"other"'))
        with self.server():
            payload = json.dumps(dict(goal="foreign", acceptance=["check"]))
            rid = self.cli("start", "other", "--input", payload, "--key", "test", "--json")["run"]["runId"]
            self.chat("stop " + rid, "Captain ishi emas")
            self.chat("approve " + rid + " 0123456789abcdef", "Captain ishi emas")
            self.assertEqual(self.chat("status")["recent"], [])
            self.assertEqual(self.cli("questions", "--json")[0]["runId"], rid)

    def test_pi_menu(self):
        agent = self.home / ".pi/agent"
        (agent / "prompts").mkdir(parents=True, exist_ok=True)
        (agent / "prompts/captain.md").write_text(PROMPT)
        prompts = json.loads((ROOT / "pi-config/agent/settings.json").read_text())["prompts"]
        (agent / "settings.json").write_text(json.dumps({"prompts": prompts}))
        result = subprocess.run(["pi", "--offline", "--no-session", "-ne", "-ns", "--no-mcp", "--mode", "rpc"],
                                input='{"type":"get_commands"}\n', cwd=self.home, text=True,
                                env=dict(self.env, PI_CODING_AGENT_DIR=str(agent)), capture_output=True,
                                timeout=20, check=True)
        commands = next(e["data"]["commands"] for e in map(json.loads, result.stdout.splitlines())
                        if e.get("command") == "get_commands")
        self.assertIn("captain", [c["name"] for c in commands if c["source"] == "prompt"])

    def rpc(self, data, choices=(), gate=""):
        # Real Pi. Any fallthrough to model input is captured, even with no credentials.
        observer = self.home / "capture.ts"
        observer.write_text(gate + "\n" + OBSERVER)
        seen = self.home / "observed"
        seen.unlink(missing_ok=True)
        messages = []
        with subprocess.Popen([shutil.which("pi"), "--offline", "--no-session", "-ne", "-nc", "-ns", "--no-mcp",
                               "-e", EXT, "-e", observer, "--mode", "rpc"], env=self.env, cwd=self.home,
                              text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as p:
            def send(**kw):
                p.stdin.write(json.dumps(kw) + "\n")
                p.stdin.flush()
            try:
                send(type="prompt", message="/captain " + data, id="chat")
                for line in p.stdout:
                    e = json.loads(line)
                    self.assertNotIn(e["type"], ("agent_start", "tool_execution_start", "extension_error"))
                    if e["type"] == "extension_ui_request":
                        if e["method"] == "select":
                            messages.append(e["title"])
                            choice, *choices = choices
                            self.assertIn(choice, e["options"])
                            send(type="extension_ui_response", id=e["id"], value=choice)
                        elif e["method"] == "notify":
                            messages.append(e["message"])
                    if e.get("id") == "chat":
                        self.assertTrue(e["success"], e)
                        break
                else:
                    self.fail("Pi disconnected")
            finally:
                p.stdin.close()
                try:
                    p.wait(4)
                except subprocess.TimeoutExpired:
                    p.terminate()
        self.assertFalse(seen.exists(), "Captain text reached the model input")
        self.assertFalse(choices)
        return "\n".join(messages)

    def test_pi_input(self):
        with self.server():
            self.assertIn("qator", self.rpc("start a\nstop"))
            self.assertIn("runId", self.rpc("legacy start Remove  'test' $(touch injected)"))
            self.assertIn("32", self.rpc('legacy stop ""'))
            self.assertEqual(self.chat("status")["plan"]["goal"], "Remove  'test' $(touch injected)")
            self.assertFalse((self.home / "injected").exists())
            plan = self.chat("save")["runId"]
            job = self.chat(f"dispatch {plan} worker " + " ".join(f"T{i}=megai#{i}" for i in range(1, 6)))["runId"]
            self.ask(job, "approve-1")
            self.assertIn("megai#2", self.rpc("legacy status", ["Yopish"]))
            self.assertEqual(self.cli("questions", "--json")[0]["name"], "approve-1")
            self.assertIn("approve", self.rpc("legacy status", ["Keyingi sahifa", "Ishni boshlash"]))
            self.ask(job, "task-1-blocked")
            self.chat("stop " + job)

    def fake_pi(self):
        (self.home / "userdata/settings.json").unlink()
        resource = self.root / "lib/captain_resources.py"
        # Exercise real admission; only the host load, slot count and Pi auth are fixtures.
        resource.write_text((ROOT / "lib/captain_resources.py").read_text() +
                            "\nos.getloadavg = lambda: (0, 0, 0)\n_mac_active = lambda: 0\n")
        tool = self.home / ".local/bin/megai-task-resources"
        tool.parent.mkdir(parents=True)
        tool.write_text('#!/bin/sh\n[ "$1" = capacity ] && echo 1\n')
        tool.chmod(0o700)
        agent = self.home / ".pi/agent"
        agent.mkdir(exist_ok=True, parents=True)
        (agent / "settings.json").write_text(json.dumps(dict(defaultProvider="fixture", defaultModel="model")))
        bin = self.home / "bin"
        bin.mkdir()
        self.env["PATH"] = str(bin) + ":" + self.env["PATH"]
        (bin / "t3").write_text('#!/bin/sh\ntouch "$HOME/unexpected-t3"; exit 1\n')
        (bin / "t3").chmod(0o700)
        exe = bin / "pi"
        exe.write_text(r'''#!/usr/bin/env python3
import sys, json, uuid, pathlib
home = pathlib.Path.home()
if sys.argv[1] == "auth":
    print('{"status":"ready"}')
    sys.exit()
if (home / "overflow").exists():
    print('{"type":"progress","data":"' + 'x'*5000000 + '"}')
assert all(k in sys.argv for k in ("--no-tools", "--no-mcp", "-ne", "-nc", "--no-session"))
assert sys.argv[-4:] == ["--provider","fixture","--model","model"]
data = json.loads(sys.stdin.read().splitlines()[-1])
with (home / "calls").open("a") as f:
    print(list(data), file=f)
if "sha" in data:
    reply = {"sha": data["sha"], "passed": not (home / "reject").exists(), "evidence":"checked " + "x"*1500 + " END"}
elif "files" in data:
    reply = {"read":["lib/captain_resources.py"]}
elif "sources" in data:
    assert "def backoff" in data["sources"]["lib/captain_resources.py"]
    reply = {"patch":"""diff --git a/tests/test_captain_sample.py b/tests/test_captain_sample.py
new file mode 100644
--- /dev/null
+++ b/tests/test_captain_sample.py
@@ -0,0 +1,6 @@
+import unittest, sys
+sys.path.insert(0, 'lib')
+from captain_resources import backoff
+class Check(unittest.TestCase):
+    def test_answer(self):
+        self.assertEqual(backoff(2), 20)
"""}
else:
    reply = {"tasks":["one", "two"]}
print(json.dumps(dict(type="session", id=str(uuid.uuid4()))))
print(json.dumps(dict(type="message_end",message=dict(role="assistant",provider="fixture",model="model",
      stopReason="stop",content=[dict(type="text",text=json.dumps(reply))]))))
''')
        exe.chmod(0o700)

    def test_no_workflow(self):
        self.fake_pi()
        dispatch.Dispatch.install_factory(self, False)
        self.assertIn("two", self.rpc("start goal | verify"))
        self.assertIn("two", self.rpc("start goal | verify"))
        self.assertIn("megai#1", self.rpc("1", ["Yopish"]))
        self.assertEqual(len((self.home / "calls").read_text().splitlines()), 1)
        self.assertFalse((self.home / ".megai/captain/leases.db").exists())
        head = lambda: subprocess.check_output(["git", "rev-parse", "dev"], cwd=self.home / "remote",
                                               env=self.env, text=True).strip()
        old = head()
        decision = self.rpc("megai#1", ["Ishni boshlash", "Yopish"])
        self.assertIn("test_answer", decision)
        self.assertIn(" END", decision)
        self.assertEqual(head(), old)
        state = self.home / ".megai/captain"
        record = next(state.glob("*-1.json"))
        job = json.loads(record.read_text())
        self.assertNotEqual(job["writer"], job["reviewer"])
        self.assertIn("sealed", self.rpc("status"))
        for kind, payload in (("diff-limit", "{lines:1}"), ("review-gate", "{approved:[]}"),
                              ("regression-gate", "{check:()=>false}")):
            result = self.rpc("#1", ["Test va origin/dev’ga yuborish"],
                              f"globalThis[Symbol.for('megai.{kind}')] = {payload};")
            self.assertIn("megai-test-guard", result)
            self.assertEqual(head(), old)
        delivered = self.rpc("#1", ["Test va origin/dev’ga yuborish"])
        self.assertIn(job["candidate"]["sha"], delivered)
        self.assertEqual(head(), job["candidate"]["sha"])
        self.assertIn("review", self.rpc("1"))
        self.assertEqual(len((self.home / "calls").read_text().splitlines()), 4)
        self.assertFalse((self.home / "unexpected-t3").exists())

    def test_direct_capacity_and_limits(self):
        self.fake_pi()
        self.assertIn("/captain legacy pause", self.rpc("legacy help"))
        state = self.home / ".megai/captain"
        state.mkdir(mode=0o700, parents=True)
        lock = state / "plan-other.json"
        lock.write_text(json.dumps(dict(phase="planning", lease=dict(expires=4102444800))))
        for line, choices in (("start goal", ()), ("1", ["Ishni boshlash"])):
            self.assertIn("captain-busy", self.rpc(line, choices))
        self.assertFalse((self.home / "calls").exists())
        lock.unlink()
        (self.home / "overflow").touch()
        self.assertIn("Bajarilmadi", self.rpc("start goal"))
        self.assertFalse(list(state.glob("plan-*.*json")))
        self.assertFalse(list(state.glob("*.saved")))

    def test_direct_failed_delivery(self):
        self.fake_pi()
        binary = dispatch.Dispatch.install_factory(self, False)
        binary.write_text('#!/bin/sh\ntouch "$HOME/factory-attempt"\nexit 1\n')
        result = self.rpc("1", ["Ishni boshlash", "Test va origin/dev’ga yuborish"])
        self.assertTrue((self.home / "factory-attempt").exists())
        self.assertIn("origin/dev’da yo‘q", result)
        self.assertIn("held", self.rpc("status"))
        self.assertIn("doing", self.rpc("1"))
        self.assertEqual(len((self.home / "calls").read_text().splitlines()), 3)

    def test_direct_stale_base(self):
        self.fake_pi()
        dispatch.Dispatch.install_factory(self, False)
        self.assertIn("Yuborilmadi", self.rpc("1", ["Ishni boshlash", "Yopish"]))
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()
        git("commit", "-q", "--allow-empty", "-m", "concurrent change")
        git("push", "-q", "origin", "dev")
        moved = git("rev-parse", "dev")
        self.assertIn("origin/dev’da yo‘q", self.rpc("1", ["Test va origin/dev’ga yuborish"]))
        self.assertEqual(git("ls-remote", "origin", "refs/heads/dev").split()[0], moved)
        self.assertIn("held", self.rpc("status"))

    def test_direct_abandon(self):
        self.fake_pi()
        self.assertIn("Yuborilmadi", self.rpc("1", ["Ishni boshlash", "Yopish"]))
        state = self.home / ".megai/captain"
        record = next(state.glob("*-1.json"))
        with closing(sqlite3.connect(self.board)) as db:
            db.execute("UPDATE tasks SET description='updated' WHERE id=1")
            db.commit()
            self.assertIn("Bajarilmadi", self.rpc("1", ["Test va origin/dev’ga yuborish"]))
            self.rpc("stop 1", ["Yopish"])
            self.assertEqual(json.loads(record.read_text())["phase"], "sealed")
            self.assertIn("held", self.rpc("stop 1", ["Ishni to‘xtatish"]))
            self.assertEqual(db.execute("SELECT status FROM tasks WHERE id=1").fetchone(), ("doing",))
            db.execute("UPDATE tasks SET status='todo' WHERE id=1")
            db.commit()
        self.assertIn("Yuborilmadi", self.rpc("1", ["Ishni boshlash", "Yopish"]))
        other, = set(state.glob("*-1.json")) - {record}
        job = json.loads(other.read_text())
        other.write_text(json.dumps(dict(job, phase="writer")))
        self.assertIn("held", self.rpc("stop 1", ["Ishni to‘xtatish"]))
        with closing(sqlite3.connect(state / "leases.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM leases WHERE card IS NOT NULL").fetchone(), (0,))

    def test_direct_uncertain_delivery(self):
        self.fake_pi()
        self.rpc("1", ["Ishni boshlash", "Yopish"])
        record = next((self.home / ".megai/captain").glob("*-1.json"))
        job = json.loads(record.read_text())
        job["candidate"]["sha"] = "a"*40
        job["phase"] = "delivering"
        record.write_text(json.dumps(job))
        self.assertIn("noma’lum", self.rpc("1"))
        self.assertEqual(json.loads(record.read_text())["remote"], "unknown")
        self.rpc("stop 1")
        self.assertEqual(json.loads(record.read_text())["phase"], "delivering")

    def test_direct_board_recovery(self):
        self.fake_pi()
        binary = dispatch.Dispatch.install_factory(self, False)
        scheduler = self.root / "lib/captain_scheduler.py"
        original = scheduler.read_text()
        scheduler.write_text(original + "\ndef finish(*a): raise RuntimeError('offline')\n")
        result = self.rpc("1", ["Ishni boshlash", "Test va origin/dev’ga yuborish"])
        self.assertIn("origin/dev’da bor", result)
        scheduler.write_text(original)
        binary.unlink()
        self.assertIn("review", self.rpc("1"))
        self.assertIn("delivered", self.rpc("status"))
        self.assertEqual(len((self.home / "calls").read_text().splitlines()), 3)

    def test_direct_reject(self):
        self.fake_pi()
        (self.home / "reject").touch()
        self.assertIn("rad", self.rpc("1", ["Ishni boshlash"]))
        self.assertIn("held", self.rpc("status"))
        self.assertIn("doing", self.rpc("1"))
        self.assertEqual(len((self.home / "calls").read_text().splitlines()), 3)

    def test_tool_guard(self):
        guard = """
import assert from 'node:assert/strict';
const hooks = {};
const register = (await import(process.argv[1])).default;
register({on: (key, handler) => { hooks[key] = handler; }});
const ctx = {hasUI:true, ui:{notify:()=>{}, select:()=>assert.fail('unexpected approval')}};
for (const event of [{source:'extension'}, {source:'rpc',streamingBehavior:'followUp'}, {}]) {
  assert.equal((await hooks.input({...event, text:'/captain 1'}, ctx)).action, 'handled');
}
assert.equal(await hooks.input({source:'rpc',text:'/captainX'}, ctx), undefined);
assert.equal((await hooks.input({source:'rpc',text:'/captain 1'}, {})).action, 'handled');
"""
        subprocess.run(["node", "--input-type=module", "-e", guard, EXT], env=self.env, cwd=self.home,
                       timeout=40, check=True)

    def test_gate_binding_and_pagination(self):
        rid = "a"*32
        run = dict(runId=rid, workflow="megai-dispatch", status="waiting", version=1)
        data = dict(host="mac", provider="pi/default", base="b"*40, sha="c"*40, card="megai#17",
                    verdict=dict(sha="c"*40, passed=True, evidence="ok"*2000), diff="λ"*4001)
        req = dict(kind="dispatch", choices=["deliver", "pause", "cancel"], data=data)
        q = dict(runId=rid, name="task-1-factory-1", kind="dispatch", askedAt="t", request=req)
        info = chat.gate(run, q)
        self.assertEqual(info["evidence"], "ok"*2000)
        self.assertIsNone(chat.gate(dict(run, version=2), q))
        self.assertIsNone(chat.gate(run, dict(q, name="task-1-hold-1")))
        with patch.object(chat, "inspect", return_value=run), patch.object(chat, "t3", return_value=[q]) as t3:
            first = self.chat_page(info["details"])
            self.assertEqual(first["pages"], 2)
            self.assertEqual(self.chat_page(first["nextPage"])["pageText"], "λ")
            data["diff"] += "!"
            with self.assertRaises(ValueError):
                chat.command(info["confirm"].removeprefix("/captain "))
            self.assertTrue(all(c.args[0] == "questions" for c in t3.call_args_list))
        data["verdict"]["sha"] = "d"*40
        self.assertIsNone(chat.gate(run, q))

    @staticmethod
    def chat_page(line):
        return chat.command(line.removeprefix("/captain "))

    def test_limits(self):
        run = dict(runId="1"*32, workflow="megai-captain", title="語"*1000, status="completed")
        tasks = [dict(id=f"T{i}", title="語"*200, check="語"*500) for i in range(1, 33)]
        for state in (dict(run, plan=dict(tasks=tasks)), dict(active=[run]*200, recent=[run]*5)):
            out = chat.render(state)
            self.assertLessEqual(len(out.encode()), 40000)
            self.assertIn(run["runId"], out)
            self.assertTrue(json.loads(out)["truncated"])
        with patch.object(chat, "inspect", return_value=dict(run, version=3, result=dict(tasks=tasks[:1]))), \
                patch.object(chat, "begin") as start:
            chat.dispatch([run["runId"], "mac", "T1=megai#9223372036854775807"])
            with self.assertRaises(ValueError):
                chat.dispatch([run["runId"], "mac", "T1=megai#9223372036854775808"])
            start.assert_called_once()

    def test_bad_input(self):
        self.assertNotIn("$@", PROMPT)
        self.chat("start  | ok", "Maqsad")
        self.chat("start " + "🐈" * 501, "Maqsad")
        self.chat("start a\nstop", "qator")
        self.chat("stop --help", "32")
        self.chat("pause id id", "/captain")
