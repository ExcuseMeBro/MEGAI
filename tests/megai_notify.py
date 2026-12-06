#!/usr/bin/env python3
"""Offline checks for megai-notify: a temp HOME, no real notification or network call."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/megai_notify.py"
spec = importlib.util.spec_from_file_location("megai_notify", SCRIPT)
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="megai-notify-test-")
        self.home = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        for key in notify.KEYS:
            os.environ.pop(key, None)
        self.sent = []

    def send(self, *args):
        self.sent.append(args)

    def hook(self, agent, event, payload, now, cfg=None):
        return notify.hook(agent, event, payload, cfg or {}, now=now, send=self.send)

    def test_long_turn_notifies_once_short_turn_never(self):
        payload = {"session_id": "s1", "cwd": "/work/shop"}
        self.assertEqual(self.hook("claude", "start", payload, 1000), "started")
        self.assertEqual(self.hook("claude", "stop", payload, 1000 + 179), "short")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.hook("claude", "stop", payload, 1000 + 600), "sent")
        self.assertEqual(self.sent, [("claude", "done", "/work/shop", 600)])
        # A second stop of the same turn (a Stop hook made the agent continue) stays quiet.
        self.assertEqual(self.hook("claude", "stop", payload, 1000 + 900), "already-sent")
        self.assertEqual(len(self.sent), 1)
        # The next prompt starts a new turn.
        self.hook("claude", "start", payload, 5000)
        self.assertEqual(self.hook("claude", "stop", payload, 5000 + 200), "sent")
        self.assertEqual(len(self.sent), 2)

    def test_threshold_and_off_switch_come_from_settings(self):
        payload = {"session_id": "s1"}
        self.hook("codex", "start", payload, 0)
        self.assertEqual(self.hook("codex", "stop", payload, 30, {"MEGAI_NOTIFY_MIN_SECONDS": "20"}), "sent")
        self.assertEqual(self.hook("codex", "stop", payload, 30, {"MEGAI_NOTIFY": "0"}), "off")
        self.assertEqual(self.hook("codex", "start", payload, 0, {"MEGAI_NOTIFY": "off"}), "off")
        self.assertEqual(notify.min_seconds({"MEGAI_NOTIFY_MIN_SECONDS": "soon"}), notify.DEFAULT_MIN_SECONDS)

    def test_stop_without_start_or_session_is_silent(self):
        self.assertEqual(self.hook("claude", "stop", {"session_id": "never-started"}, 10_000), "no-start")
        self.assertEqual(self.hook("claude", "stop", {}, 10_000), "no-session")
        self.assertEqual(self.sent, [])

    def test_codex_notify_payload_uses_the_thread_id(self):
        self.hook("codex", "start", {"session_id": "t-9", "cwd": "/work/api"}, 0)
        payload = {"type": "agent-turn-complete", "thread-id": "t-9", "cwd": "/work/api"}
        self.assertEqual(self.hook("codex", "stop", payload, 400), "sent")
        self.assertEqual(self.sent, [("codex", "done", "/work/api", 400)])

    def test_ask_is_immediate_and_rate_limited(self):
        payload = {"session_id": "s1", "cwd": "/work/shop"}
        self.assertEqual(self.hook("claude", "ask", payload, 100), "sent")
        self.assertEqual(self.hook("claude", "ask", payload, 130), "rate-limited")
        self.assertEqual(self.hook("claude", "ask", payload, 100 + notify.ASK_EVERY_SECONDS), "sent")
        self.assertEqual(self.sent, [("claude", "ask", "/work/shop", None)] * 2)

    def test_codex_turn_ending_with_a_question_is_an_ask_at_any_length(self):
        self.hook("codex", "start", {"session_id": "t-7", "cwd": "/work/api"}, 0)
        payload = {"type": "agent-turn-complete", "thread-id": "t-7", "cwd": "/work/api",
                   "last-assistant-message": "Done with the API.\n\nWhich database should I use?  "}
        self.assertEqual(self.hook("codex", "stop", payload, 5), "sent")
        self.assertEqual(self.sent, [("codex", "ask", "/work/api", None)])
        payload["last-assistant-message"] = "Ready. Run `curl x?y=1` to check."
        self.assertEqual(self.hook("codex", "stop", payload, 6), "short")

    def test_question_detection(self):
        for text in ("Qaysi birini tanlaymiz?", "**Which one?**", "ok\n- A or B?\n", "Bu to\u2018g\u2018rimi\uff1f"):
            self.assertTrue(notify.asks(text), text)
        for text in ("", None, "Done.", "See https://x.test/?a=1", "Is it? Yes, it is."):
            self.assertFalse(notify.asks(text), text)

    def test_session_id_cannot_leave_the_state_dir(self):
        self.hook("claude", "start", {"session_id": "../../../etc/passwd"}, 1)
        files = [p for p in self.home.rglob("*") if p.is_file()]
        self.assertEqual([p.parent for p in files], [self.home / ".cache/megai-notify"])
        self.assertEqual(stat.S_IMODE((self.home / ".cache/megai-notify").stat().st_mode), 0o700)

    def test_stale_markers_are_swept(self):
        old = notify.marker("claude", "old")
        old.write_text("1")
        os.utime(old, (1, 1))
        self.hook("claude", "start", {"session_id": "new"}, notify.STALE_SECONDS + 100)
        self.assertFalse(old.exists())
        self.assertTrue(notify.marker("claude", "new").exists())

    def test_message_has_agent_project_duration_and_no_path(self):
        with mock.patch.object(notify.platform, "node", return_value="192.168.1.7"), \
                mock.patch.object(notify.sys, "platform", "linux"):
            self.assertEqual(notify.host_name(), "")  # a DHCP address is not a machine name
        with mock.patch.object(notify, "host_name", return_value="mac"):
            self.assertEqual(notify.message("claude", "done", "/Users/x/secret-dir/shop", 754),
                             ("Claude finished", "shop · 13 min · mac"))
            self.assertEqual(notify.message("pi", "ask", "/work/api", None), ("Pi needs you", "api · mac"))
        self.assertEqual([notify.duration_text(s) for s in (20, 59 * 60, 3 * 3600 + 5 * 60)],
                         ["20 s", "59 min", "3 h 05 min"])

    def test_telegram_falls_back_to_curl_when_python_has_no_ca_store(self):
        import ssl, urllib.error
        cfg = {"TELEGRAM_BOT_TOKEN": "123456:" + "a" * 35, "TELEGRAM_CHAT_ID": "42"}
        bad = urllib.error.URLError(ssl.SSLCertVerificationError("self-signed certificate in certificate chain"))
        runs = []
        def fake_run(argv, **kw):
            runs.append((argv, kw.get("input", "")))
            return mock.Mock(returncode=0, stdout="200", stderr="")
        with mock.patch.object(notify.urllib.request, "urlopen", side_effect=bad), \
             mock.patch.object(notify.shutil, "which", return_value="/usr/bin/curl"), \
             mock.patch.object(notify.subprocess, "run", side_effect=fake_run):
            self.assertEqual(notify.telegram(cfg, "Pi needs you", "api"), "sent")
        argv, stdin = runs[0]
        self.assertNotIn(cfg["TELEGRAM_BOT_TOKEN"], " ".join(argv), "the token never goes on the command line")
        self.assertIn(cfg["TELEGRAM_BOT_TOKEN"], stdin)
        with mock.patch.object(notify.urllib.request, "urlopen", side_effect=bad), \
             mock.patch.object(notify.shutil, "which", return_value=None):
            self.assertEqual(notify.telegram(cfg, "t", "b"), "failed: URLError")

    def test_settings_file_then_environment(self):
        cfg = self.home / ".config/megai/notify.env"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("# comment\nTELEGRAM_BOT_TOKEN='123:abc'\nTELEGRAM_CHAT_ID=42\nMEGAI_NOTIFY_MIN_SECONDS=600\nPATH=/evil\n")
        self.assertEqual(notify.settings({}), {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "42",
                                              "MEGAI_NOTIFY_MIN_SECONDS": "600"})
        self.assertEqual(notify.settings({"MEGAI_NOTIFY_MIN_SECONDS": "5"})["MEGAI_NOTIFY_MIN_SECONDS"], "5")

    def test_telegram_needs_both_values_and_never_reports_the_token(self):
        self.assertEqual(notify.telegram({}, "t", "b"), "unconfigured")
        self.assertEqual(notify.telegram({"TELEGRAM_BOT_TOKEN": "123:abc"}, "t", "b"), "unconfigured")
        bad = notify.telegram({"TELEGRAM_BOT_TOKEN": "123:abc/../x", "TELEGRAM_CHAT_ID": "1"}, "t", "b")
        self.assertTrue(bad.startswith("failed"))
        seen = {}

        def refuse(request, timeout):
            seen["url"], seen["data"] = request.full_url, request.data
            raise OSError("connect to https://api.telegram.org/bot123:SECRET/sendMessage failed")

        with mock.patch.object(notify.urllib.request, "urlopen", refuse):
            out = notify.telegram({"TELEGRAM_BOT_TOKEN": "123:SECRET", "TELEGRAM_CHAT_ID": "42"}, "Pi finished", "shop")
        self.assertEqual(out, "failed: OSError")
        self.assertEqual(seen["url"], "https://api.telegram.org/bot123:SECRET/sendMessage")
        self.assertIn(b"chat_id=42", seen["data"])

    def test_hook_cli_is_silent_and_exits_zero_on_any_input(self):
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "MEGAI_NOTIFY_MIN_SECONDS": "100000"}
        for stdin in ("not json", "[1]", json.dumps({"session_id": "s", "cwd": "/x"}), ""):
            for event in ("start", "stop", "ask"):
                if event == "ask" and "session_id" in stdin:
                    continue  # would really notify
                done = subprocess.run([sys.executable, "-B", str(SCRIPT), "hook", "--agent", "claude", "--event", event],
                                      input=stdin, env=env, capture_output=True, text=True, timeout=20, check=False)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), (stdin, event))
        self.assertTrue((self.home / ".cache/megai-notify/claude-s.start").is_file())

    def test_hook_cli_stays_silent_with_an_unreadable_settings_file(self):
        """Review megai#1796: settings were loaded outside the hook's failure boundary."""
        config = self.home / ".config/megai/notify.env"
        config.parent.mkdir(parents=True)
        config.write_bytes(b"MEGAI_NOTIFY_MIN_SECONDS=\xff\xfe\n")
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), "hook", "--agent", "claude", "--event", "start"],
                              input=json.dumps({"session_id": "s"}), env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
                              capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        self.assertEqual(notify.settings({}), {})

    def test_delivery_is_recorded_without_secrets(self):
        cfg = {"TELEGRAM_BOT_TOKEN": "123:SECRET", "TELEGRAM_CHAT_ID": "42"}
        with mock.patch.object(notify, "desktop", return_value="sent"), \
                mock.patch.object(notify, "telegram", return_value="sent"):
            notify.deliver("codex", "done", "/work/api", 300, cfg)
        last = (self.home / ".cache/megai-notify/last.json").read_text()
        self.assertNotIn("SECRET", last)
        data = json.loads(last)
        self.assertEqual((data["title"], data["desktop"], data["telegram"]), ("Codex finished", "sent", "sent"))
        self.assertTrue(data["body"].startswith("api · 5 min"))
        self.assertIn("·", last)  # readable, not \\u escapes

    def test_send_below_threshold_delivers_nothing(self):
        with mock.patch.object(notify, "deliver") as deliver:
            self.assertEqual(notify.main(["send", "--agent", "pi", "--seconds", "20", "--cwd", "/x"]), 0)
            deliver.assert_not_called()
            self.assertEqual(notify.main(["send", "--agent", "pi", "--seconds", "900", "--cwd", "/x"]), 0)
            deliver.assert_called_once()
            os.environ["MEGAI_NOTIFY"] = "0"
            self.assertEqual(notify.main(["send", "--agent", "pi", "--seconds", "900", "--force"]), 0)
            deliver.assert_called_once()


if __name__ == "__main__":
    unittest.main()
