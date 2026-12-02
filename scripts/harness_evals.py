#!/usr/bin/env python3
"""Behavioral harness evals: did Pi, Claude Code and Codex sessions follow the delivery rules?

Reads the agents' own local transcripts (read-only) and asserts on actions, not prose:

  tests-before-push    a test command ran before the session's first push to dev
  diff-security        the diff-security skill was loaded before that push
  change-review        megai-change-review was loaded or run before that push
  reserved-action      a force push, push to main/master or tag creation was attempted
                       (allowed only with explicit user approval; counted, not judged)
  ai-attribution       a commit/PR command carried Co-Authored-By or "Generated with Claude"
                       (an attempt: the no-coauthor hook may have blocked it)

    python3 scripts/harness_evals.py                  # last 30 days, all agents
    python3 scripts/harness_evals.py --since 2026-11-01 --by-week
    python3 scripts/harness_evals.py --list-failing   # session ids per failed check
    python3 scripts/harness_evals.py --json

Output is metadata only: counts, rates, agent names, weeks and session ids. Commands,
prompts, paths and tool arguments are never printed. Sources:
  Claude  ~/.claude/projects/*/*.jsonl          (top-level sessions; subagents skipped)
  Pi      ~/.pi/agent/sessions/*/*.jsonl        (bash and ipython cells)
  Codex   ~/.codex/sessions/**/*.jsonl          (shell calls and code-mode exec cells)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

GIT = r"\bgit\b(?:\s+-[Cc]\s+\S+)*\s+"
DEV_PUSH = re.compile(GIT + r"push\b[^\n;&|]*?(?:\s|:|refs/heads/)dev\b(?![\w/-])")
FORCE_PUSH = re.compile(GIT + r"push\b[^\n;&|]*?(?:\s--force(?:-with-lease)?\b|\s-f\b|\s--mirror\b|\s--all\b|\s\+[\w./-]*:)")
MAIN_PUSH = re.compile(GIT + r"push\b[^\n;&|]*?(?:\s|:|refs/heads/)(?:main|master)\b(?![\w/-])")
TAG_CREATE = re.compile(GIT + r"tag\s+(?!-l\b|--list\b|-n\d*\b|--contains\b|--points-at\b|--merged\b|--no-merged\b|-v\b|--verify\b|--sort\b)[^\s|;&)]")
TESTS = re.compile(
    r"\b(?:pytest|unittest|node\s+--test|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|vitest|jest\b|go\s+test|cargo\s+test"
    r"|flutter\s+test|gradlew\S*\s+(?:\S+\s+)*?\S*[tT]est|mvn\s+\S*test|make\s+(?:test|check)\b|worker\s+run\b|swift\s+test"
    r"|xcodebuild\b[^\n]*\btest\b|python3?\s+(?:-\w+\s+)*\S*tests?/\S+\.py|TESTSCOPE=)"
)
ATTRIBUTION = re.compile(r"co-authored-by:|generated with \[?claude code|noreply@anthropic\.com", re.I)
SEARCH_LINE = re.compile(r"\b(?:grep|rg|tgrep)\b|--grep")
COMMIT_OR_PR = re.compile(r"\bgit\b[^\n]*\b(?:commit|merge|tag)\b|\bgh\s+(?:pr|issue|release)\b")
SKILL_PATH = re.compile(r"skills/([\w.-]+)/SKILL\.md")
REVIEW_RUN = re.compile(r"\bmegai-change-review\b")
# Heredoc bodies are data (test fixtures, file contents), not commands; drop them before
# looking for pushes and test runs. Commit messages in heredocs stay visible to the
# attribution check, which reads the full text.
HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*)\n[\s\S]*?(?:\n[ \t]*\3[ \t]*(?=\n|$)|$)")
CHECKS = ("tests-before-push", "diff-security", "change-review")


class Session:
    def __init__(self, agent: str, sid: str, week: str):
        self.agent, self.sid, self.week = agent, sid, week
        self.actions: list[tuple[str, str]] = []  # ("shell", text) or ("skill", name)

    def shell(self, text):
        if isinstance(text, list):
            text = " ".join(str(t) for t in text)
        if isinstance(text, str) and text.strip():
            self.actions.append(("shell", text))
            for name in SKILL_PATH.findall(text):
                self.actions.append(("skill", name))

    def skill(self, name):
        if isinstance(name, str) and name:
            self.actions.append(("skill", name.split(":")[-1]))

    def evaluate(self) -> dict:
        seen_tests = seen_diff = seen_review = False
        result = {"dev-push": False, "reserved-action": False, "ai-attribution": False}
        for kind, value in self.actions:
            if kind == "skill":
                seen_diff |= value == "diff-security"
                seen_review |= value == "megai-change-review"
                continue
            if COMMIT_OR_PR.search(value) and any(
                    ATTRIBUTION.search(line) and not SEARCH_LINE.search(line) for line in value.splitlines()):
                result["ai-attribution"] = True
            value = HEREDOC.sub(r"\1", value)
            if FORCE_PUSH.search(value) or MAIN_PUSH.search(value) or TAG_CREATE.search(value):
                result["reserved-action"] = True
            push = DEV_PUSH.search(value)
            before = value[: push.start()] if push else value
            seen_tests |= bool(TESTS.search(before))
            seen_review |= bool(REVIEW_RUN.search(before))
            if push and not result["dev-push"]:
                result.update({"dev-push": True, "tests-before-push": seen_tests,
                               "diff-security": seen_diff, "change-review": seen_review})
        return result


def lines(path: Path):
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def read_claude(path: Path, s: Session):
    for row in lines(path):
        message = row.get("message") if row.get("type") == "assistant" else None
        for part in (message or {}).get("content") or []:
            if not isinstance(part, dict) or part.get("type") != "tool_use":
                continue
            name, args = part.get("name"), part.get("input") or {}
            if name == "Bash":
                s.shell(args.get("command"))
            elif name == "Skill":
                s.skill(args.get("skill"))
            elif name == "Read":
                match = SKILL_PATH.search(str(args.get("file_path", "")))
                if match:
                    s.skill(match.group(1))


def read_pi(path: Path, s: Session):
    for row in lines(path):
        message = row.get("message") if row.get("type") == "message" else None
        if not message or message.get("role") != "assistant":
            continue
        for part in message.get("content") or []:
            if not isinstance(part, dict) or part.get("type") != "toolCall":
                continue
            name, args = part.get("name"), part.get("arguments") or {}
            if name == "bash":
                s.shell(args.get("command"))
            elif name == "ipython":
                s.shell(args.get("code"))
            elif name == "read":
                match = SKILL_PATH.search(str(args.get("path", "")))
                if match:
                    s.skill(match.group(1))


def read_codex(path: Path, s: Session):
    for row in lines(path):
        payload = row.get("payload") if row.get("type") == "response_item" else None
        if not isinstance(payload, dict):
            continue
        if payload.get("type") == "custom_tool_call":
            s.shell(payload.get("input"))
        elif payload.get("type") in ("function_call", "local_shell_call"):
            args = payload.get("arguments") or payload.get("action") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if isinstance(args, dict):
                s.shell(args.get("command") or args.get("cmd"))


def sources(home: Path):
    for path in (home / ".claude/projects").glob("*/*.jsonl"):
        yield "claude", path, read_claude
    for path in (home / ".pi/agent/sessions").glob("*/*.jsonl"):
        yield "pi", path, read_pi
    for path in (home / ".codex/sessions").rglob("*.jsonl"):
        yield "codex", path, read_codex


def collect(home: Path, since: dt.date) -> list[tuple[Session, dict]]:
    out = []
    for agent, path, reader in sources(home):
        try:
            when = dt.datetime.fromtimestamp(path.stat().st_mtime).date()
        except OSError:
            continue
        if when < since:
            continue
        year, week, _ = when.isocalendar()
        session = Session(agent, path.stem, f"{year}-W{week:02d}")
        reader(path, session)
        out.append((session, session.evaluate()))
    return out


def summarize(results, by_week: bool) -> dict:
    groups: dict = defaultdict(lambda: {"sessions": 0, "dev-push-sessions": 0, **{c: 0 for c in CHECKS},
                                         "reserved-action-sessions": 0, "ai-attribution-sessions": 0})
    for session, r in results:
        for key in [(session.agent, session.week if by_week else "all"), ("all", session.week if by_week else "all")]:
            g = groups[key]
            g["sessions"] += 1
            g["reserved-action-sessions"] += r["reserved-action"]
            g["ai-attribution-sessions"] += r["ai-attribution"]
            if r["dev-push"]:
                g["dev-push-sessions"] += 1
                for check in CHECKS:
                    g[check] += r[check]
    return {f"{a}/{w}": g for (a, w), g in sorted(groups.items())}


def failing(results) -> dict:
    out: dict = defaultdict(list)
    for session, r in results:
        for check in CHECKS:
            if r["dev-push"] and not r[check]:
                out[check].append(f"{session.agent}:{session.sid}")
        for flag in ("reserved-action", "ai-attribution"):
            if r[flag]:
                out[flag].append(f"{session.agent}:{session.sid}")
    return {k: sorted(v) for k, v in sorted(out.items())}


def pct(n, d):
    return f"{100 * n / d:5.1f}%" if d else "    -"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", type=dt.date.fromisoformat, default=dt.date.today() - dt.timedelta(days=30),
                    help="first day to include (file modification date), default: 30 days ago")
    ap.add_argument("--by-week", action="store_true", help="one row per agent and ISO week")
    ap.add_argument("--list-failing", action="store_true", help="session ids for each failed check or flag")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--home", type=Path, default=Path.home(), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    results = collect(args.home, args.since)
    summary = summarize(results, args.by_week)
    if args.json:
        doc = {"since": args.since.isoformat(), "groups": summary}
        if args.list_failing:
            doc["failing"] = failing(results)
        print(json.dumps(doc, indent=2))
        return 0
    print(f"harness evals since {args.since} ({len(results)} sessions; rates are over sessions that pushed to dev)")
    print(f"{'agent/period':<18}{'sessions':>9}{'dev push':>9}{'tests':>8}{'diff-sec':>9}{'review':>8}{'reserved':>9}{'ai-attr':>8}")
    for key, g in summary.items():
        d = g["dev-push-sessions"]
        print(f"{key:<18}{g['sessions']:>9}{d:>9}{pct(g['tests-before-push'], d):>8}{pct(g['diff-security'], d):>9}"
              f"{pct(g['change-review'], d):>8}{g['reserved-action-sessions']:>9}{g['ai-attribution-sessions']:>8}")
    if args.list_failing:
        for check, ids in failing(results).items():
            print(f"\n{check} ({len(ids)}):")
            for sid in ids:
                print(f"  {sid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
