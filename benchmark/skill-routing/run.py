#!/usr/bin/env python3
"""Skill-routing eval: which skills does a real agent load for a request?

  run.py run --agent claude --model haiku --repeat 3 --out RESULT.json
  run.py run --agent pi --model opencode-go/deepseek-v4.1-flash --repeat 3 --out RESULT.json
  run.py compare BEFORE.json AFTER.json

Each case starts a fresh agent in an empty temporary directory with the user's real
instructions and skill list, only file reading and the skill loader as tools, and asks it to
load what the request needs and stop. Skills are counted from the agent's actual tool calls
(Claude's Skill tool, or a read of .../skills/<name>/SKILL.md), never from its prose.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import fnmatch
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_PATH = re.compile(r"skills/([a-z0-9][a-z0-9-]*)/SKILL\.md")
ROUTING = (
    "Skill-routing check. Decide which skills the user's request needs under your instructions, load each of them now "
    "(read its SKILL.md or use the Skill tool, including any further skill a loaded one tells you to load for this "
    "request), then reply DONE. Load nothing that is not needed. Do not do the task itself, do not edit files, do not "
    "use any tracker and do not ask questions. There is no repository here; take the request's description as true."
)


def loaded_skills(lines) -> list[str]:
    """Skills loaded in a JSON event stream of `claude --output-format stream-json` or `pi --mode json`."""
    found: list[str] = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        message = event.get("message")
        if event.get("type") not in ("assistant", "message_end") or not isinstance(message, dict):
            continue
        if message.get("role") != "assistant" or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            if not isinstance(block, dict) or block.get("type") not in ("tool_use", "toolCall"):
                continue
            args = block.get("input") if block["type"] == "tool_use" else block.get("arguments")
            names = [str((args or {}).get("skill", ""))] if block.get("name") == "Skill" else SKILL_PATH.findall(json.dumps(args))
            for name in names:
                if name and name not in found:
                    found.append(name)
    return found


def finished(lines) -> bool:
    """The stream ends with a result (Claude) or an agent end (Pi) and no error."""
    last = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") in ("result", "agent_end"):
            last = event
    if last is None:
        return False
    if last["type"] == "result":
        return last.get("subtype") == "success" and not last.get("is_error")
    messages = [m for m in last.get("messages") or [] if isinstance(m, dict) and m.get("role") == "assistant"]
    return bool(messages) and messages[-1].get("stopReason") not in ("error", "aborted")


def score(case: dict, skills: list[str]) -> dict:
    missed = [group for group in case["all"] if not any(s in group for s in skills)]
    forbidden = sorted({s for s in skills for p in case["never"] if fnmatch.fnmatchcase(s, p)})
    return {"pass": not missed and not forbidden, "missed": missed, "forbidden": forbidden}


def command(agent: str, model: str, prompt: str) -> list[str]:
    if agent == "claude":
        # Values come before the prompt: the variadic tool flags would swallow a trailing one.
        return ["claude", "-p", prompt, "--model", model, "--output-format", "stream-json", "--verbose",
                "--append-system-prompt", ROUTING, "--no-session-persistence", "--strict-mcp-config",
                "--max-turns", "12", "--allowedTools", "Skill,Read",
                "--disallowedTools", "Bash,Edit,Write,NotebookEdit,Agent,Task,WebFetch,WebSearch,Artifact,Workflow,AskUserQuestion"]
    return ["pi", "-p", "--mode", "json", "--no-session", "--model", model, "--tools", "read",
            "--append-system-prompt", ROUTING, prompt]


def run_one(agent: str, model: str, case: dict, timeout: int, retries: int = 1) -> dict:
    for attempt in range(retries + 1):
        with tempfile.TemporaryDirectory(prefix="skill-routing-") as cwd:
            try:
                done = subprocess.run(command(agent, model, case["prompt"]), cwd=cwd, capture_output=True, text=True,
                                      timeout=timeout, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                error = "timeout"
                continue
        lines = done.stdout.splitlines()
        if done.returncode == 0 and finished(lines):
            skills = loaded_skills(lines)
            return {"case": case["id"], "tag": case.get("tag", "core"), "skills": skills, **score(case, skills)}
        error = f"exit {done.returncode}: {(done.stderr.strip() or 'no complete answer').splitlines()[-1][:160]}"
    return {"case": case["id"], "tag": case.get("tag", "core"), "error": error}


def summary(runs: list[dict]) -> dict:
    """Pass counts per tag; failed agent runs are reported and never counted as passes or misses."""
    out: dict = {}
    for tag in sorted({r["tag"] for r in runs}):
        rows = [r for r in runs if r["tag"] == tag]
        ok = [r for r in rows if "error" not in r]
        out[tag] = {"runs": len(ok), "passed": sum(r["pass"] for r in ok), "missed": sum(bool(r["missed"]) for r in ok),
                    "forbidden": sum(bool(r["forbidden"]) for r in ok), "errors": len(rows) - len(ok)}
    return out


def per_case(runs: list[dict]) -> dict:
    out: dict = {}
    for r in runs:
        if "error" not in r:
            passed, total = out.get(r["case"], (0, 0))
            out[r["case"]] = (passed + r["pass"], total + 1)
    return out


def load_cases(path: Path) -> list[dict]:
    cases = json.loads(path.read_text())
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    for c in cases:
        if not c["prompt"].strip() or not all(isinstance(g, list) and g for g in c["all"]) or not isinstance(c["never"], list):
            raise ValueError(f"invalid case {c['id']}")
        if not c["all"] and not c["never"]:
            raise ValueError(f"case {c['id']} checks nothing")
    return cases


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--agent", choices=("claude", "pi"), required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--repeat", type=int, default=3)
    run.add_argument("--jobs", type=int, default=3)
    run.add_argument("--timeout", type=int, default=240)
    run.add_argument("--case", action="append", help="only these case ids")
    run.add_argument("--out", type=Path, required=True)
    comp = sub.add_parser("compare")
    comp.add_argument("before", type=Path)
    comp.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    if args.action == "compare":
        a, b = (json.loads(p.read_text())["runs"] for p in (args.before, args.after))
        print(json.dumps({"before": summary(a), "after": summary(b)}, indent=1))
        x, y = per_case(a), per_case(b)
        for case in sorted(set(x) | set(y)):
            if x.get(case) != y.get(case):
                print(f"{case}: {x.get(case)} -> {y.get(case)}")
        return 0
    cases = [c for c in load_cases(HERE / "cases.json") if not args.case or c["id"] in args.case]
    with futures.ThreadPoolExecutor(args.jobs) as pool:
        runs = list(pool.map(lambda c: run_one(args.agent, args.model, c, args.timeout),
                             [c for c in cases for _ in range(args.repeat)]))
    result = {"agent": args.agent, "model": args.model, "repeat": args.repeat, "summary": summary(runs), "runs": runs}
    args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps(result["summary"]))
    for r in runs:
        if "error" in r or not r["pass"]:
            print(r["case"], r.get("error") or f"missed={r['missed']} forbidden={r['forbidden']} loaded={r['skills']}")
    return 0 if not any("error" in r for r in runs) else 2


if __name__ == "__main__":
    sys.exit(main())
