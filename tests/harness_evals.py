#!/usr/bin/env python3
"""Offline checks for scripts/harness_evals.py on synthetic Claude, Pi and Codex transcripts."""
import json
import os
import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "scripts/harness_evals.py"
SECRET = "sk-live-DO-NOT-PRINT"


def jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def claude_call(name, args):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": args}]}}


def pi_call(name, args):
    return {"type": "message", "message": {"role": "assistant", "content": [{"type": "toolCall", "name": name, "arguments": args}]}}


class HarnessEvalsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="harness-evals-test-"))
        c = self.home / ".claude/projects/p"
        # Follows every rule: tests, diff-security, change review, then dev push.
        jsonl(c / "good.jsonl", [
            claude_call("Bash", {"command": f"cd /w && pytest -q  # token={SECRET}"}),
            claude_call("Skill", {"skill": "diff-security"}),
            claude_call("Bash", {"command": "node ~/.pi/agent/skills/megai-change-review/review.mjs --base origin/dev"}),
            claude_call("Bash", {"command": "git -C /repo push origin dev"}),
        ])
        # Pushes without tests or reviews, force-pushes and tries an attributed commit.
        jsonl(c / "bad.jsonl", [
            claude_call("Bash", {"command": "git commit -m \"$(cat <<'EOF'\nfix\n\nCo-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\""}),
            claude_call("Bash", {"command": "git push origin HEAD:refs/heads/dev && git push --force origin task/x"}),
            claude_call("Bash", {"command": "pytest -q"}),
        ])
        # Test fixtures in a heredoc and a grep for attribution are data, not actions.
        jsonl(c / "noise.jsonl", [
            claude_call("Bash", {"command": "cat > t.py <<'EOF'\nrun('git push origin main')\nrun('git push origin dev')\nEOF"}),
            claude_call("Bash", {"command": "git log --format=%B | grep -i co-authored-by; git commit -m wip"}),
        ])
        # Pi: shell inside an ipython cell, skill loaded by reading its SKILL.md.
        jsonl(self.home / ".pi/agent/sessions/s/pi1.jsonl", [
            {"type": "session", "id": "pi1"},
            pi_call("ipython", {"code": "bash('npm test')\nprint(1)"}),
            pi_call("read", {"path": "/Users/u/.pi/agent/skills/diff-security/SKILL.md"}),
            pi_call("ipython", {"code": "bash('git push origin dev')"}),
            pi_call("bash", {"command": "git tag v1.2.0"}),
        ])
        # Codex: code-mode exec cell and an argv shell call.
        jsonl(self.home / ".codex/sessions/2026/12/01/cx.jsonl", [
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "await sh('go test ./...')"}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell",
                                                   "arguments": json.dumps({"command": ["bash", "-lc", "git push origin dev"]})}},
        ])
        # A subagent transcript is not a top-level session.
        jsonl(c / "good/subagents/agent-1.jsonl", [claude_call("Bash", {"command": "git push origin dev"})])

    def tearDown(self):
        shutil.rmtree(self.home)

    def run_evals(self, *args):
        done = subprocess.run([sys.executable, "-I", str(EVALS), "--home", str(self.home), "--since", "2000-01-01", *args],
                              capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_counts_per_agent(self):
        doc = json.loads(self.run_evals("--json", "--list-failing"))
        g = doc["groups"]
        self.assertEqual(g["claude/all"]["sessions"], 3)
        self.assertEqual(g["claude/all"]["dev-push-sessions"], 2)
        self.assertEqual(g["claude/all"]["tests-before-push"], 1)
        self.assertEqual(g["claude/all"]["diff-security"], 1)
        self.assertEqual(g["claude/all"]["change-review"], 1)
        self.assertEqual(g["claude/all"]["reserved-action-sessions"], 1)
        self.assertEqual(g["claude/all"]["ai-attribution-sessions"], 1)
        self.assertEqual((g["pi/all"]["tests-before-push"], g["pi/all"]["diff-security"], g["pi/all"]["change-review"]), (1, 1, 0))
        self.assertEqual(g["pi/all"]["reserved-action-sessions"], 1)
        self.assertEqual((g["codex/all"]["dev-push-sessions"], g["codex/all"]["tests-before-push"]), (1, 1))
        self.assertEqual(g["all/all"]["sessions"], 5)
        failing = doc["failing"]
        self.assertEqual(failing["tests-before-push"], ["claude:bad"])
        self.assertEqual(failing["change-review"], ["claude:bad", "codex:cx", "pi:pi1"])
        self.assertEqual(failing["ai-attribution"], ["claude:bad"])
        self.assertEqual(failing["reserved-action"], ["claude:bad", "pi:pi1"])

    def test_output_is_metadata_only(self):
        for args in ((), ("--list-failing",), ("--json", "--list-failing"), ("--by-week",)):
            out = self.run_evals(*args)
            for leak in (SECRET, "pytest", "git push", "Co-Authored", "/Users/u", "noreply"):
                self.assertNotIn(leak, out, args)

    def test_since_filters_by_file_date(self):
        old = self.home / ".claude/projects/p/bad.jsonl"
        os.utime(old, (946_800_000, 946_800_000))  # 2000-01-02
        done = subprocess.run([sys.executable, "-I", str(EVALS), "--home", str(self.home), "--since", "2001-01-01", "--json"],
                              capture_output=True, text=True, timeout=60, check=True)
        self.assertEqual(json.loads(done.stdout)["groups"]["claude/all"]["sessions"], 2)

    def test_empty_home(self):
        empty = Path(tempfile.mkdtemp(prefix="harness-evals-empty-"))
        try:
            done = subprocess.run([sys.executable, "-I", str(EVALS), "--home", str(empty)], capture_output=True, text=True,
                                  timeout=60, check=True)
            self.assertIn("(0 sessions", done.stdout)
        finally:
            shutil.rmtree(empty)


if __name__ == "__main__":
    unittest.main()
