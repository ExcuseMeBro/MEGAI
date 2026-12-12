import io
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import megai_team as team


NOW = datetime(2026, 12, 10, 9, tzinfo=timezone.utc)


def card(number, *events, project="app", status="doing", age=0, human=False):
    return dict(key=f"{project}#{number}", title="private\nboard\x1b title", priority="medium",
                status=status, updated_at=(NOW - timedelta(hours=age)).isoformat(), human=human,
                comments=[dict(id=i, body=line) for i, line in events])


def board(*cards, slug="app", archived=False):
    return dict(slug=slug, tasks=cards, archived=archived)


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

    def test_schedule(self):
        config = team.launch_agent()
        self.assertEqual({"Hour": 9, "Minute": 0}, config["StartCalendarInterval"])
        self.assertEqual([str(Path.home() / "brokan/brokan.db")], config["WatchPaths"])
        self.assertEqual("--refresh", config["ProgramArguments"][-1])
        self.assertNotIn("KeepAlive", config)
