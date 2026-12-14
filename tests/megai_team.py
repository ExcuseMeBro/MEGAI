import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import os
from threading import Barrier, BrokenBarrierError, Event
from datetime import datetime, timedelta, timezone
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import megai_team as team


NOW = datetime(2026, 12, 10, 9, tzinfo=timezone.utc)


def card(number, *events, project="app", status="doing", age=0, human=False):
    return dict(key=f"{project}#{number}", title="private\nboard\x1b title", priority="medium",
                status=status, updated_at=(NOW - timedelta(hours=age)).isoformat(), human=human,
                comments=[dict(id=i, body=line) for i, line in events])


def board(*cards, slug="app", archived=False):
    return dict(slug=slug, tasks=list(cards), archived=archived)


class TeamTest(unittest.TestCase):
    def test_empty_and_missing(self):
        self.assertIn("Jarayonda: 0", team.summarize([], NOW))
        with self.assertRaises(ValueError):
            team.summarize([board(archived=True)], NOW, project="app")

    def test_filters_and_clear(self):
        tasks = board(card(1, (3, "TEAM:clear"), (1, "TEAM:need scope")),
                      card(2, (4, "why\nTEAM:need access"), human=True),
                      card(3, (5, "TEAM:need decision"), status="done"),
                      card(4, status="review", age=25, human=True),
                      card(5, status="review", age=2),
                      card(6, human=True, status="todo"))
        result = team.summarize([tasks, board(card(7, human=True), archived=True)], NOW)
        self.assertIn("Jarayonda: 2 · 24 soatda yangilangan review: 1", result)
        self.assertIn("Sizdan qaror/ish: 2", result)
        self.assertIn("Review: app#5", result)
        self.assertIn("app#2 · access", result)
        self.assertIn("app#6 · human", result)
        self.assertNotIn("private", result)
        self.assertNotIn("app#1", result)
        self.assertNotIn("app#7", result)

    def test_bounded_and_expanded(self):
        tasks = board(*(card(i, human=True) for i in range(10)),
                      card(11, (1, "TEAM:need scope"), status="review"),
                      card(12, (2, "TEAM:lesson test-layout c1\nTEAM:lesson test-layout c2")))
        result = team.summarize([tasks], NOW)
        self.assertEqual(8, len(result.splitlines()))
        self.assertIn("app#11 · scope", result)
        self.assertIn("test-layout ×2", result)
        expanded = team.summarize([tasks, board(slug="else")], NOW, "app", True)
        self.assertEqual(11, expanded.count("private board title"))
        self.assertNotIn("\x1b", expanded)

    def test_lesson_replay_scoped_and_idempotent(self):
        first = "TEAM:lesson run-integration c1"
        a = card(1, (2, first), (1, first), status="done")
        b = card(2, (3, first))
        other = board(card(1, (1, first), project="web"), slug="web")
        self.assertNotIn("Taklif:", team.summarize([board(a), other], NOW))
        self.assertIn("run-integration ×2 (app#1, app#2)", team.summarize([board(b, a)], NOW))
        closed = card(3, (4, "TEAM:closed run-integration"))
        self.assertNotIn("Taklif:", team.summarize([board(closed, a, b)], NOW))

    def test_markers_are_not_commands(self):
        result = team.summarize([board(card(1, (1, "> TEAM:need access\nTEAM:lesson bad! a"),
                                              (2, "TEAM:need scope; shell")))], NOW)
        self.assertNotIn("app#1", result)
        with self.assertRaises(ValueError):
            team.summarize([board(card("1\nspoof"))], NOW)

    def test_private_refresh_and_one_notification(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(team.subprocess, "run") as run:
            path = Path(temp) / "team"
            report = team.summarize([board(card(1, human=True))], NOW)
            team.refresh(report, NOW - timedelta(minutes=1), path)
            run.assert_not_called()
            team.refresh(report, NOW, path)
            team.refresh(report + "update", NOW + timedelta(minutes=1), path)
            run.assert_called_once()
            self.assertNotIn("app#1", str(run.call_args))
            self.assertEqual(report, (path / "morning.txt").read_text())
            self.assertEqual(report + "update", (path / "latest.txt").read_text())
            self.assertEqual(0o600, (path / "latest.txt").stat().st_mode & 0o777)
            team.refresh(team.summarize([], NOW + timedelta(days=1)), NOW + timedelta(days=1), path)
            self.assertEqual(2, run.call_count)

    def test_export_error_preserves_previous(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(team, "STATE", Path(temp)), \
                patch("sys.argv", ["megai-team", "--refresh"]), redirect_stderr(io.StringIO()) as err:
            latest = Path(temp) / "latest.txt"
            latest.write_text("previous")
            with patch.object(team, "export_board", side_effect=subprocess.TimeoutExpired("secret", 30)):
                self.assertEqual(1, team.main())
            self.assertNotIn("secret", err.getvalue())
            self.assertEqual("previous", latest.read_text())

    def test_scope_and_snapshot_boundaries(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(team, "STATE", Path(temp)), \
                patch.object(team.subprocess, "run") as run, redirect_stderr(io.StringIO()):
            for broken in [{}, [dict(board(), tasks={})], [dict(board(), archived="false")],
                           [board(dict(card(1), comments={}))], [board(card(1, human="false"))]]:
                with self.subTest(invalid=broken):
                    for name in ("latest.txt", "morning.txt"):
                        (Path(temp) / name).write_text("previous")
                    with patch.object(team, "export_board", return_value=broken), \
                            patch("sys.argv", ["megai-team", "--refresh"]):
                        self.assertEqual(1, team.main())
                    for name in ("latest.txt", "morning.txt"):
                        self.assertEqual("previous", (Path(temp) / name).read_text())
            run.assert_not_called()
            boards = [board(card(1, human=True)), board(slug="web")]
            with patch("sys.argv", ["megai-team", "--project", "", "--details"]), \
                    patch.object(team, "export_board", return_value=boards), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(SystemExit) as caught:
                    team.main()
                self.assertEqual(2, caught.exception.code)
                self.assertEqual("", out.getvalue())

    def test_concurrent_mornings(self):
        sync = Barrier(2)
        replace = os.replace

        def publish(src, dst):
            if dst.name == "morning.txt":
                # Force the overlap at the filesystem boundary when writers are not serialized.
                try:
                    sync.wait(timeout=0.5)
                except BrokenBarrierError:
                    pass
            replace(src, dst)

        with tempfile.TemporaryDirectory() as temp, patch.object(team.subprocess, "run") as run, \
                patch("os.replace", side_effect=publish), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(team.refresh, team.summarize([], NOW), NOW, Path(temp)) for _ in range(2)]
            for job in jobs:
                job.result(timeout=3)
            run.assert_called_once()

    @patch.object(team, "HOME", Path("/Users/fixture"))
    def test_schedule(self):
        config = team.launch_agent()
        self.assertEqual("/Users/fixture/.local/bin/megai-team", config["ProgramArguments"][0])
        with patch.object(team.subprocess, "run") as run:
            run.return_value.stdout = b'{"projects":[]}'
            self.assertEqual([], team.export_board())
            command = [str(arg) for arg in run.call_args.args[0]]
            self.assertEqual("/Users/fixture/brokan", command[command.index("--home") + 1])
        self.assertEqual({"Hour": 9, "Minute": 0}, config["StartCalendarInterval"])
        self.assertEqual(["/Users/fixture/brokan/brokan.db"], config["WatchPaths"])
        self.assertEqual("--refresh", config["ProgramArguments"][-1])
        self.assertNotIn("KeepAlive", config)


class FlowTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(team, "HOME", self.root))
        stack.enter_context(patch.object(team, "STATE", self.root / "state"))
        self.export = stack.enter_context(patch.object(team, "export_board"))
        self.run = stack.enter_context(patch.object(team.subprocess, "run"))
        clock = stack.enter_context(patch.object(team, "datetime", wraps=datetime))
        clock.now.return_value = Mock()
        clock.now.return_value.astimezone.return_value = NOW
        self.path = team.STATE / team.FLOW_FILE

    def query(self, *args, code=0):
        with patch("sys.argv", ["megai-team", *args]), redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            self.assertEqual(code, team.main(), err.getvalue())
        if code:
            self.assertEqual("", out.getvalue())
            self.assertNotIn("private", err.getvalue())
            return
        return json.loads(out.getvalue())

    def test_handoff_clear_replay_and_privacy(self):
        self.export.return_value = [
            board(card(1, (1, "private\nTEAM:need access")), card(2, status="review", age=25)),
            board(card(1, project="app2", human=True), slug="app2"),
        ]
        team.refresh_board()
        self.assertEqual([{"task": "app#1", "action": "access"}],
                         self.query("--inbox", "--project", "app")["inbox"])
        self.assertEqual(2, len(self.query("--inbox")["inbox"]))
        self.export.return_value = [board(card(1, (1, "TEAM:need access"), (2, "TEAM:clear"), status="review"))]
        team.refresh_board()
        team.refresh_board()
        self.assertEqual([{"task": "app#1", "action": "review"}], self.query("--inbox")["inbox"])
        trace = self.query("--trace", "app#1")
        self.assertEqual([("doing", "access"), ("review", None)],
                         [(e["status"], e["need"]) for e in trace["events"]])
        self.assertNotIn("private", self.path.read_text())
        self.assertNotIn("TEAM:", self.path.read_text())
        self.assertEqual(0o600, self.path.stat().st_mode & 0o777)
        self.query("--trace", "app2#1", code=1)
        self.query("--inbox", "--project", "app2", code=1)
        self.export.assert_called_with()
        self.assertEqual(3, self.export.call_count)
        self.run.assert_called_once()  # only the existing morning notification
        self.export.return_value = [board(card(1, status="done"))]
        team.refresh_board()
        self.assertFalse(self.query("--inbox")["inbox"])

    def test_delayed_request_cannot_overwrite_clear(self):
        first, release, competing, entered = Event(), Event(), Event(), Event()

        def export():
            if not first.is_set():
                first.set()
                self.assertTrue(release.wait(3))
                return [board(card(1, (1, "TEAM:need access")))]
            entered.set()
            return [board(card(1, (1, "TEAM:need access"), (2, "TEAM:clear")))]

        def clear():
            competing.set()
            team.refresh_board()

        self.export.side_effect = export
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(team.refresh_board)
            self.assertTrue(first.wait(3))
            later = pool.submit(clear)
            try:
                self.assertTrue(competing.wait(3))
                self.assertFalse(entered.wait(0.2))
            finally:
                release.set()
            slow.result(timeout=3)
            later.result(timeout=3)
        self.assertEqual([], self.query("--inbox")["inbox"])
        events = self.query("--trace", "app#1")["events"]
        self.assertEqual(["access", None], [event["need"] for event in events])

    def test_concurrent_refresh_and_bounded_history(self):
        self.export.return_value = [board(card(1))]
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: team.refresh_board(), range(6)))
        self.assertEqual(1, len(self.query("--trace", "app#1")["events"]))
        for n in range(team.HISTORY + 2):
            self.export.return_value = [board(card(1, human=n % 2 == 0))]
            team.refresh_board()
        events = self.query("--trace", "app#1")["events"]
        self.assertEqual(team.HISTORY, len(events))
        self.assertEqual(["human", None], [e["need"] for e in events[-2:]])

    def test_bad_input_and_interrupted_publication_preserve_snapshot(self):
        self.query("--inbox", code=1)
        self.export.return_value = [board(card(1))]
        team.refresh_board()
        before = self.path.read_bytes()
        self.export.return_value = [board(card(1), card(1))]
        self.query("--refresh", code=1)
        self.export.return_value = [board(card(1, status="review"))]
        with patch("os.replace", side_effect=OSError("private")):
            self.query("--refresh", code=1)
        self.assertEqual(before, self.path.read_bytes())
        leaked = json.loads(before)
        leaked["cards"]["app#1"]["events"][0]["body"] = "private"
        self.path.write_text(json.dumps(leaked))
        self.query("--trace", "app#1", code=1)
        self.path.write_text('{"private":')
        self.query("--refresh", code=1)
        self.query("--trace", "app#1", code=1)
        self.assertEqual('{"private":', self.path.read_text())

    def test_dynamic_discovery_never_runs_candidates(self):
        cli = self.root / ".local/bin/megai-task-metrics"
        skill = self.root / ".pi/agent/skills/local-test/SKILL.md"
        for file in (cli, skill):
            file.parent.mkdir(parents=True)
            file.write_text("private")
        self.assertFalse(self.query("--discover")["commands"])
        cli.chmod(0o700)
        self.export.return_value = []
        team.refresh_board()
        result = self.query("--discover")
        self.assertTrue(result["operations"]["trace.sessions"]["available"])
        self.assertEqual(["megai-task-metrics"], result["commands"])
        self.assertEqual(["local-test"], result["pi_skills"])
        cli.unlink()
        self.assertFalse(self.query("--discover")["operations"]["trace.sessions"]["available"])
        self.run.assert_called_once()

    def test_optional_session_join_is_scoped_and_allowlisted(self):
        self.export.return_value = [board(card(1))]
        team.refresh_board()
        sample = dict(task="app#1", source="pi", kind="main", title="private",
                      start="2026-12-10T08:00:00Z", end="2026-12-10T08:01:01Z",
                      wall_s=61, tool_calls=2, failed_tool_calls=1, retries=1)
        self.run.return_value.stdout = json.dumps({"sessions": [dict(sample, task="app#2"), sample]})
        trace = self.query("--trace", "app#1", "--sessions")
        self.assertEqual(1, len(trace["sessions_1d"]))
        self.assertEqual(61, trace["sessions_1d"][0]["wall_s"])
        self.assertNotIn("private", str(trace))
        self.assertNotIn("sessions", self.path.read_text())
        self.assertIn("--no-brokan", self.run.call_args.args[0])
        self.run.return_value.stdout = json.dumps({"sessions": [dict(sample, retries="private")]})
        self.query("--trace", "app#1", "--sessions", code=1)
        self.run.return_value.stdout = json.dumps({"sessions": [dict(sample, wall_s=86400)]})
        self.query("--trace", "app#1", "--sessions", code=1)
        self.run.side_effect = subprocess.TimeoutExpired("private", 60)
        self.query("--trace", "app#1", "--sessions", code=1)
        self.assertNotIn("sessions_1d", self.query("--trace", "app#1"))

    def test_bad_flow_still_publishes_morning_brief(self):
        team.STATE.mkdir()
        self.path.write_text("{")
        self.export.return_value = [board(card(1, human=True))]
        self.query("--refresh", code=1)
        self.assertEqual("{", self.path.read_text())
        for name in ("latest.txt", "morning.txt"):
            self.assertIn("app#1 · human", (team.STATE / name).read_text())
        self.run.assert_called_once()

    def test_session_join_rejects_unsupported_keys_and_invalid_collections(self):
        self.export.return_value = [board(card(1), card(1000000)), board(card(1, project="x"), slug="x")]
        team.refresh_board()
        self.run.return_value.stdout = '{"sessions":[]}'
        self.assertEqual([], self.query("--trace", "app#1", "--sessions")["sessions_1d"])
        for key in ("x#1", "app#1000000"):
            with self.subTest(key=key):
                self.assertEqual(key, self.query("--trace", key)["task"])
                self.query("--trace", key, "--sessions", code=1)
        for rows in ({}, "", [None], [{"task": ""}], [{"task": "bad"}], [{"task": "app#2"}],
                     [dict(task="app#1", source="pi", kind="main", start="2026-12-10T08:00:01Z",
                           end="2026-12-10T08:00:00Z", wall_s=1, tool_calls=0, failed_tool_calls=0, retries=0)]):
            with self.subTest(rows=rows):
                self.run.return_value.stdout = json.dumps({"sessions": rows})
                self.query("--trace", "app#1", "--sessions", code=1)

    def test_cached_actions_must_match_current_state(self):
        self.export.return_value = [board(card(1, (1, "TEAM:need access"), status="review"),
                                          card(2, status="done"))]
        team.refresh_board()
        data = json.loads(self.path.read_text())
        access, review = self.query("--inbox")["inbox"]
        for items in ([access, access, review], [dict(access, action="approval"), review],
                      [access, dict(review, task="app#2")], [review]):
            with self.subTest(items=items):
                self.path.write_text(json.dumps(dict(data, inbox=items)))
                self.query("--inbox", code=1)

    def test_worker_role_ignores_old_board_and_uses_local_metrics(self):
        cli = self.root / ".local/bin/megai-task-metrics"
        cli.parent.mkdir(parents=True)
        cli.touch(mode=0o700)
        def worker(*args):
            with patch("sys.argv", ["megai-team", *args]), redirect_stdout(io.StringIO()) as out, \
                    redirect_stderr(io.StringIO()):
                self.assertEqual(0, team.main(worker_host=True))
                return json.loads(out.getvalue())
        for flags in ([], ["--refresh"], ["--inbox"], ["--trace", "app#1"],
                      ["--trace", "app#1", "--sessions", "--worker"]):
            with self.assertRaises(SystemExit):
                worker(*flags)
        sentinel = cli.with_name("brokan")
        sentinel.write_text("#!/bin/sh\nexit 10\n")
        sentinel.chmod(0o700)
        team.STATE.mkdir()
        self.path.write_text('{"private":true}')
        ops = worker("--discover")["operations"]
        self.assertEqual(["trace.sessions"], [k for k, v in ops.items() if v["available"]])
        self.run.return_value.stdout = '{"sessions":[]}'
        self.assertEqual({"host": "worker", "task": "app#1", "sessions_1d": []},
                         worker("--trace", "app#1", "--sessions"))
        self.run.assert_called_once()
        self.assertIn("--no-brokan", self.run.call_args.args[0])
        self.assertIn("--strict-io", self.run.call_args.args[0])
        self.export.assert_not_called()
        self.assertEqual('{"private":true}', self.path.read_text())

    def test_worker_join_is_explicit_scoped_and_fails_closed(self):
        self.export.return_value = [board(card(1, (1, "private")))]
        team.refresh_board()
        self.run.reset_mock()
        flags = ["--trace", "app#1", "--sessions", "--worker"]
        span = dict(source="pi", kind="main", start="2026-12-10T08:00:00Z",
                    end="2026-12-10T08:01:01Z", wall_s=61, tool_calls=2,
                    failed_tool_calls=1, retries=1)
        reply = dict(task="app#1", host="worker", sessions_1d=[dict(span, title="private")])
        worker = self.root / ".local/bin/worker"
        worker.parent.mkdir(parents=True)
        worker.write_text("""#!/bin/sh
[ "$#" = 7 ] && [ "$1 $2 $3 $4 $5 $6 $7" = "exec -- .local/bin/megai-team --worker-v1 --trace app#1 --sessions" ] || exit 2
exec /bin/cat "$0.reply"
""")
        worker.chmod(0o700)
        output = worker.with_suffix(".reply")
        output.write_text(json.dumps(reply))
        self.run.return_value.stdout = '{"sessions":[]}'
        trace = self.query(*flags)
        self.assertEqual([], trace["sessions_1d"])
        self.assertEqual([span], trace["worker_sessions_1d"])
        self.assertNotIn("private", str(trace))
        self.assertNotIn("sessions", self.path.read_text())
        for bad in (dict(reply, task="app#2"), dict(reply, host="mac"),
                    dict(reply, sessions_1d={}), dict(reply, sessions_1d=[dict(span, wall_s=86400)]),
                    dict(reply, sessions_1d=[dict(span, retries=True)])):
            output.write_text(json.dumps(bad))
            self.query(*flags, code=1)
        output.write_text(json.dumps(reply) + " " * (1024 * 1024))
        self.query(*flags, code=1)
        output.unlink()
        self.query(*flags, code=1)
        worker.write_text("#!/bin/sh\nexit 0\n")
        with patch.object(team, "selectors") as selectors, patch.object(team.os, "killpg") as kill:
            selectors.DefaultSelector.return_value.__enter__.return_value.select.return_value = []
            self.query(*flags, code=1)
            kill.assert_called_once()
        with self.assertRaises(SystemExit):
            self.query("--worker", "--inbox")

    def test_native_projections_use_one_validated_snapshot(self):
        self.export.return_value = [board(card(2, status="review"),
                                          card(1, (1, "TEAM:need access"), status="review"),
                                          card(3, status="review", age=1), card(4, human=True)),
                                    board(card(1, project="app2", status="review"), slug="app2"),
                                    board(slug="empty")]
        team.refresh_board()
        self.run.reset_mock()
        self.export.reset_mock()
        raw = self.query("--inbox")
        both = self.query("--inbox", "--counts", "--ready")
        self.assertEqual({"observed_at": raw["observed_at"],
                          "counts": {"app": {"access": 1, "human": 1, "review": 3}, "app2": {"review": 1}},
                          "ready": ["app2#1", "app#2", "app#3"]}, both)
        self.assertEqual(["app#2", "app#3"], self.query("--inbox", "--ready", "--project", "app")["ready"])
        self.assertEqual({}, self.query("--inbox", "--counts", "--project", "empty")["counts"])
        self.query("--inbox", "--ready", "--project", "missing", code=1)
        self.path.write_text("{")
        self.query("--inbox", "--counts", code=1)
        for flag in ("--ready", "--counts"):
            with self.assertRaises(SystemExit):
                self.query(flag)
        self.run.assert_not_called()
        self.export.assert_not_called()

    def test_both_session_collectors_overlap_only_for_valid_explicit_requests(self):
        self.export.return_value = [board(card(1)), board(card(1, project="x"), slug="x")]
        team.refresh_board()
        barrier = Barrier(2, timeout=3)
        def join(key, *args):
            barrier.wait()
            return []
        with patch.object(team, "session_spans", side_effect=join) as local, \
                patch.object(team, "worker_spans", side_effect=join) as remote, \
                patch.object(team.subprocess, "Popen") as start:
            proc = start.return_value.__enter__.return_value
            proc.wait.return_value = 0
            for key in ("x#1", "app#2"):
                self.query("--trace", key, "--sessions", "--worker", code=1)
            local.assert_not_called()
            remote.assert_not_called()
            result = self.query("--trace", "app#1", "--sessions", "--worker")
            self.assertEqual([], result["worker_sessions_1d"])
            self.assertEqual([], result["sessions_1d"])
            remote.assert_called_once()
            self.assertEqual("app#1", remote.call_args.args[0])
            local.side_effect = ValueError("private")
            remote.side_effect = None
            proc.returncode = None
            with patch.object(team.os, "killpg") as kill:
                self.query("--trace", "app#1", "--sessions", "--worker", code=1)
                kill.assert_called_once_with(proc.pid, signal.SIGKILL)

    def test_interrupt_reaps_stalled_worker_before_join(self):
        self.export.return_value = [board(card(1))]
        team.refresh_board()
        home = self.root / "child"
        state = home / ".pi/agent/state/team"
        state.mkdir(parents=True)
        (state / team.FLOW_FILE).write_bytes(self.path.read_bytes())
        worker = home / ".local/bin/worker"
        worker.parent.mkdir(parents=True)
        worker.write_text(f"#!{sys.executable} -I\n"
                          "import os, signal\nsignal.alarm(5)\n"
                          "with open('pid','w') as f: f.write(str(os.getpid()))\n"
                          "os.kill(os.getppid(), signal.SIGINT)\nsignal.pause()\n")
        metrics = worker.with_name("megai-task-metrics")
        metrics.write_text("#!/bin/sh\nprintf '{\"sessions\":[]}'\n")
        for f in (metrics, worker):
            f.chmod(0o700)
        with subprocess.Popen([sys.executable, "-IB", Path(team.__file__).resolve(),
                               "--trace", "app#1", "--sessions", "--worker"],
                              env=dict(os.environ, HOME=str(home)), cwd=home,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as cli:
            try:
                out, err = cli.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                cli.kill()
                self.fail("interrupt blocked on worker")
        self.assertEqual(b"", out)
        self.assertIn(b"KeyboardInterrupt", err)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((home / "pid").read_text()), 0)

    def test_conflicting_scope_is_not_a_fallback(self):
        for flags in (["--trace", "app#1;id"], ["--sessions"], ["--trace", "app#1", "--project", "x"],
                      ["--refresh", "--inbox"], ["--discover", "--details"]):
            with patch("sys.argv", ["megai-team", *flags]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    team.main()
        self.run.assert_not_called()
        self.export.assert_not_called()
