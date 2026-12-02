"""Tests for megai-crit-findings (megai#1609). Run: python3 -m unittest test_megai_crit_findings.py"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "megai-crit-findings"
loader = importlib.machinery.SourceFileLoader("mcf", str(SCRIPT))
spec = importlib.util.spec_from_loader("mcf", loader)
mcf = importlib.util.module_from_spec(spec)
loader.exec_module(mcf)

REPORT = """Risk: Medium — x

## Checks
- PASS C1 — Where: not-a-finding.go:1

## Findings
### [high] Missing guard
- Where: `a.py:2-3`
- Scenario: nil → crash
- Tests: none
- Fix: guard
### [low] Past the end
- Where: a.py:99
- Scenario: s
- Tests: t
- Fix: f
### [medium] Outside
- Where: ../../etc/passwd:1
- Scenario: s
- Tests: t
- Fix: f

Verdict: fix first
"""


class Repo:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "a.py").write_text("one\ntwo\nthree\nfour\n")
        return self.root

    def __exit__(self, *exc):
        self.tmp.cleanup()


class ParseTests(unittest.TestCase):
    def test_only_findings_section_is_parsed(self):
        titles = [f["title"] for f in mcf.parse(REPORT)]
        self.assertEqual(titles, ["Missing guard", "Past the end", "Outside"])

    def test_none_report_has_no_findings(self):
        self.assertEqual(mcf.parse("## Findings\n### none\n\nVerdict: ship\n"), [])

    def test_heading_with_suffix_still_parses(self):
        text = REPORT.replace("## Findings", "## Findings (most severe first)")
        self.assertEqual(len(mcf.parse(text)), 3)

    def test_line_count_without_trailing_newline(self):
        with tempfile.NamedTemporaryFile("wb", delete=False) as fh:
            fh.write(b"a\nb")
        try:
            self.assertEqual(mcf.line_count(Path(fh.name), 10), 2)
        finally:
            os.unlink(fh.name)

    def test_anchors(self):
        with Repo() as root:
            got = [mcf.to_comment(f, root) for f in mcf.parse(REPORT)]
        self.assertEqual((got[0]["file"], got[0]["line"]), ("a.py", "2-3"))
        self.assertEqual(got[1]["scope"], "review")  # line 99 of a 4-line file
        self.assertIn("a.py:99", got[1]["body"])
        self.assertEqual(got[2]["scope"], "review")  # outside the repository
        self.assertNotIn("file", got[2])

    def test_range_is_clipped_to_file_length(self):
        with Repo() as root:
            f = mcf.parse("## Findings\n### [low] r\n- Where: a.py:3-50\n- Scenario: s\n- Tests: t\n- Fix: f\n")[0]
            self.assertEqual(mcf.to_comment(f, root)["line"], "3-4")

    def test_escapes_are_stripped(self):
        text = "## Findings\n### [high] a\x1b]52;c;QUFB\x07b \x1b[31mred\x1b[0m\n- Where: a.py:1\n- Scenario: s\n- Tests: t\n- Fix: f\n"
        self.assertEqual(mcf.parse(text)[0]["title"], "ab red")

    def test_unterminated_osc_does_not_eat_later_findings(self):
        text = ("## Findings\n### [high] a\n- Where: a.py:1\n- Scenario: \x1b]0;t\n- Tests: t\n- Fix: f\n"
                "### [high] b\n- Where: a.py:2\n- Scenario: s\n- Tests: t\n- Fix: f\n")
        self.assertEqual([f["title"] for f in mcf.parse(text)], ["a", "b"])


class CliTests(unittest.TestCase):
    def run_cli(self, root, *args, crit_script=None):
        env = dict(os.environ)
        if crit_script:
            stub = root / "stub"
            stub.mkdir()
            (stub / "crit").write_text(crit_script)
            (stub / "crit").chmod(0o755)
            env["PATH"] = f"{stub}:{env['PATH']}"
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, env=env, capture_output=True, text=True)

    def test_report_without_findings_section_fails(self):
        with Repo() as root:
            (root / "r.md").write_text("Risk: Low\n\nVerdict: ship\n")
            r = self.run_cli(root, "r.md", "--dry-run")
            self.assertEqual(r.returncode, 1)

    @unittest.skipUnless(shutil.which("crit"), "crit not installed")
    def test_real_crit_shows_comments_at_their_lines(self):
        with Repo() as root, tempfile.TemporaryDirectory() as home:
            # Isolated HOME: the review file lands there, never in the user's ~/.crit.
            (Path(home) / ".crit.config.json").write_text('{"share_targets": [], "no_update_check": true}')
            (root / "r.md").write_text(REPORT)
            env = dict(os.environ, HOME=home)
            r = subprocess.run([sys.executable, str(SCRIPT), "r.md"], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = subprocess.run(["crit", "comments", "--json"], cwd=root, env=env, capture_output=True, text=True, check=True)
            got = [(c.get("path"), c["start_line"], c["end_line"], c["author"]) for c in json.loads(out.stdout)]
            self.assertIn(("a.py", 2, 3, "megai-change-review"), got)
            self.assertEqual(sum(1 for g in got if g[0] is None), 2)  # two review-level comments

    def test_unknown_option_exits_2(self):
        with Repo() as root:
            (root / "r.md").write_text(REPORT)
            self.assertEqual(self.run_cli(root, "r.md", "--dryrun").returncode, 2)

    def test_posts_one_batch_with_author(self):
        with Repo() as root:
            (root / "r.md").write_text(REPORT)
            log = root / "calls.jsonl"
            stub = f"#!/bin/sh\necho \"$*\" >> {log}.args\ncat >> {log}\necho >> {log}\n"
            r = self.run_cli(root, "r.md", "--session=abc", crit_script=stub)
            self.assertEqual(r.returncode, 0, r.stderr)
            batches = [json.loads(l) for l in log.read_text().splitlines() if l.strip()]
            self.assertEqual(len(batches), 1)
            self.assertEqual(len(batches[0]), 3)
            self.assertIn("--author megai-change-review --session abc", (root / "calls.jsonl.args").read_text())

    def test_rejected_batch_falls_back_per_comment(self):
        with Repo() as root:
            (root / "r.md").write_text(REPORT)
            # Reject any batch with more than one entry and any line comment on a.py:2-3.
            stub = ("#!/bin/sh\nin=$(cat)\n"
                    "n=$(printf '%s' \"$in\" | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')\n"
                    "[ \"$n\" -gt 1 ] && exit 1\n"
                    "printf '%s' \"$in\" | grep -q '\"2-3\"' && exit 1\nexit 0\n")
            r = self.run_cli(root, "r.md", crit_script=stub)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("posted 3/3", r.stdout)


if __name__ == "__main__":
    unittest.main()
