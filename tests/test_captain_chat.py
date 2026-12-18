"""Exercise the Pi command's exact shell boundary against a private T3 server."""
import json
import subprocess
import unittest

import megai_captain as core
import test_captain_dispatch as dispatch

ROOT = core.SOURCE.parents[2]
PROMPT = (ROOT / "pi-config/agent/prompts/captain.md").read_text()
SHELL = PROMPT.split("\x60\x60\x60sh\n")[1].split("\n\x60\x60\x60")[0]


class Chat(unittest.TestCase):
    server = core.CaptainTest.server
    cli = core.CaptainTest.cli
    ask = dispatch.Dispatch.ask

    def setUp(self):
        dispatch.Dispatch.setUp(self)

    def chat(self, data, error=None):
        result = subprocess.run(["bash", "-c", SHELL.replace("\nDATA\n", "\n" + data + "\n")],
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
            self.assertEqual(plan["goal"], goal.split(" |")[0])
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

    def test_dispatch_needs_workflow_confirmation(self):
        with self.server():
            run = self.chat("start one")["runId"]
            self.chat("save " + run)
            prefix = "dispatch " + run + " worker "
            self.chat(prefix + "T1=megai#1", "barcha")
            self.chat(prefix + "T1=megai#1 T2=megai#1", "alohida")
            cards = " ".join(f"T{i}=megai#{i}" for i in range(1, 6))
            job = self.chat(prefix + cards)["runId"]
            self.ask(job, "approve-1")
            self.assertIn("approve", self.chat("status " + job)["choices"])
            self.chat("approve " + job, "/captain")
            self.chat("deliver " + job, "/captain")
            self.chat("pause " + job)
            self.ask(job, "approve-hold-1")
            self.chat("resume " + job)
            self.ask(job, "approve-2")
            self.assertEqual(self.chat("stop " + job)["status"], "cancelled")
            self.assertFalse((self.home / ".megai/captain/leases.db").exists())

    def test_foreign_run(self):
        src = self.home / "workflows/megai-captain.ts"
        (src.parent / "other.ts").write_text(src.read_text().replace('"megai-captain"', '"other"'))
        with self.server():
            payload = json.dumps(dict(goal="foreign", acceptance=["check"]))
            rid = self.cli("start", "other", "--input", payload, "--key", "test", "--json")["run"]["runId"]
            self.chat("stop " + rid, "Captain ishi emas")
            self.assertEqual(self.chat("status")["recent"], [])
            self.assertEqual(self.cli("questions", "--json")[0]["runId"], rid)

    def test_bad_input(self):
        self.assertTrue(PROMPT.endswith("\n$@\n"))
        self.chat("start  | ok", "Maqsad")
        self.chat("start " + "🐈" * 501, "Maqsad")
        self.chat("start a\nstop", "qator")
        self.chat("stop --help", "32")
        self.chat("pause id id", "/captain")
