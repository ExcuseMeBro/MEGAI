"""Integration with the installed T3 engine. Only the model call is a fixture."""
import json
import os
from contextlib import closing, contextmanager
from pathlib import Path
import select
import signal
import socket
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "t3/workflows/megai-captain.ts"
PLANNER = """
import { appendFileSync } from "node:fs";
function agent(name, options) {
  if (options.model.instanceId !== "pi" || options.model.model !== "default" ||
      options.interactionMode !== "default" || options.runtimeMode !== "approval-required" ||
      options.project !== EXPECTED_PROJECT) throw Error("planner policy");
  const input = JSON.parse(options.brief.split("\\n").at(-1));
  return Effect.gen(function* () {
    const value = yield* step(name, { returns: options.returns }, Effect.sync(() => {
      appendFileSync(join(homedir(), "calls"), input.goal + "\\n");
      const tasks = [5, 3, 1, 2, 4].map(n => ({
        id: "T" + n, title: "Task " + n, check: "Check " + n,
        dependsOn: n === 5 ? ["T3", "T4"] : n > 2 ? ["T1", "T2"] : [],
      }));
      if (input.goal === "cycle") tasks[2].dependsOn = ["T5"];
      if (input.goal === "missing") tasks[0].dependsOn = ["T6"];
      if (input.goal === "duplicate") tasks[1].id = "T5";
      if (input.goal === "empty") tasks.length = 0;
      if (input.goal === "multiline") tasks[0].title = "Task\\u20295";
      return { tasks };
    }));
    return { value };
  });
}
"""


class CaptainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), T3CODE_HOME=str(self.home))
        (self.home / "userdata").mkdir()
        (self.home / "userdata/settings.json").write_text('{"workflowsEnabled":true}')
        (self.home / "workflows").mkdir()
        source = SOURCE.read_text()
        # Fail closed if the injection seam changes. No real agent in this test.
        self.assertEqual(source.count("step, agent, ask"), 1)
        self.assertNotIn("T3.agent", source)
        expected = json.dumps(str(self.home / "PROJECTS" / "MEGAI"))
        (self.home / "workflows" / SOURCE.name).write_text(
            source.replace("step, agent, ask", "step, ask") + PLANNER.replace("EXPECTED_PROJECT", expected)
        )

    @contextmanager
    def server(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cmd = ["t3", "--no-browser", "--host", "127.0.0.1", "--port", str(port)]
        with subprocess.Popen(cmd, cwd=self.home, env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True) as proc:
            def expired(*_):
                raise TimeoutError("T3 startup")

            previous = signal.signal(signal.SIGALRM, expired)
            try:
                signal.alarm(20)
                for line in proc.stdout:
                    if "Listening on" in line:
                        break
                else:
                    self.fail("T3 exited before listening")
                # Listening precedes CLI discovery. Wait for the server to publish
                # its runtime file, not a fixed delay or a retry of workflow start.
                directory = self.home / "userdata"
                runtime = directory / "server-runtime.json"
                if hasattr(select, "kqueue"):
                    fd = os.open(directory, os.O_RDONLY)
                    try:
                        with closing(select.kqueue()) as queue:
                            event = select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                                                  flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                                  fflags=select.KQ_NOTE_WRITE)
                            queue.control([event], 0, 0)
                            while not runtime.exists():
                                if not queue.control(None, 1, 10):
                                    self.fail("T3 did not publish runtime metadata")
                    finally:
                        os.close(fd)
                else:
                    self.cli("list", "--limit", "1", "--json")
                self.assertEqual(json.loads(runtime.read_text())["port"], port)
                signal.alarm(0)
                yield
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        raise

    def cli(self, *args):
        out = subprocess.check_output(["t3", "workflow", *args], cwd=self.home,
                                      env=self.env, text=True, timeout=15)
        return json.loads(out) if "--json" in args else out

    def start(self, goal):
        payload = json.dumps(dict(goal=goal, acceptance=["Verify the result"]))
        return self.cli("start", "megai-captain", "--input", payload,
                        "--key", goal.strip() or "blank", "--json")["run"]["runId"]

    def answer(self, run, name, choice):
        self.cli("signal", json.dumps({"choice": choice}), "--run", run, "--wait", name)

    def question(self):
        question, = self.cli("questions", "--json")
        return question["name"]

    def test_restart_resume_and_cancel(self):
        with self.server():
            run = self.start("demo")
            self.assertEqual(self.question(), "review-1")
            self.answer(run, "review-1", "pause")
            self.assertEqual(self.question(), "paused-1")
        with self.server():
            self.assertEqual(self.start("demo"), run)
            self.assertEqual(self.question(), "paused-1")
            self.answer(run, "paused-1", "resume")
            self.assertEqual(self.question(), "review-2")
            self.answer(run, "review-2", "save")
            state = self.cli("show", run, "--json")["run"]
            self.assertEqual(state["status"], "completed")
            plan = state["result"]
            self.assertEqual(plan["goal"], "demo")
            self.assertEqual(plan["acceptance"], ["Verify the result"])
            self.assertEqual([t["id"] for t in plan["tasks"]], ["T1", "T2", "T3", "T4", "T5"])
            self.assertEqual(plan["tasks"][-1]["dependsOn"], ["T3", "T4"])
            self.assertEqual(plan["ready"], ["T1", "T2"])
            self.assertEqual((self.home / "calls").read_text(), "demo\n")
        with self.server():
            self.assertEqual(self.start("demo"), run)
            replay = self.cli("show", run, "--json")
            self.assertEqual(replay["run"], state)
            self.assertEqual([(s["name"], s["attempts"]) for s in replay["steps"]
                              if s["name"] == "review-2"], [("review-2", 1)])
            self.assertEqual(self.cli("questions", "--json"), [])
            self.assertEqual((self.home / "calls").read_text(), "demo\n")
            other = self.start("other")
            self.cli("cancel", other)
            self.assertEqual(self.cli("show", other, "--json")["run"]["status"], "cancelled")

    def test_cancel_during_second_pause(self):
        with self.server():
            run = self.start("demo")
            for i in (1, 2):
                self.assertEqual(self.question(), f"review-{i}")
                self.answer(run, f"review-{i}", "pause")
                self.assertEqual(self.question(), f"paused-{i}")
                if i == 1:
                    self.answer(run, "paused-1", "resume")
            self.cli("cancel", run)
            state = self.cli("show", run, "--json")["run"]
            self.assertEqual(state["status"], "cancelled")
            self.assertIsNone(state["result"])
            self.assertEqual(self.cli("questions", "--json"), [])
            self.assertEqual((self.home / "calls").read_text(), "demo\n")

    def test_refuses_invalid_goals_and_graphs(self):
        with self.server():
            invalid_plans = ["cycle", "missing", "duplicate", "empty", "multiline"]
            for goal in [" ", "two\u2028lines", *invalid_plans]:
                with self.subTest(goal=goal):
                    state = self.cli("show", self.start(goal), "--json")["run"]
                    self.assertEqual(state["status"], "stopped")
                    self.assertIsNone(state["result"])
            self.assertEqual(self.cli("questions", "--json"), [])
            self.assertEqual((self.home / "calls").read_text().splitlines(),
                             invalid_plans)


if __name__ == "__main__":
    unittest.main()
