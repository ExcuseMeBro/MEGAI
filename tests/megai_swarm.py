"""megai-swarm against a stand-in T3 database, through the CLI."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts/megai_swarm.py"
CAPTAIN, MODEL = "captain-thread", "model-a"
LATER = "2099-01-01T00:00:00.000Z"
LIMITS = {"tokens": 1_000_000, "agents": 4, "concurrent": 2, "waves": 3, "hours": 4}
SCHEMA = """
create table orchestration_v2_projection_threads (thread_id text, payload_json text);
create table orchestration_v2_projection_subagents
  (subagent_id text, thread_id text, child_thread_id text, status text, started_at text, updated_at text);
create table orchestration_v2_projection_provider_turns (thread_id text, started_at text, payload_json text);
create table orchestration_v2_projection_messages (thread_id text, role text, created_at text, payload_json text);
"""


class Swarm(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.db = self.dir / "t3.sqlite"
        self.sql(None, script=SCHEMA)
        self.thread(CAPTAIN, MODEL)
        self.count = 0

    # -- stand-in T3

    def sql(self, statement, *args, script=None):
        db = sqlite3.connect(self.db)
        with db:
            db.executescript(script) if script else db.execute(statement, args)
        db.close()

    def thread(self, name, model):
        self.sql("insert into orchestration_v2_projection_threads values (?,?)",
                 name, json.dumps({"modelSelection": {"model": model}}))

    def say(self, text, by="user", at=LATER, **extra):
        self.sql("insert into orchestration_v2_projection_messages values (?,?,?,?)",
                 CAPTAIN, "user", at, json.dumps({"createdBy": by, "text": text, **extra}))

    def delegate(self, status="running", model=MODEL, parent=CAPTAIN):
        self.count += 1
        task, child = f"task-{self.count}", f"child-{self.count}"
        self.thread(child, model)
        self.sql("insert into orchestration_v2_projection_subagents values (?,?,?,?,?,?)",
                 task, parent, child, status, LATER, LATER)
        return task

    def settle(self, task, status="completed", fresh=0):
        self.sql("update orchestration_v2_projection_subagents set status=? where subagent_id=?", status, task)
        usage = {"turnTokenUsage": {"inputTokens": fresh + 900, "cachedInputTokens": 900, "outputTokens": 0}}
        self.sql("insert into orchestration_v2_projection_provider_turns values (?,?,?)",
                 "child-" + task.split("-")[1], LATER, json.dumps(usage))

    # -- CLI

    def cli(self, *args, stdin="", ok=True):
        if args[0] == "reserve" and "--thread" not in args:
            args = (*args, "--thread", CAPTAIN)
        env = {**os.environ, "MEGAI_SWARM_HOME": str(self.dir / "home"), "T3_STATE_DB": str(self.db)}
        done = subprocess.run([sys.executable, "-B", str(CLI), *args], input=stdin, env=env,
                              capture_output=True, text=True, timeout=30)
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout
        self.assertNotEqual(done.returncode, 0, done.stdout)
        return done.stderr

    def propose(self, shape="goal", **spec):
        limits = {**LIMITS, **spec.pop("limits", {})}
        out = self.cli("propose", "--thread", CAPTAIN,
                       stdin=json.dumps({"title": "t", "proof": "p", "shape": shape, "limits": limits, **spec}))
        return re.search(r"sw-[0-9a-f]{8}", out)[0], re.search(r"ok ([0-9a-f]{4})", out)[1]

    def approved(self, shape="goal", **spec):
        swarm, code = self.propose(shape, **spec)
        self.say(f"ok {code}")
        self.cli("approve", swarm)
        return swarm

    def start(self, swarm, label, slot, **kw):
        self.cli("reserve", swarm, label)
        task = self.delegate(**kw)
        self.cli("attach", swarm, str(slot), task)
        return task

    # -- approval

    def test_only_a_persons_reply_after_the_proposal_approves(self):
        swarm, code = self.propose()
        self.assertIn("proposed", self.cli("reserve", swarm, "a", ok=False))
        self.say(f"ok {code}", by="agent")
        self.say(f"ok {code}", scheduledTaskId="nightly")
        self.say(f"ok {code}", at="2000-01-01T00:00:00.000Z")
        self.say(f"do not launch, not ok {code}")
        self.assertIn("no message from the user", self.cli("approve", swarm, ok=False))
        self.say(f"ok {code}")
        self.cli("approve", swarm)
        self.assertIn("slot 1: a", self.cli("reserve", swarm, "a"))

    def test_new_limits_need_a_new_approval(self):
        swarm = self.approved(limits={"agents": 1, "concurrent": 1})
        task = self.start(swarm, "a", 1)
        self.settle(task)
        self.cli("accept", swarm, "1")
        self.assertIn("Agent limit reached", self.cli("reserve", swarm, "b", ok=False))
        card = self.cli("revise", swarm, stdin=json.dumps({"agents": 2}))
        self.assertIn("| Agents in total | 2 | 1 |", card)
        self.assertIn("proposed", self.cli("reserve", swarm, "b", ok=False))
        self.assertIn("no message", self.cli("approve", swarm, ok=False))  # the old reply does not carry over
        self.say("ok " + re.search(r"ok ([0-9a-f]{4})", card)[1])
        self.cli("approve", swarm)
        self.cli("reserve", swarm, "b")

    # -- limits

    def test_concurrency_frees_when_t3_reports_the_agent_finished_and_results_are_judged(self):
        swarm = self.approved()
        self.cli("reserve", swarm, "a", "b")
        first, second = self.delegate(), self.delegate()
        self.cli("attach", swarm, "1", first)
        self.cli("attach", swarm, "2", second)
        self.assertIn("Machine limit reached", self.cli("reserve", swarm, "c", ok=False))
        self.assertIn("judge only a finished", self.cli("accept", swarm, "1", ok=False))
        self.settle(first)
        self.assertIn("Review first: slot 1", self.cli("reserve", swarm, "c", ok=False))
        self.cli("accept", swarm, "1")
        self.cli("reserve", swarm, "c")

    def test_waves_models_and_time_are_limits(self):
        swarm = self.approved(limits={"waves": 1})
        self.assertIn("Model limit reached", self.cli("reserve", swarm, "a", "--model", "model-b", ok=False))
        self.cli("reserve", swarm, "a")
        self.cli("release", swarm, "1")  # nothing started, so the wave is not spent
        task = self.start(swarm, "a", 2)
        self.settle(task)
        self.cli("accept", swarm, "2")
        self.assertIn("Wave limit reached", self.cli("reserve", swarm, "b", ok=False))
        short = self.approved(limits={"hours": 0.0000001})
        self.sql("update orchestration_v2_projection_messages set created_at=?", "2000-01-01T00:00:00.000Z")
        path = self.dir / "home" / f"{short}.json"
        state = json.loads(path.read_text())
        state["approved_at"] = "2000-01-01T00:00:00.000Z"
        path.write_text(json.dumps(state))
        self.assertIn("Time limit reached", self.cli("reserve", short, "a", ok=False))

    def test_spend_is_measured_from_t3_and_stops_the_next_wave(self):
        swarm = self.approved(limits={"tokens": 200_000})
        # Two unfinished agents are assumed to cost 150k each.
        self.assertIn("Spend limit reached", self.cli("reserve", swarm, "a", "b", ok=False))
        self.settle(self.start(swarm, "a", 1), fresh=100_000)
        self.cli("accept", swarm, "1")
        self.assertIn("spend 0.10M/0.20M", self.cli("status", swarm))  # cached input is not counted
        self.assertIn("Spend limit reached", self.cli("reserve", swarm, "b", ok=False))

    def test_a_disallowed_model_is_caught_from_the_child_thread(self):
        swarm = self.approved()
        self.cli("reserve", swarm, "a")
        task = self.delegate(model="model-b")
        self.assertIn(f"task_cancel {task}", self.cli("attach", swarm, "1", task, ok=False))
        self.assertIn("not allowed", self.cli("status", swarm))

    def test_agents_started_outside_the_ledger_block_the_next_wave(self):
        swarm = self.approved()
        rogue = self.delegate(status="completed")
        self.assertIn(rogue, self.cli("reserve", swarm, "a", ok=False))
        self.assertIn("UNTRACKED", self.cli("status", swarm))
        self.cli("adopt", swarm, rogue)
        self.cli("accept", swarm, "1")
        self.cli("reserve", swarm, "a")

    def test_attach_takes_only_this_captains_own_task_once(self):
        swarm = self.approved()
        self.cli("reserve", swarm, "a", "b")
        self.assertIn("no task", self.cli("attach", swarm, "1", self.delegate(parent="other"), ok=False))
        self.assertIn("no task", self.cli("attach", swarm, "1", "missing", ok=False))
        mine = self.delegate()
        self.cli("attach", swarm, "1", mine)
        self.assertIn("already recorded", self.cli("attach", swarm, "2", mine, ok=False))

    # -- shapes and ending

    def test_sweep_counts_accepted_items_and_retries_rejected_ones(self):
        swarm = self.approved("sweep", items=["x", "y"])
        self.assertIn("not open work", self.cli("reserve", swarm, "z", ok=False))
        task = self.start(swarm, "x", 1)
        self.assertIn("not open work", self.cli("reserve", swarm, "x", ok=False))
        self.settle(task, status="failed")
        self.cli("reject", swarm, "1", "--note", "crashed")
        self.settle(self.start(swarm, "x", 2))
        self.cli("accept", swarm, "2")
        self.assertIn("not accepted yet: y", self.cli("end", swarm, "--met", "done", ok=False))
        self.settle(self.start(swarm, "y", 3))
        self.assertIn("accept or reject", self.cli("end", swarm, "--met", "done", ok=False))
        self.cli("accept", swarm, "3")
        self.assertIn("met", self.cli("end", swarm, "--met", "both accepted"))
        self.assertIn("is met", self.cli("reserve", swarm, "x", ok=False))

    def test_hillclimb_measures_every_wave_stops_without_progress_and_needs_the_target(self):
        swarm = self.approved("hillclimb", metric={"name": "ms", "baseline": 100, "target": 50},
                              limits={"agents": 9, "waves": 9})
        for slot, value in ((1, 100), (2, 110)):
            self.settle(self.start(swarm, "try", slot))
            self.cli("accept", swarm, str(slot))
            self.assertIn("measure the metric", self.cli("reserve", swarm, "try", ok=False))
            self.cli("measure", swarm, str(value))
        self.assertIn("No progress", self.cli("reserve", swarm, "try", ok=False))
        self.assertIn("not reached", self.cli("end", swarm, "--met", "done", ok=False))
        self.cli("measure", swarm, "49")
        self.cli("end", swarm, "--met", "49 ms")

    def test_build_parts_may_not_share_files(self):
        parts = [{"name": "api", "paths": ["src/"]}, {"name": "web", "paths": ["src/web"]}]
        spec = {"title": "t", "proof": "p", "shape": "build", "parts": parts, "limits": LIMITS}
        self.assertIn("overlap", self.cli("propose", "--thread", CAPTAIN, stdin=json.dumps(spec), ok=False))

    def test_bad_limits_are_refused(self):
        for limits in ({**LIMITS, "agents": 0}, {**LIMITS, "budget": 1}, {k: v for k, v in LIMITS.items() if k != "tokens"}):
            spec = {"title": "t", "proof": "p", "limits": limits}
            self.assertIn("limits", self.cli("propose", "--thread", CAPTAIN, stdin=json.dumps(spec), ok=False))

    def test_unreadable_t3_state_starts_nothing(self):
        swarm = self.approved()
        self.sql("drop table orchestration_v2_projection_subagents")
        self.assertIn("cannot read T3 state", self.cli("reserve", swarm, "a", ok=False))
        self.db.unlink()
        self.assertIn("T3 state not found", self.cli("reserve", swarm, "a", ok=False))


    # -- review findings

    def test_a_quoted_or_conditional_reply_does_not_approve(self):
        swarm, code = self.propose()
        for reply in (f"> ok {code}\nDo not start yet", f"ok {code}?", f"ok {code} but not yet", f"ok {code}, start"):
            self.say(reply)
        self.assertIn("no message from the user", self.cli("approve", swarm, ok=False))
        self.say(f"  OK {code}. ")
        self.cli("approve", swarm)

    def test_a_finished_agent_without_usage_is_not_free_and_a_vanished_one_blocks(self):
        swarm = self.approved(limits={"tokens": 200_000})
        task = self.start(swarm, "a", 1)
        self.sql("update orchestration_v2_projection_subagents set status='completed' where subagent_id=?", task)
        self.cli("accept", swarm, "1")
        self.assertIn("Spend limit reached", self.cli("reserve", swarm, "b", ok=False))
        self.sql("delete from orchestration_v2_projection_subagents where subagent_id=?", task)
        self.assertIn("no longer shows", self.cli("reserve", swarm, "b", ok=False))
        self.assertIn("spend unmeasurable", self.cli("end", swarm, "--stopped", "gone"))  # it can still be closed

    def test_a_wrong_or_unreadable_model_blocks_until_it_is_rejected(self):
        swarm = self.approved()
        self.cli("reserve", swarm, "a")
        task = self.delegate(model="model-b")
        self.cli("attach", swarm, "1", task, ok=False)
        self.assertIn("Model limit reached", self.cli("reserve", swarm, "b", ok=False))
        self.settle(task)
        self.assertIn("reject", self.cli("accept", swarm, "1", ok=False))
        self.cli("reject", swarm, "1", "--note", "wrong model")
        self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?",
                 json.dumps({"modelSelection": {"model": "model-b"}}), CAPTAIN)
        self.assertIn("Model limit reached", self.cli("reserve", swarm, "b", ok=False))  # captain switched model
        self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?",
                 json.dumps({"modelSelection": {"model": MODEL}}), CAPTAIN)
        self.cli("reserve", swarm, "b")
        unknown = self.delegate()
        self.sql("delete from orchestration_v2_projection_threads where thread_id=?", "child-2")
        self.assertIn("cannot be verified", self.cli("attach", swarm, "2", unknown, ok=False))

    def test_an_agent_started_while_approval_was_pending_is_seen(self):
        swarm, code = self.propose()
        early = self.delegate()
        self.sql("update orchestration_v2_projection_subagents set started_at=? where subagent_id=?",
                 "2098-01-01T00:00:00.000Z", early)
        self.say(f"ok {code}")
        self.cli("approve", swarm)
        self.assertIn(early, self.cli("reserve", swarm, "a", ok=False))
        self.assertIn("attached", self.cli("adopt", swarm, early))

    def test_the_target_counts_only_when_measured_after_the_last_wave(self):
        metric = {"name": "ms", "baseline": 100, "target": 50}
        swarm = self.approved("hillclimb", metric=metric, limits={"agents": 9, "waves": 9})
        self.cli("measure", swarm, "40")
        task = self.start(swarm, "try", 1)
        self.assertIn("still", self.cli("measure", swarm, "40", ok=False))
        self.settle(task)
        self.cli("accept", swarm, "1")
        self.assertIn("after wave 1", self.cli("end", swarm, "--met", "done", ok=False))
        self.cli("measure", swarm, "100")
        self.cli("measure", swarm, "100")  # a second reading of one wave is not a second stalled wave
        self.cli("reserve", swarm, "try")

    def test_numbers_must_be_finite(self):
        swarm = self.approved(metric={"name": "ms", "baseline": 100, "target": 50})
        for value in ("nan", "inf", "-inf"):
            self.assertIn("finite", self.cli("measure", swarm, "--", value, ok=False))
        for bad in ('"metric": {"name": "m", "baseline": NaN, "target": 1}, "limits": ' + json.dumps(LIMITS),
                    '"limits": ' + json.dumps(LIMITS).replace('"hours": 4', '"hours": Infinity')):
            self.cli("propose", "--thread", CAPTAIN, stdin='{"title": "t", "proof": "p", %s}' % bad, ok=False)

    def test_only_the_owning_thread_reserves_and_sees_its_swarm(self):
        swarm = self.approved()
        self.thread("other", MODEL)
        self.assertIn("another thread", self.cli("reserve", swarm, "a", "--thread", "other", ok=False))
        self.assertNotIn(swarm, self.cli("status", "--thread", "other"))
        self.assertIn(swarm, self.cli("status", "--thread", CAPTAIN))

    def test_the_same_folder_spelled_differently_still_overlaps(self):
        for other in ("./src/web", "src//web", "src/./web/", "src/api/../web", "/src/web"):
            parts = [{"name": "a", "paths": ["src/web"]}, {"name": "b", "paths": [other]}]
            spec = {"title": "t", "proof": "p", "shape": "build", "parts": parts, "limits": LIMITS}
            self.cli("propose", "--thread", CAPTAIN, stdin=json.dumps(spec), ok=False)


if __name__ == "__main__":
    unittest.main()
