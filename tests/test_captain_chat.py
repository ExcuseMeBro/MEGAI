"""Exercise the Pi input handler against a private T3 server."""
import json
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

    def test_pi_input(self):
        observer = self.home / "capture.ts"
        observer.write_text(OBSERVER)
        seen = self.home / "observed"

        def pi(data):
            seen.unlink(missing_ok=True)
            subprocess.run(["pi", "--offline", "--no-session", "-ne", "-nc", "-ns", "--no-mcp",
                            "-e", EXT, "-e", observer, "--prompt-template", ROOT / "pi-config/agent/prompts/captain.md",
                            "-p", "/captain " + data], env=self.env, cwd=self.home, check=True,
                           timeout=40, capture_output=True)
            return seen.read_text()

        with self.server():
            self.assertIn("qator", pi("start a\nstop"))
            self.assertIn("runId", pi("start Remove  'test' $(touch injected)"))
            self.assertIn("32", pi('stop ""'))
            self.assertEqual(self.chat("status")["plan"]["goal"], "Remove  'test' $(touch injected)")
            self.assertFalse((self.home / "injected").exists())
            plan = self.chat("save")["runId"]
            job = self.chat(f"dispatch {plan} worker " + " ".join(f"T{i}=megai#{i}" for i in range(1, 6)))["runId"]
            self.ask(job, "approve-1")
            confirm = self.chat("status")["confirm"]
            self.assertIn(confirm, pi("status"))
            self.assertIn('"sent": "approve"', pi(confirm.removeprefix("/captain ")))
            self.ask(job, "task-1-blocked")
            self.chat("stop " + job)

    def test_tool_guard(self):
        # A simulated model cannot signal approval through Bash (or a nested tool).
        with self.server():
            plan = self.chat("start guard")["runId"]
            self.chat("save " + plan)
            job = self.chat(f"dispatch {plan} mac " + " ".join(f"T{i}=megai#{i}" for i in range(1, 6)))["runId"]
            self.ask(job, "approve-1")
            guard = """
import assert from 'node:assert/strict';
const hooks = {};
const register = (await import(process.argv[1])).default;
register({on: (key, handler) => { hooks[key] = handler; }});
const result = await hooks.input({source:'rpc',text:'/captain status'}, {});
assert.match(result.text, /approve/);
const cmd = JSON.parse(result.text.split("\\n").at(-1)).confirm;
assert.ok(cmd.startsWith('/captain approve '));
assert.equal((await hooks.input({source:'rpc', text:cmd}, {})).action, 'handled');
const attempt = {toolName:'bash',input:{command:'t3 workflow signal ... --wait approve-1'}};
assert.equal((await hooks.tool_call(attempt)).block, true);
assert.equal((await hooks.tool_call({toolName:'codemode'})).block, true);
await hooks.agent_settled();
assert.equal(await hooks.tool_call(attempt), undefined);
for (const event of [{source:'extension'}, {source:'rpc',streamingBehavior:'followUp'}, {}]) {
  assert.equal((await hooks.input({...event, text:cmd}, {})).action, 'handled');
}
assert.equal(await hooks.input({source:'rpc',text:'/captainX'}, {}), undefined);
"""
            subprocess.run(["node", "--input-type=module", "-e", guard, EXT], env=self.env, cwd=self.home,
                           timeout=40, check=True)
            self.assertEqual(self.cli("questions", "--json")[0]["name"], "approve-1")

    def test_gate_binding_and_pagination(self):
        rid = "a"*32
        run = dict(runId=rid, workflow="megai-dispatch", status="waiting", version=1)
        data = dict(host="mac", provider="pi/default", base="b"*40, sha="c"*40, card="megai#17",
                    verdict=dict(sha="c"*40, passed=True, evidence="ok"), diff="λ"*4001)
        req = dict(kind="dispatch", choices=["deliver", "pause", "cancel"], data=data)
        q = dict(runId=rid, name="task-1-factory-1", kind="dispatch", askedAt="t", request=req)
        info = chat.gate(run, q)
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
