"""Offline tests for benchmark/skill-routing (no agent or network calls)."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1] / "benchmark/skill-routing"
# The Pi config snapshot (pi branch, merged as pi-config/) lists the skills Pi enables.
PI_SETTINGS = Path(__file__).resolve().parents[1] / "pi-config/agent/settings.json"
spec = importlib.util.spec_from_file_location("skill_routing", ROOT / "run.py")
routing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routing)


def claude(*blocks):
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}})


def pi(*blocks):
    return json.dumps({"type": "message_end", "message": {"role": "assistant", "content": list(blocks)}})


class Parsing(unittest.TestCase):
    def test_counts_only_real_loads(self):
        lines = [
            "not json", "[]",
            claude({"type": "text", "text": "I will read skills/hallmark/SKILL.md"}),
            claude({"type": "tool_use", "name": "Skill", "input": {"skill": "diff-security"}}),
            claude({"type": "tool_use", "name": "Read", "input": {"file_path": "/u/.claude/skills/animate/SKILL.md"}}),
            claude({"type": "tool_use", "name": "Skill", "input": {"skill": "diff-security"}}),
            json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "see skills/security-audit/SKILL.md"}]}}),
        ]
        self.assertEqual(routing.loaded_skills(lines), ["diff-security", "animate"])

    def test_pi_events(self):
        lines = [
            pi({"type": "toolCall", "name": "read", "arguments": {"path": "~/.pi/agent/skills/anti-ui-slop/SKILL.md"}}),
            json.dumps({"type": "message_end", "message": {"role": "toolResult", "content": [{"type": "text", "text": "skills/unslop/SKILL.md"}]}}),
            json.dumps({"type": "message_update", "message": {"role": "assistant", "content": [{"type": "toolCall", "name": "read", "arguments": {"path": "skills/hallmark/SKILL.md"}}]}}),
        ]
        self.assertEqual(routing.loaded_skills(lines), ["anti-ui-slop"])

    def test_finished(self):
        self.assertTrue(routing.finished([json.dumps({"type": "result", "subtype": "success", "is_error": False})]))
        self.assertFalse(routing.finished([json.dumps({"type": "result", "subtype": "error_max_turns"})]))
        self.assertFalse(routing.finished([json.dumps({"type": "result", "subtype": "success", "is_error": True})]))
        end = {"type": "agent_end", "messages": [{"role": "assistant", "stopReason": "stop"}]}
        self.assertTrue(routing.finished([json.dumps(end)]))
        end["messages"][0]["stopReason"] = "error"
        self.assertFalse(routing.finished([json.dumps(end)]))
        self.assertFalse(routing.finished([]))


class Scoring(unittest.TestCase):
    case = {"all": [["a", "b"], ["c"]], "never": ["x-*", "y"]}

    def test_pass_miss_forbidden(self):
        self.assertTrue(routing.score(self.case, ["b", "c", "other"])["pass"])
        self.assertEqual(routing.score(self.case, ["a"])["missed"], [["c"]])
        result = routing.score(self.case, ["a", "c", "x-1", "y"])
        self.assertEqual((result["pass"], result["forbidden"]), (False, ["x-1", "y"]))
        self.assertTrue(routing.score({"all": [], "never": ["*"]}, [])["pass"])
        self.assertFalse(routing.score({"all": [], "never": ["*"]}, ["a"])["pass"])

    def test_failed_agent_runs_are_errors_not_results(self):
        case = {"id": "q", "prompt": "p", "all": [], "never": ["*"]}
        with mock.patch.object(routing.subprocess, "run") as call:
            call.return_value = mock.Mock(returncode=1, stdout="", stderr="429 quota")
            row = routing.run_one("pi", "m", case, 5)
        self.assertEqual(call.call_count, 2)
        self.assertIn("429", row["error"])
        self.assertEqual(routing.summary([row]), {"core": {"runs": 0, "passed": 0, "missed": 0, "forbidden": 0, "errors": 1}})
        self.assertEqual(routing.per_case([row]), {})

    def test_an_answer_without_a_final_event_is_an_error(self):
        case = {"id": "q", "prompt": "p", "all": [], "never": ["*"]}
        with mock.patch.object(routing.subprocess, "run") as call:
            call.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            self.assertIn("no complete answer", routing.run_one("claude", "m", case, 5)["error"])


class Cases(unittest.TestCase):
    def test_shipped_cases_are_valid_and_balanced(self):
        cases = routing.load_cases(ROOT / "cases.json")
        self.assertGreaterEqual(len(cases), 15)
        self.assertGreaterEqual(sum(not c["all"] for c in cases), 3, "requests that need no skill")
        self.assertGreaterEqual(sum("security-audit" in c["never"] for c in cases), 3)
        self.assertGreaterEqual(sum(["security-audit"] in c["all"] for c in cases), 3)

    def test_ui_cases_require_designer_me_and_others_forbid_it(self):
        cases = {c["id"]: c for c in routing.load_cases(ROOT / "cases.json")}
        self.assertNotIn("anti-ui-slop", (ROOT / "cases.json").read_text())
        for ui in ("admin-table", "flutter-screen", "landing", "unslop"):
            self.assertIn(["designer-me"], cases[ui]["all"], ui)
        for other in ("low-risk-rename", "full-audit", "sql-slow", "deliver"):
            self.assertIn("designer-me", cases[other]["never"], other)

    def test_bug_and_tdd_cases_require_their_skills(self):
        cases = {c["id"]: c for c in routing.load_cases(ROOT / "cases.json")}
        for bug in ("bug-export", "flaky-test"):
            self.assertIn(["diagnosing-bugs"], cases[bug]["all"], bug)
        for tdd in ("tdd-feature", "tautology-review"):
            self.assertIn(["tdd"], cases[tdd]["all"], tdd)

    def test_vendor_pack_cases_require_their_skills(self):
        cases = {c["id"]: c for c in routing.load_cases(ROOT / "cases.json")}
        expected = {
            "agp-upgrade": "agp-9-upgrade", "play-policy": "play-policy-insights",
            "android-exported": "android-intent-security", "android-perms": "android-permissions-security",
            "r8-keep": "r8-analyzer", "csharp-specialist": "csharp-expert", "dotnet-test": "dotnet-run-tests",
            "fp-verify": "fp-check", "variant-hunt": "variant-analysis",
            "supply-chain": "supply-chain-risk-auditor", "property-test": "property-based-testing",
            "rust-unsafe": "rust-review", "footguns": "sharp-edges", "tutor": "socratic-tutor",
        }
        # Every vendored pack skill (megai#1607) has its own case that requires it alone.
        self.assertEqual(len(set(expected.values())), 14)
        vendor = set(expected.values())
        for case, skill in expected.items():
            self.assertEqual(cases[case]["all"], [[skill]], case)
            for glob in ("designer-me", "expo-*", "eas-*", "hallmark"):
                self.assertIn(glob, cases[case]["never"], case)
            # A near-miss sibling is forbidden, so an agent that loads every skill fails.
            self.assertTrue(vendor & set(cases[case]["never"]), case)
        # Skills from the same pack must not stand in for each other.
        for case, sibling in (("csharp-specialist", "dotnet-run-tests"),
                              ("agp-upgrade", "android-permissions-security"),
                              ("android-exported", "r8-analyzer"), ("fp-verify", "variant-analysis"),
                              ("variant-hunt", "fp-check")):
            self.assertIn(sibling, cases[case]["never"], case)
        # Explanation requests must not turn into a tutoring session.
        for case in ("sql-slow", "security-question"):
            self.assertIn("socratic-tutor", cases[case]["never"], case)
        # The Pi snapshot ships with the repository; every vendor skill must be enabled and present.
        self.assertTrue(PI_SETTINGS.is_file(), PI_SETTINGS)
        enabled = {e.split("/")[1] for e in json.loads(PI_SETTINGS.read_text())["skills"]
                   if e.startswith("+skills/")}
        self.assertLessEqual(vendor, enabled, sorted(vendor - enabled))
        for skill in vendor:
            self.assertTrue((PI_SETTINGS.parent / "skills" / skill / "SKILL.md").is_file(), skill)
        # Plain questions must stay skill-free, so the tutor cannot take over "what is X".
        self.assertEqual(cases["plain-question"]["never"], ["*"])

    def test_invalid_cases_are_rejected(self):
        ok = {"id": "a", "prompt": "p", "all": [["x"]], "never": []}
        for bad in ([ok, ok], [{**ok, "prompt": " "}], [{**ok, "all": [[]]}], [{**ok, "all": []}]):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "c.json"
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    routing.load_cases(path)

    def test_agents_get_no_write_tools(self):
        for agent in ("claude", "pi"):
            argv = routing.command(agent, "m", "p")
            self.assertIn("p", argv)
            allowed = argv[argv.index("--allowedTools" if agent == "claude" else "--tools") + 1]
            self.assertEqual(allowed, "Skill,Read" if agent == "claude" else "read")


if __name__ == "__main__":
    unittest.main()
