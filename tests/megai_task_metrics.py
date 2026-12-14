#!/usr/bin/env python3
"""Contracts for scripts/megai_task_metrics.py (megai#1792).

Fixtures are hand-written from the Pi and Claude Code JSONL schemas; they hold
no real user data. Expected numbers are computed by hand from the fixture
timestamps in the comments, not by the code under test.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/megai_task_metrics.py"
spec = importlib.util.spec_from_file_location("megai_task_metrics", SCRIPT)
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)

SECRET = "sk-abcdef1234567890abcdef1234"


class CollectionTest(unittest.TestCase):
    def test_strict_records(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bad.jsonl"
            for source in metrics.PARSERS:
                for data in (b'{"type":"attachment",', b'\xff', b'{"text":"0123456789"}', b'[]'):
                    with self.subTest(source=source, data=data), patch.object(metrics, "MAX_LINE", 20):
                        path.write_bytes(b'{}\n' + data + b'\n')
                        metrics.collect([(source, root)], 0, 300, 1)
                        with self.assertRaises(ValueError):
                            metrics.collect([(source, root)], 0, 300, 1, strict_io=True)

    def test_installed_worker_never_reads_board(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            for i in range(5):
                write_jsonl(home / f".pi/agent/sessions/session{i}.jsonl", pi_fixture())
            db = home / "brokan/brokan.db"
            db.parent.mkdir()
            db.touch()
            core = home / ".local/lib/megai-team"
            core.mkdir(parents=True)
            for name in ("megai_team.py", "megai_task_metrics.py"):
                (core / name).write_bytes(SCRIPT.with_name(name).read_bytes())
            launch = SCRIPT.with_name("megai_team_worker.py").read_bytes()
            script = """import runpy, sys
def guard(event, args):
    if event == 'sqlite3.connect':
        raise AssertionError('board read')
sys.addaudithook(guard)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name='__main__')
"""
            for command, flags in (("megai-task-metrics", ["--task", "megai#1790", "--since", "3650d", "--json", "--jobs", "2"]),
                                   ("megai-team", ["--discover"])):
                entry = home / command
                entry.write_bytes(launch)
                proc = subprocess.run([sys.executable, "-I", "-c", script, str(entry), *flags],
                                      capture_output=True, timeout=10, env={**os.environ, "HOME": root})
                self.assertEqual(0, proc.returncode, proc.stderr)
                data = json.loads(proc.stdout)
                if command == "megai-team":
                    self.assertEqual(data["host"], "worker")
                else:
                    self.assertEqual(data["sessions"][0]["task"], "megai#1790")
                    self.assertNotIn("brokan", data["tasks"][0])

    def test_strict_collection_rejects_unreadable_session(self):
        with tempfile.TemporaryDirectory() as root:
            write_jsonl(Path(root) / "ok.jsonl", pi_fixture())
            bad = Path(root) / "unreadable.jsonl"
            bad.touch()
            def read(path, *args, **kwargs):
                if Path(path) == bad:
                    raise PermissionError("private")
                return open(path, *args, **kwargs)
            with patch.object(metrics, "open", read, create=True):
                roots = [("pi", root)]
                self.assertEqual(["megai#1790"], [s["task"] for s in metrics.collect(roots, 0, 300, 1)])
                with self.assertRaises(PermissionError):
                    metrics.collect(roots, 0, 300, 1, strict_io=True)
            with patch("os.scandir", side_effect=PermissionError("private")):
                with self.assertRaises(PermissionError):
                    metrics.collect(roots, 0, 300, 1, strict_io=True)


def ts(minute, second=0, hour=10):
    return f"2026-12-06T{hour:02d}:{minute:02d}:{second:02d}.000Z"


def pi_fixture():
    # Seconds from 10:00:00 -> event, and the category of the gap it closes.
    usage = {"input": 100, "output": 20, "cacheRead": 1000, "cacheWrite": 5, "totalTokens": 1125}
    zero = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 0}

    def asst(at, content, stop="toolUse", use=usage, **extra):
        msg = {"role": "assistant", "content": content, "provider": "openai-codex",
               "model": "gpt-test", "usage": use, "stopReason": stop, "durationMs": 1000}
        msg.update(extra)
        return {"type": "message", "id": f"a{at}", "timestamp": at, "message": msg}

    def call(cid, name, args):
        return {"type": "toolCall", "id": cid, "name": name, "arguments": args}

    def result(at, cid, name, error=False):
        return {"type": "message", "id": f"r{at}", "timestamp": at, "message": {
            "role": "toolResult", "toolCallId": cid, "toolName": name,
            "content": [{"type": "text", "text": "out"}], "isError": error}}

    def user(at, text):
        return {"type": "message", "id": f"u{at}", "timestamp": at,
                "message": {"role": "user", "content": [{"type": "text", "text": text}]}}

    return [
        {"type": "session", "version": 3, "id": "pi-1", "timestamp": ts(0, 0), "cwd": "/tmp/proj"},
        {"type": "session_info", "id": "i", "timestamp": ts(0, 1), "name": "Fix login"},  # other 1
        user(ts(0, 2), "work on megai#1790 please"),  # user 1
        asst(ts(0, 12), [call("c1", "bash", {"command": "npm test", "timeout": 600})]),  # model 10
        result(ts(5, 12), "c1", "bash", error=True),  # tool 300
        asst(ts(5, 20), [call("c2", "bash", {"command": "npm test", "timeout": 600})]),  # model 8
        result(ts(7, 20), "c2", "bash"),  # tool 120
        asst(ts(7, 30), [], stop="error", use=zero, errorMessage='429: {"message":"Rate limit"}'),  # provider 10
        asst(ts(8, 30), [call("c3", "bash", {"command": f'curl -H "Authorization: Bearer {SECRET}" https://x.test'})]),  # model 60
        result(ts(8, 31), "c3", "bash"),  # tool 1
        {"type": "compaction", "id": "k", "timestamp": ts(8, 40), "summary": "s", "tokensBefore": 1},  # compaction 9
        asst(ts(9, 0), [{"type": "text", "text": "done"}], stop="stop"),  # model 20
        user(ts(30, 0), "continue"),  # user 1260 -> idle gap
        asst(ts(30, 10), [{"type": "text", "text": "ok"}], stop="stop"),  # model 10
    ]


def claude_fixture():
    base = {"sessionId": "cc-1", "isSidechain": False, "cwd": "/tmp/proj"}

    def entry(kind, at, **fields):
        return {"type": kind, "timestamp": ts(*at, hour=9), **base, **fields}

    def asst(at, mid, content, **extra):
        msg = {"id": mid, "role": "assistant", "model": "claude-test", "content": content,
               "usage": {"input_tokens": 10, "cache_read_input_tokens": 500,
                         "cache_creation_input_tokens": 50, "output_tokens": 30}}
        return entry("assistant", at, message=msg, **extra)

    def tool_result(at, tid, error=False):
        return entry("user", at, message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": "out", "is_error": error}]})

    return [
        entry("user", (0, 0), message={"role": "user", "content":
              "<system-reminder>rules mention megai#1620</system-reminder> do task megai#1792"}),
        {"type": "api-request", "sessionId": "cc-1", "timestamp": ts(0, 1, hour=9), "params": {}},  # stall 1
        asst((0, 5), "m1", [{"type": "thinking", "thinking": "..."}]),  # model 4
        asst((0, 6), "m1", [{"type": "tool_use", "id": "t1", "name": "Bash",
                             "input": {"command": "pytest -q", "description": "run"}}]),  # model 1
        tool_result((10, 6), "t1"),  # tool 600
        entry("system", (10, 30), subtype="api_error", error={"message": "Connection error."},
              retryAttempt=1, retryInMs=1000),  # provider 24
        entry("assistant", (11, 0), isApiErrorMessage=True, apiErrorStatus=429, error="rate_limit",
              message={"id": "e1", "role": "assistant", "content": [{"type": "text", "text": "x"}]}),  # provider 30
        asst((11, 30), "m2", [{"type": "tool_use", "id": "t2", "name": "mcp__brokan__get_task",
                               "input": {"id": "megai#1792"}}]),  # model 30
        tool_result((11, 31), "t2", error=True),  # tool 1
        entry("system", (12, 0), subtype="compact_boundary", compactMetadata={"trigger": "auto"}),  # compaction 29
        asst((12, 10), "m3", [{"type": "text", "text": "done"}]),  # model 10
        entry("user", (40, 0), message={"role": "user", "content": "thanks"}),  # user 1670
        asst((40, 5), "m4", [{"type": "text", "text": "bye"}]),  # model 5
    ]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


class FixtureMixin:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.pi_root = root / "pi"
        self.claude_root = root / "claude"
        write_jsonl(self.pi_root / "--tmp-proj--" / "2026-12-06T10-00-00_pi-1.jsonl", pi_fixture())
        write_jsonl(self.claude_root / "-tmp-proj" / "cc-1.jsonl", claude_fixture())

    def tearDown(self):
        self.temp.cleanup()

    def session(self, source):
        path = next((self.pi_root if source == "pi" else self.claude_root).rglob("*.jsonl"))
        return metrics.analyze_file((source, str(path), 300))


class PiSessionTests(FixtureMixin, unittest.TestCase):
    def test_durations_by_category(self):
        s = self.session("pi")
        self.assertEqual(s["wall_s"], 1810)
        self.assertEqual(s["time_s"], {"model": 108, "tool": 421, "user_wait": 1261,
                                       "provider_error": 10, "compaction": 9, "other": 1})
        self.assertEqual(s["tool_time_s"], {"bash": 421})

    def test_counts_tokens_task_and_retry(self):
        s = self.session("pi")
        self.assertEqual((s["tool_calls"], s["failed_tool_calls"]), (3, 1))
        self.assertEqual((s["retries"], s["retries_after_error"]), (1, 1))
        self.assertEqual(s["provider_errors"], {"429": 1})
        self.assertEqual(s["compactions"], 1)
        # 5 assistant messages with usage; the error message had zero usage.
        self.assertEqual(s["tokens"], {"input": 500, "cache_read": 5000, "cache_write": 25, "output": 100})
        self.assertEqual(s["task"], "megai#1790")
        self.assertEqual(s["title"], "Fix login")

    def test_idle_gap_detection(self):
        s = self.session("pi")
        # Only the 21-minute wait for the user; the 300 s tool wait is not idle and not > 300.
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]], [(1260, "user")])

    def test_slowest_tools_and_redaction(self):
        s = self.session("pi")
        top = s["slowest_tools"]
        self.assertEqual([(t["tool"], t["seconds"]) for t in top[:2]], [("bash", 300), ("bash", 120)])
        self.assertEqual(top[0]["head"], "npm test")
        self.assertTrue(top[0]["error"])
        blob = json.dumps(s)
        self.assertNotIn(SECRET, blob)
        self.assertNotIn("abcdef1234567890", blob)
        self.assertNotIn("work on", blob)  # no prompt text


class PiStallTests(unittest.TestCase):
    def test_resume_is_idle_and_recorded_duration_splits_stall(self):
        rows = [
            {"type": "session", "id": "pi-2", "timestamp": ts(0, 0), "cwd": "/tmp/p"},
            {"type": "model_change", "id": "m", "timestamp": ts(20, 0), "provider": "x", "modelId": "y"},  # idle 1200
            {"type": "message", "id": "u", "timestamp": ts(20, 1),
             "message": {"role": "user", "content": [{"type": "text", "text": "go"}]}},  # user 1
            {"type": "message", "id": "a", "timestamp": ts(20, 11), "message": {
                "role": "assistant", "stopReason": "toolUse", "durationMs": 10000, "content": [
                    {"type": "toolCall", "id": "c1", "name": "ipython",
                     "arguments": {"code": "import time\ntime.sleep(1)"}}]}},  # model 10
            # A cache-warm ping mid-run is not activity: it must not split the tool gap.
            {"type": "usage", "id": "w", "kind": "cache_warm", "timestamp": ts(30, 0),
             "usage": {"input": 7, "output": 0, "cacheRead": 0, "cacheWrite": 0}},
            # The run took 2 s by its own clock, but the result landed 900 s after the call.
            {"type": "message", "id": "r", "timestamp": ts(35, 11), "message": {
                "role": "toolResult", "toolCallId": "c1", "toolName": "ipython", "durationMs": 2000,
                "isError": False, "content": []}},
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "s.jsonl"
            write_jsonl(path, rows)
            s = metrics.analyze_file(("pi", str(path), 300))
        self.assertEqual(s["wall_s"], 2111)
        self.assertEqual(s["time_s"], {"user_wait": 1201, "model": 10, "tool": 2, "stall": 898})
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]],
                         [(1200, "resume"), (898, "tool_result:stall")])
        self.assertEqual((s["slowest_tools"][0]["seconds"], s["slowest_tools"][0]["head"]), (2.0, "import time"))
        self.assertEqual(s["tokens"]["input"], 7)


class ClaudeMetaTests(unittest.TestCase):
    def test_notifications_are_background_and_caveats_are_resume(self):
        def e(kind, at, **f):
            return {"type": kind, "timestamp": ts(*at, hour=9), "sessionId": "cc-2", **f}
        rows = [
            e("user", (0, 0), message={"role": "user", "content": "go"}),
            e("assistant", (0, 10), message={"id": "m1", "role": "assistant", "content": [
                {"type": "text", "text": "started a background job"}]}),  # model 10
            e("user", (20, 10), isMeta=True, origin={"kind": "task-notification"},
              message={"role": "user", "content": "<task-notification>x</task-notification>"}),  # background 1200
            e("assistant", (20, 20), message={"id": "m2", "role": "assistant", "content": []}),  # model 10
            e("user", (50, 20), isMeta=True,
              message={"role": "user", "content": "<local-command-caveat>x</local-command-caveat>"}),  # resume 1800
            e("user", (50, 21), message={"role": "user", "content": "next"}),  # user 1
            e("assistant", (50, 30), message={"id": "m3", "role": "assistant", "content": []}),  # model 9
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cc-2.jsonl"
            write_jsonl(path, rows)
            s = metrics.analyze_file(("claude", str(path), 300))
        self.assertEqual(s["time_s"], {"model": 29, "background_wait": 1200, "user_wait": 1801})
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]],
                         [(1200, "background"), (1800, "resume")])


class ClaudeSessionTests(FixtureMixin, unittest.TestCase):
    def test_durations_by_category(self):
        s = self.session("claude")
        self.assertEqual(s["wall_s"], 2405)
        self.assertEqual(s["time_s"], {"model": 50, "stall": 1, "tool": 601, "user_wait": 1670,
                                       "provider_error": 54, "compaction": 29})
        self.assertEqual(s["tool_time_s"], {"Bash": 600, "mcp__brokan__get_task": 1})

    def test_tools_waiting_for_a_person_are_user_wait(self):
        rows = [
            {"type": "assistant", "timestamp": ts(0, 0, hour=9), "sessionId": "cc-3", "message": {
                "id": "m1", "role": "assistant", "content": [
                    {"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": {"questions": []}}]}},
            {"type": "user", "timestamp": ts(15, 0, hour=9), "sessionId": "cc-3", "message": {
                "role": "user", "content": [{"type": "tool_result", "tool_use_id": "q1", "content": "a"}]}},
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cc-3.jsonl"
            write_jsonl(path, rows)
            s = metrics.analyze_file(("claude", str(path), 300))
        self.assertEqual(s["time_s"], {"user_wait": 900})
        self.assertEqual(s["tool_time_s"], {})
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]], [(900, "tool_result")])
        self.assertEqual(s["slowest_tools"][0]["tool"], "AskUserQuestion")

    def test_reply_gap_without_duration_over_30_min_is_a_stall(self):
        rows = [
            {"type": "user", "timestamp": ts(0, 0, hour=9), "sessionId": "cc-4",
             "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "timestamp": ts(40, 0, hour=9), "sessionId": "cc-4",
             "message": {"id": "m1", "role": "assistant", "content": []}},  # 2400 s: stall
            {"type": "user", "timestamp": ts(40, 5, hour=9), "sessionId": "cc-4",
             "message": {"role": "user", "content": "more"}},
            {"type": "assistant", "timestamp": ts(55, 5, hour=9), "sessionId": "cc-4",
             "message": {"id": "m2", "role": "assistant", "content": []}},  # 900 s: model
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cc-4.jsonl"
            write_jsonl(path, rows)
            s = metrics.analyze_file(("claude", str(path), 300))
        self.assertEqual(s["time_s"], {"stall": 2400, "user_wait": 5, "model": 900})
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]], [(2400, "assistant:stall")])

    def test_counts_dedup_tokens_and_task(self):
        s = self.session("claude")
        self.assertEqual((s["tool_calls"], s["failed_tool_calls"]), (2, 1))
        self.assertEqual(s["provider_errors"], {"network": 1, "429": 1})
        self.assertEqual(s["compactions"], 1)
        # m1 is split across two entries and counted once: m1..m4 = 4 messages.
        self.assertEqual(s["tokens"], {"input": 40, "cache_read": 2000, "cache_write": 200, "output": 120})
        self.assertEqual(s["task"], "megai#1792")
        self.assertNotIn("megai#1620", s["task_ids"])
        self.assertEqual([(g["seconds"], g["ended_by"]) for g in s["idle_gaps"]], [(1670, "user")])
        self.assertEqual(s["slowest_tools"][0]["head"], "pytest -q")


class RedactionTests(unittest.TestCase):
    def test_secrets_are_redacted(self):
        home = os.path.expanduser("~")
        cases = [
            f"export OPENAI_API_KEY={SECRET}",
            "curl -H 'Authorization: Bearer abc.def.ghi' x",
            "git clone https://user:hunter2pass@github.com/o/r",
            "gh auth ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123",
            "psql --password=hunter2pass db",
            "echo eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJlc2ln",
        ]
        for case in cases:
            out = metrics.redact(case)
            for bad in (SECRET, "abc.def.ghi", "hunter2pass", "ABCDEFGHIJKLMNOP", "eyJhbGciOiJIUzI1NiJ9"):
                self.assertNotIn(bad, out, case)
        self.assertEqual(metrics.redact(f"cat {home}/x.txt"), "cat ~/x.txt")
        self.assertEqual(metrics.command_head("bash", {"command": "\n  ls   -la\nrm x"}), "ls -la")
        self.assertLessEqual(len(metrics.command_head("bash", {"command": "y" * 500})), 60)
        started = __import__("time").monotonic()
        metrics.command_head("ipython", {"code": "a" * 2_000_000})
        self.assertLess(__import__("time").monotonic() - started, 1.0)


class CliTests(FixtureMixin, unittest.TestCase):
    def run_cli(self, *args):
        cmd = [sys.executable, str(SCRIPT), "--pi-root", str(self.pi_root), "--claude-root",
               str(self.claude_root), "--brokan-db", str(Path(self.temp.name) / "none.db"),
               "--since", "3650d", *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    def test_json_task_filter_and_summary(self):
        proc = self.run_cli("--json", "--task", "megai#1792")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual([s["source"] for s in data["sessions"]], ["claude"])
        self.assertEqual(data["tasks"][0]["task"], "megai#1792")
        self.assertEqual(data["summary"]["time_s"]["tool"], 601)
        self.assertNotIn(SECRET, proc.stdout)

    def test_text_report_source_and_top(self):
        proc = self.run_cli("--source", "pi", "--top", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("megai#1790", proc.stdout)
        self.assertNotIn("megai#1792", proc.stdout)
        self.assertIn("Biggest time sinks", proc.stdout)
        self.assertEqual(proc.stdout.count("npm test"), 1)
        self.assertNotIn(SECRET, proc.stdout)


class StructuralHeadTests(unittest.TestCase):
    def test_separate_credential_arguments_never_printed(self):
        from importlib import util
        spec = util.spec_from_file_location("m", SCRIPT); m = util.module_from_spec(spec); spec.loader.exec_module(m)
        for cmd in ("curl --user bob:hunter2 https://api.example.invalid", "curl -u bob:hunter2 x", "mysql -p hunter2 db",
                    "curl -H 'X-Key: hunter2' https://x", "git push origin dev"):
            head = m.command_head("bash", {"command": cmd})
            self.assertNotIn("hunter2", head, cmd)
            self.assertNotIn("bob", head, cmd)
        self.assertEqual(m.command_head("bash", {"command": "git push origin dev"}), "git push origin dev")


def codex_fixture():
    # Seconds from 10:00:00 -> event, and the category of the gap it closes.
    #    0  session_meta / instructions / prompt (no events: Codex sends AGENTS.md as user text)
    #    0  task_started            first event
    #    5  reasoning               model 5
    #    6  exec call c1            model 1
    #   36  c1 output, exit 0       tool 30
    #   40  function_call c2        model 4
    #   50  c2 output, exit 1       tool 10 (failed)
    #   52  assistant message       model 2
    #   52  task_complete           0
    #  652  task_started            user_wait 600 (idle gap)
    #  655  assistant message       model 3
    # totals: model 15, tool 40, user_wait 600, wall 655
    def item(second, body, minute=0):
        return {"timestamp": ts(minute, second), "type": "response_item", "payload": body}

    def event(second, body, minute=0):
        return {"timestamp": ts(minute, second), "type": "event_msg", "payload": body}

    return [
        {"timestamp": ts(0), "type": "session_meta", "payload": {"session_id": "cx-1", "cwd": "/tmp/proj-cx"}},
        {"timestamp": ts(0), "type": "turn_context", "payload": {"model": "gpt-test", "cwd": "/tmp/proj-cx"}},
        item(0, {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions\n\nrules mention megai#1166 and megai#1166"},
            {"type": "input_text", "text": "<environment_context>\n<cwd>/tmp/proj-cx</cwd> megai#1166"},
            {"type": "input_text", "text": f"work on megai#1796 with key {SECRET}"}]}),
        event(0, {"type": "task_started", "turn_id": "t1"}),
        item(5, {"type": "reasoning"}),
        item(6, {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": f"run('npm test', '{SECRET}')"}),
        item(36, {"type": "custom_tool_call_output", "call_id": "c1", "output": [
            {"type": "input_text", "text": "Script completed\nWall time 30.0 seconds\nOutput:\n"},
            # the envelope's exit_code counts, not one quoted in the command's own output
            {"type": "input_text", "text": '{"exit_code":0,"output":"ok"}'},
            {"type": "input_text", "text": 'log line: "exit_code": 1'}]}),
        item(40, {"type": "function_call", "call_id": "c2", "name": "shell", "arguments": '{"command": "false"}'}),
        item(50, {"type": "function_call_output", "call_id": "c2", "output": '{"output":"boom","metadata":{"exit_code":1}}'}),
        item(52, {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]}),
        event(52, {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 1000, "cached_input_tokens": 400, "output_tokens": 30}}}),
        event(52, {"type": "task_complete", "duration_ms": 52000}),
        event(52, {"type": "task_started", "turn_id": "t2"}, minute=10),
        item(55, {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}, minute=10),
        event(55, {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 1500, "cached_input_tokens": 900, "output_tokens": 50}}}, minute=10),
    ]


class CodexSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "codex"
        self.path = self.root / "2026/12/06/rollout-2026-12-06T10-00-00-cx-1.jsonl"
        write_jsonl(self.path, codex_fixture())
        self.session = metrics.analyze_file(("codex", str(self.path), 300))

    def tearDown(self):
        self.temp.cleanup()

    def test_durations_by_category(self):
        self.assertEqual(self.session["time_s"], {"model": 15, "tool": 40, "user_wait": 600})
        self.assertEqual(self.session["wall_s"], 655)
        self.assertEqual(self.session["tool_time_s"], {"exec": 30, "shell": 10})
        self.assertEqual([g["seconds"] for g in self.session["idle_gaps"]], [600])

    def test_failures_by_tool_tokens_and_identity(self):
        self.assertEqual(self.session["tool_calls"], 2)
        self.assertEqual(self.session["failed_tool_calls"], 1)
        self.assertEqual(self.session["failed_by_tool"], {"shell": 1})
        self.assertEqual(self.session["calls_by_tool"], {"exec": 1, "shell": 1})
        # the last cumulative count: 1500 input of which 900 cached
        self.assertEqual(self.session["tokens"], {"input": 600, "cache_read": 900, "cache_write": 0, "output": 50})
        self.assertEqual((self.session["id"], self.session["project"], self.session["models"]),
                         ("cx-1", "proj-cx", ["gpt-test"]))

    def test_task_comes_from_the_prompt_not_from_injected_rules(self):
        self.assertEqual(self.session["task"], "megai#1796")
        self.assertEqual(self.session["task_ids"], ["megai#1796"])

    def test_prompt_words_are_never_a_report_label(self):
        self.assertIsNone(self.session["title"])

    def test_cli_reads_codex_and_lists_failures_by_tool(self):
        cmd = [sys.executable, str(SCRIPT), "--source", "codex", "--codex-root", str(self.root),
               "--brokan-db", str(Path(self.temp.name) / "none.db"), "--since", "3650d"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[codex]", proc.stdout)
        self.assertNotIn("work on", proc.stdout)
        self.assertIn("== Failed tool calls by tool ==", proc.stdout)
        self.assertRegex(proc.stdout, r"1 of\s+1\s+100\.0%\s+shell")
        self.assertNotIn(SECRET, proc.stdout)
        data = json.loads(subprocess.run(cmd + ["--json"], capture_output=True, text=True, timeout=60).stdout)
        self.assertEqual(data["summary"]["failed_by_tool"], {"shell": 1})
        self.assertNotIn(SECRET, json.dumps(data))


class DefaultRootTests(unittest.TestCase):
    def test_every_claude_home_and_codex_are_read_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            write_jsonl(home / ".claude/projects/-a/one.jsonl", claude_fixture())
            write_jsonl(home / ".claude-3/projects/-b/three.jsonl", claude_fixture())
            write_jsonl(home / ".codex/sessions/2026/12/06/rollout-x.jsonl", codex_fixture())
            proc = subprocess.run([sys.executable, str(SCRIPT), "--json", "--since", "3650d", "--no-brokan"],
                                  capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": temp})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(sorted(s["source"] for s in json.loads(proc.stdout)["sessions"]),
                             ["claude", "claude", "codex"])


if __name__ == "__main__":
    unittest.main()
