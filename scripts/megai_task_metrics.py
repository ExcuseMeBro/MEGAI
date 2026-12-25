#!/usr/bin/env python3
"""Where does agent wall time go? Read-only metrics over Pi, Claude Code and Codex sessions.

Reads ~/.pi/agent/sessions/**.jsonl, ~/.claude*/projects/**.jsonl and
~/.codex/sessions/**.jsonl (plus the local Brokan database for task status, when present)
and reports per session and per task: wall time, model vs tool vs user-wait time, slowest
tool calls, failures (by tool), retries, provider errors, compactions, idle gaps and tokens.

Every gap between two consecutive session events is charged to the event that ends it:
an assistant reply -> model, a tool result -> tool (by tool name), a user prompt or a
session resume -> user_wait, a background-task notification -> background_wait, a
provider error -> provider_error, a compaction -> compaction, anything else -> other.
Cache-warm pings are not events. When the session recorded how long the reply or tool
actually ran, the part of the gap beyond that is a stall (host asleep, an approval prompt,
a queue or retry back-off), and so is a Claude Code gap before a model request starts or
a reply gap over 30 min with no recorded duration.
Tools that wait for a person (AskUserQuestion, request_secret, ...) count as user_wait.
Gaps longer than --gap that are not model/tool/provider time, and stalls longer than
--gap, are idle gaps.

Never prints prompt text or tool output; tool-call heads are redacted and cut to 60
characters.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

HEAD_MAX = 60
HEAD_WINDOW = 400
TOP_KEEP = 10
MAX_LINE = 64 * 1024 * 1024
HOME = os.path.expanduser("~")

CLAUDE_SKIP = {
    "api-request-blob", "api-request-shape", "api-request-route", "data-flow-records",
    "data-flow-incomplete", "queue-operation", "last-prompt", "session-owner", "atis-latch", "mode",
    "pr-link", "tools-used", "cost-state", "derived-from", "frame-link", "file-history-snapshot",
    "file-history-delta", "fork-context-ref", "agent-setting", "permission-mode",
}
HEAD_KEYS = ("command", "cmd", "code", "description", "prompt", "query", "pattern", "path",
             "file_path", "url", "id", "name", "runId")
TASK_RE = re.compile(r"(?<![\w#/.-])([a-z][a-z0-9_-]{1,30})#(\d{1,6})\b")
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)

_REDACTIONS = [
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+@"), "***@"),
    (re.compile(r"(?i)\bbearer\s+[^\s'\"]+"), "Bearer ***"),
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"), "***"),
    (re.compile(r"\b(?:sk-|sk_|rk_|pk_|ghp_|gho_|ghs_|ghu_|github_pat_|glpat-|xox[abprs]-|AKIA|AIza)"
                r"[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"(?i)\b([\w-]*(?:api[_-]?key|token|secret|passw(?:or)?d|pwd|auth|credential)s?)"
                r"(\s*[:=]\s*)(['\"]?)[^\s'\"]+"), r"\1\2\3***"),
    (re.compile(r"(?<![\w/.-])(?=[A-Za-z0-9_=+-]*\d)(?=[A-Za-z0-9_=+-]*[A-Za-z])[A-Za-z0-9_=+-]{32,}"), "***"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***@***"),
]


def redact(text):
    text = str(text)
    if HOME and HOME != "/":
        text = text.replace(HOME, "~")
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


_PLAIN = re.compile(r"^[\w./~+-]+$")


def structural(text):
    """Keep only the leading plain words (program, subcommand, path) up to and including the first option or
    anything else: credentials passed as separate arguments (`curl --user u:p`, `-H`, `mysql -p`)
    can never reach the output, whatever their shape (megai#1792 review)."""
    words = []
    for word in text.split():
        if not _PLAIN.match(word) or len(words) == 4:
            break
        words.append(word)
        if word.startswith("-"):
            break  # an option's value may be a credential: stop right after the option
    return " ".join(words) + (" …" if len(words) < len(text.split()) else "")


def command_head(name, args):
    """A short, redacted label for a tool call: the first non-empty line of its main argument."""
    value = None
    if isinstance(args, dict):
        for key in HEAD_KEYS:
            if isinstance(args.get(key), (str, int)) and str(args.get(key)).strip():
                value = str(args[key])
                break
    elif isinstance(args, str):
        value = args
    if value is None:
        return ""
    line = next((ln for ln in value[:20000].splitlines() if ln.strip()), "")
    # Bound the redaction input: the token patterns are not linear on huge single-line strings.
    head = structural(redact(" ".join(line[:HEAD_WINDOW].split())))
    return head if len(head) <= HEAD_MAX else head[:HEAD_MAX - 1] + "…"


def parse_ts(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value / 1000 if value > 1e11 else float(value)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def classify_error(status, message):
    text = f"{status or ''} {message or ''}".lower()
    if status == 429 or "429" in text or "rate limit" in text or "rate_limit" in text or "too many requests" in text:
        return "429"
    if status in (401, 403) or re.search(r"\b40[13]\b", text) or "unauthor" in text or "auth" in text:
        return "auth"
    if (isinstance(status, int) and status >= 500) or re.search(r"\b5\d\d\b", text) or \
            "overloaded" in text or "server_error" in text or "internal server" in text:
        return "5xx"
    if "connection" in text or "network" in text or "timed out" in text or "timeout" in text or \
            "stream ended" in text or "socket" in text or "econn" in text:
        return "network"
    return "other"


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


class Session:
    def __init__(self, source, path):
        self.source = source
        self.path = path
        self.events = []  # (ts, seq, kind, payload)
        self.calls = {}  # id -> [name, args, call_ts]
        self.tokens = Counter()
        self.usage_by_msg = {}
        self.provider_errors = Counter()
        self.compactions = 0
        self.aborts = 0
        self.task_votes = Counter()
        self.task_order = {}
        self.models = Counter()
        self.title = None
        self.cwd = None
        self.session_id = None
        self.parent_id = None
        self.kind = "main"
        self.user_texts = 0

    def add(self, ts, kind, payload=None):
        if ts is not None:
            self.events.append((ts, len(self.events), kind, payload))

    def add_usage(self, usage):
        if isinstance(usage, dict):
            self.tokens["input"] += _int(usage.get("input"))
            self.tokens["cache_read"] += _int(usage.get("cacheRead"))
            self.tokens["cache_write"] += _int(usage.get("cacheWrite"))
            self.tokens["output"] += _int(usage.get("output"))

    def vote_tasks(self, text, weight):
        for match in TASK_RE.finditer(text[:50000]):
            task = f"{match.group(1)}#{match.group(2)}"
            self.task_votes[task] += weight
            self.task_order.setdefault(task, len(self.task_order))

    def user_prompt(self, ts, text):
        if self.user_texts < 40:
            self.user_texts += 1
            self.vote_tasks(REMINDER_RE.sub("", text), 1)
        self.add(ts, "user")

    def tool_call(self, ts, cid, name, args):
        self.calls[cid] = [name, args, ts]
        if "brokan" in name.lower() or ("brokan" in json.dumps(args)[:20000] if args else False):
            self.vote_tasks(json.dumps(args)[:20000] if not isinstance(args, str) else args, 3)


def parse_pi(path, session, *, strict_io=False):
    for entry in _records(path, strict_io):
        kind = entry.get("type")
        ts = parse_ts(entry.get("timestamp"))
        if kind == "session":
            session.session_id = entry.get("id")
            session.cwd = entry.get("cwd")
            parent = entry.get("parentSession")
            if parent:
                session.parent_id = str(parent)
                session.kind = "subagent"
            session.add(ts, "start")
        elif kind in ("model_change", "thinking_level_change"):
            # Written when a session is (re)started or a new prompt is routed: the gap before it is idle.
            session.add(ts, "resume")
        elif kind == "session_info":
            if isinstance(entry.get("name"), str):
                session.title = entry["name"]
            session.add(ts, "other")
        elif kind == "compaction":
            session.compactions += 1
            session.add(ts, "compaction")
        elif kind == "usage":
            # Cache-warm pings fire every few minutes while a tool runs or the session idles: count
            # their tokens, but they are not session activity and must not split the gap they sit in.
            session.add_usage(entry.get("usage"))
        elif kind in ("context_edit", "custom"):
            continue
        elif kind == "custom_message":
            custom = str(entry.get("customType") or "")
            session.add(ts, "background" if "completion" in custom or "notif" in custom else "other")
        elif kind == "message" and isinstance(entry.get("message"), dict):
            msg = entry["message"]
            role = msg.get("role")
            if role == "user":
                session.user_prompt(ts, text_of(msg.get("content")))
            elif role == "assistant":
                session.add_usage(msg.get("usage"))
                if isinstance(msg.get("model"), str):
                    session.models[msg["model"]] += 1
                stop = msg.get("stopReason")
                if stop == "error":
                    session.provider_errors[classify_error(None, msg.get("errorMessage"))] += 1
                    session.add(ts, "provider_error")
                    continue
                if stop == "aborted":
                    session.aborts += 1
                session.add(ts, "assistant", (None, False, None, _seconds(msg.get("durationMs"))))
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "toolCall":
                        session.tool_call(ts, block.get("id"), str(block.get("name") or "?"),
                                          block.get("arguments"))
            elif role == "toolResult":
                session.add(ts, "tool_result", (msg.get("toolCallId"), bool(msg.get("isError")),
                                                msg.get("toolName"), _seconds(msg.get("durationMs"))))
            else:
                session.add(ts, "other")
        else:
            session.add(ts, "other")


def parse_claude(path, session, *, strict_io=False):
    stem = Path(path).stem
    if stem.startswith("agent-") or Path(path).parent.name == "subagents":
        session.kind = "subagent"
    for entry in _records(path, strict_io, claude=True):
        kind = entry.get("type")
        if session.session_id is None and isinstance(entry.get("sessionId"), str):
            session.session_id = entry["sessionId"]
            if session.kind == "subagent":
                session.parent_id = entry["sessionId"]
        if kind in ("custom-title", "ai-title", "agent-name"):
            value = entry.get("customTitle") or entry.get("aiTitle") or entry.get("agentName")
            if isinstance(value, str) and (kind == "custom-title" or not session.title):
                session.title = value
            continue
        ts = parse_ts(entry.get("timestamp"))
        if session.cwd is None and isinstance(entry.get("cwd"), str):
            session.cwd = entry["cwd"]
        msg = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if kind == "api-request":
            # The model request starts here; the gap before it is not model time.
            session.add(ts, "request")
        elif kind == "assistant":
            if entry.get("isApiErrorMessage"):
                status = entry.get("apiErrorStatus")
                session.provider_errors[classify_error(status, f"{entry.get('apiErrorType') or ''} "
                                                               f"{entry.get('error') or ''}")] += 1
                session.add(ts, "provider_error")
                continue
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
            if usage:
                session.usage_by_msg[msg.get("id") or entry.get("uuid") or len(session.usage_by_msg)] = usage
            if isinstance(msg.get("model"), str) and not msg["model"].startswith("<"):
                session.models[msg["model"]] += 1
            session.add(ts, "assistant")
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    session.tool_call(ts, block.get("id"), str(block.get("name") or "?"), block.get("input"))
        elif kind == "user":
            content = msg.get("content")
            results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
                if isinstance(content, list) else []
            if results:
                extra = entry.get("toolUseResult") if isinstance(entry.get("toolUseResult"), dict) else {}
                recorded = _seconds(extra.get("durationMs")) if len(results) == 1 else None
                if recorded is None and len(results) == 1 and _int(extra.get("durationSeconds")):
                    recorded = float(extra["durationSeconds"])
                for block in results:
                    session.add(ts, "tool_result", (block.get("tool_use_id"), bool(block.get("is_error")),
                                                    None, recorded))
            elif entry.get("isCompactSummary"):
                session.add(ts, "compaction_summary")
            elif entry.get("isMeta"):
                # Meta turns with an origin are task/peer/coordinator notifications (the session was
                # waiting on background work); the rest are slash-command caveats when the user returns.
                session.add(ts, "background" if isinstance(entry.get("origin"), dict) else "resume")
            else:
                session.user_prompt(ts, text_of(content))
        elif kind == "system":
            subtype = entry.get("subtype")
            if subtype == "api_error":
                err = entry.get("error") if isinstance(entry.get("error"), dict) else {}
                session.provider_errors[classify_error(err.get("status"), err.get("message"))] += 1
                session.add(ts, "provider_error")
            elif subtype == "compact_boundary":
                session.compactions += 1
                session.add(ts, "compaction")
            else:
                session.add(ts, "other")
    for usage in session.usage_by_msg.values():
        session.tokens["input"] += _int(usage.get("input_tokens"))
        session.tokens["cache_read"] += _int(usage.get("cache_read_input_tokens"))
        session.tokens["cache_write"] += _int(usage.get("cache_creation_input_tokens"))
        session.tokens["output"] += _int(usage.get("output_tokens"))


CODEX_EXIT_RE = re.compile(r'"exit_code"\s*:\s*(-?\d+)')
CODEX_WALL_RE = re.compile(r"Wall time:? ([0-9.]+) seconds")
CODEX_FAIL_RE = re.compile(r"\A\s*(?:Script (?:error|failed)|execution error|failed to )", re.I)


def codex_output(output):
    """(failed, recorded seconds or None) of a Codex tool output; reads its head and tail only."""
    text = output if isinstance(output, str) else text_of(output)
    probe = text[:2000] + text[-2000:] if len(text) > 4000 else text
    codes = CODEX_EXIT_RE.findall(probe)
    wall = CODEX_WALL_RE.search(probe)
    # The result envelope comes first; a later match is the command's own output.
    failed = bool(CODEX_FAIL_RE.search(probe)) or (bool(codes) and codes[0] != "0")
    return failed, float(wall.group(1)) if wall else None


def codex_prompt(content):
    """The user's own words, for task attribution only (never a report label): Codex also
    sends AGENTS.md and environment blocks as user text."""
    parts = content if isinstance(content, list) else [{"text": content}]
    texts = [b["text"] for b in parts if isinstance(b, dict) and isinstance(b.get("text"), str)]
    return "\n".join(t for t in texts if not t.lstrip().startswith(("<", "# AGENTS.md instructions")))


def parse_codex(path, session, *, strict_io=False):
    """Codex rollout files: one {timestamp, type, payload} object per line."""
    usage = None
    for row in _records(path, strict_io):
        if not isinstance(row.get("payload"), dict):
            continue
        ts, kind, body = parse_ts(row.get("timestamp")), row.get("type"), row["payload"]
        inner = body.get("type")
        if kind == "session_meta":
            session.session_id = body.get("session_id") or body.get("id") or session.session_id
            session.cwd = body.get("cwd") or session.cwd
        elif kind == "turn_context":
            if isinstance(body.get("model"), str):
                session.models[body["model"]] += 1
            session.cwd = body.get("cwd") or session.cwd
        elif kind == "event_msg":
            if inner == "task_started":
                session.add(ts, "user")  # the gap before a turn is the user's
            elif inner == "turn_aborted":
                session.aborts += 1
                session.add(ts, "assistant")
            elif inner == "task_complete":
                session.add(ts, "assistant")
            elif inner == "token_count" and isinstance(body.get("info"), dict):
                usage = body["info"].get("total_token_usage") or usage
        elif kind == "compacted":
            session.compactions += 1
            session.add(ts, "compaction")
        elif kind == "response_item":
            if inner == "message":
                if body.get("role") == "user":
                    text = codex_prompt(body.get("content"))
                    if text and session.user_texts < 40:
                        session.user_texts += 1
                        session.vote_tasks(text, 1)
                elif body.get("role") == "assistant":
                    session.add(ts, "assistant")
            elif inner == "reasoning":
                session.add(ts, "assistant")
            elif inner in ("custom_tool_call", "function_call", "local_shell_call"):
                args = body.get("input") if inner == "custom_tool_call" else body.get("arguments")
                if isinstance(args, str) and inner == "function_call":
                    try:
                        args = json.loads(args)
                    except ValueError:
                        pass
                elif isinstance(args, str):
                    args = {"code": args}
                session.add(ts, "assistant")
                if body.get("call_id"):
                    session.tool_call(ts, body["call_id"], str(body.get("name") or inner), args)
            elif inner in ("custom_tool_call_output", "function_call_output"):
                failed, seconds = codex_output(body.get("output"))
                session.add(ts, "tool_result", (body.get("call_id"), failed, None, seconds))
    if isinstance(usage, dict):
        cached = _int(usage.get("cached_input_tokens"))
        session.tokens["input"] += max(0, _int(usage.get("input_tokens")) - cached)
        session.tokens["cache_read"] += cached
        session.tokens["output"] += _int(usage.get("output_tokens"))


PARSERS = {"pi": parse_pi, "claude": parse_claude, "codex": parse_codex}


def _seconds(ms):
    return ms / 1000 if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0 else None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _records(path, strict_io, *, claude=False):
    for raw in _lines(path, strict_io):
        # Keep the fast skip for normal reports, but validate every record for traces.
        if claude and not strict_io:
            start = raw.find(b'"type":"')
            if start >= 0:
                first = raw[start + 8:raw.find(b'"', start + 8)].decode("ascii", "replace")
                if first in CLAUDE_SKIP:
                    continue
            if b'"type":"attachment"' in raw:
                continue
        try:
            entry = json.loads(raw.decode("utf-8") if strict_io else raw)
            if not isinstance(entry, dict):
                raise ValueError("expected session object")
        except ValueError:
            if strict_io:
                raise ValueError("invalid session record") from None
            continue
        yield entry


def _lines(path, strict_io=False):
    with open(path, "rb") as stream:
        while True:
            raw = stream.readline(MAX_LINE + 1)
            if not raw:
                return
            if len(raw) <= MAX_LINE:
                yield raw
            elif strict_io:
                raise ValueError("oversized session record")


CATEGORY = {"assistant": "model", "tool_result": "tool", "user": "user_wait", "resume": "user_wait",
            "provider_error": "provider_error", "compaction": "compaction",
            "compaction_summary": "compaction", "background": "background_wait", "request": "stall"}
# A gap longer than the duration the session recorded for the reply or tool run (plus this slack)
# is split: the recorded part is model/tool time, the rest is a stall (host asleep, an approval
# prompt, a queue or a retry back-off) that no tool or model was working through.
STALL_SLACK = 60
# Claude Code records no reply duration; a gap this long before a reply is a stall, not model time.
MODEL_GAP_CAP = 1800
USER_TOOLS = re.compile(r"(?i)askuserquestion|request_secret|exitplanmode|ask_user|elicit")


def summarize(session, gap_threshold):
    events = sorted(session.events)
    out = {
        "source": session.source, "kind": session.kind,
        "id": session.session_id or hashlib.sha1(session.path.encode()).hexdigest()[:12],
        "parent_id": session.parent_id,
        "file_id": hashlib.sha1(session.path.encode()).hexdigest()[:12],
        "title": command_head("", session.title or "") or None,
        "project": redact(Path(session.cwd).name) if session.cwd else None,
        "models": [m for m, _ in session.models.most_common(3)],
    }
    time_s = Counter()
    tool_time = Counter()
    idle = []
    durations = []
    failed = 0
    failed_by_tool = Counter()
    signatures = Counter()
    failed_signatures = set()
    retries = retries_after_error = 0
    for index, (ts, _, kind, payload) in enumerate(events):
        if index:
            gap = ts - events[index - 1][0]
            category = CATEGORY.get(kind, "other")
            recorded = payload[3] if payload else None
            if recorded is None and kind == "assistant" and gap > MODEL_GAP_CAP:
                recorded = 0  # no reply streams this long: the host slept or the request hung
            stall = gap - recorded if recorded is not None and gap - recorded > STALL_SLACK else 0
            time_s[category] += gap - stall
            time_s["stall"] += stall
            if kind == "tool_result":
                call = session.calls.get(payload[0])
                name = call[0] if call else (payload[2] or "?")
                if USER_TOOLS.search(name):
                    category = "user_wait"
                    time_s["tool"] -= gap - stall
                    time_s["user_wait"] += gap - stall
                else:
                    tool_time[name] += gap - stall
            if gap > gap_threshold and category not in ("model", "tool", "provider_error"):
                idle.append({"start": _iso(events[index - 1][0]), "seconds": round(gap), "ended_by": kind})
            elif stall > gap_threshold:
                idle.append({"start": _iso(events[index - 1][0]), "seconds": round(stall),
                             "ended_by": f"{kind}:stall"})
        if kind == "tool_result":
            call = session.calls.get(payload[0])
            if payload[1]:
                failed += 1
                failed_by_tool[call[0] if call else (payload[2] or "?")] += 1
            if call is None:
                continue
            name, args, call_ts = call
            seconds = payload[3] if payload[3] is not None else ts - call_ts
            durations.append({"tool": name, "seconds": round(seconds, 1),
                              "head": command_head(name, args), "error": payload[1]})
            sig = hashlib.sha1(f"{name}\0{json.dumps(args, sort_keys=True, default=str)}".encode()).hexdigest()
            if signatures[sig]:
                retries += 1
                if sig in failed_signatures:
                    retries_after_error += 1
            signatures[sig] += 1
            if payload[1]:
                failed_signatures.add(sig)
    durations.sort(key=lambda d: -d["seconds"])
    ranked = sorted(session.task_votes, key=lambda t: (-session.task_votes[t], session.task_order[t]))
    out.update({
        "start": _iso(events[0][0]) if events else None,
        "end": _iso(events[-1][0]) if events else None,
        "end_ts": events[-1][0] if events else 0,
        "wall_s": round(events[-1][0] - events[0][0]) if events else 0,
        "time_s": {k: round(v) for k, v in time_s.items() if round(v)},
        "tool_time_s": {k: round(v) for k, v in tool_time.most_common() if round(v)},
        "tool_calls": len(session.calls),
        "failed_tool_calls": failed,
        "failed_by_tool": dict(failed_by_tool.most_common()),
        "calls_by_tool": dict(Counter(c[0] for c in session.calls.values()).most_common()),
        "retries": retries,
        "retries_after_error": retries_after_error,
        "provider_errors": dict(session.provider_errors),
        "compactions": session.compactions,
        "aborts": session.aborts,
        "idle_gaps": idle,
        "tokens": {k: session.tokens[k] for k in ("input", "cache_read", "cache_write", "output")},
        "slowest_tools": durations[:TOP_KEEP],
        "task": ranked[0] if ranked else None,
        "task_ids": ranked[:5],
    })
    return out


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def analyze_file(job, *, strict_io=False):
    source, path, gap_threshold = job
    session = Session(source, path)
    try:
        PARSERS[source](path, session, strict_io=strict_io)
    except OSError:
        if strict_io:
            raise
        return None
    if not session.events:
        return None
    return summarize(session, gap_threshold)


# ---------------------------------------------------------------- collection

def parse_since(text):
    match = re.fullmatch(r"(\d+)([dhm])", text.strip())
    if not match:
        raise argparse.ArgumentTypeError("use e.g. 7d, 12h or 30m")
    unit = {"d": "days", "h": "hours", "m": "minutes"}[match.group(2)]
    return timedelta(**{unit: int(match.group(1))})


def find_files(roots, since_ts):
    for source, root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for path in root.rglob("*.jsonl"):
            try:
                if path.is_symlink() or path.stat().st_mtime < since_ts:
                    continue
                size = path.stat().st_size
            except OSError:
                continue
            yield size, source, str(path)


def strict_files(roots, since_ts):
    # Path.rglob suppresses directory scan errors. Missing optional agent homes
    # are normal; losing access to an existing tree or log is not an empty result.
    def fail(error):
        raise error

    for source, root in roots:
        try:
            os.stat(root)
        except FileNotFoundError:
            continue
        for folder, _, names in os.walk(root, onerror=fail):
            for name in names:
                if name.endswith(".jsonl"):
                    path = os.path.join(folder, name)
                    info = os.lstat(path)
                    if stat.S_ISREG(info.st_mode) and info.st_mtime >= since_ts:
                        yield info.st_size, source, path


def collect(roots, since_ts, gap_threshold, jobs, *, strict_io=False):
    find = strict_files if strict_io else find_files
    analyze = partial(analyze_file, strict_io=strict_io)
    files = sorted(find(roots, since_ts), reverse=True)
    work = [(source, path, gap_threshold) for _, source, path in files]
    if jobs > 1 and len(work) > 4:
        import multiprocessing
        with multiprocessing.get_context("spawn").Pool(jobs) as pool:
            results = list(pool.imap_unordered(analyze, work, chunksize=2))
    else:
        results = [analyze(job) for job in work]
    sessions = [r for r in results if r and r["end_ts"] >= since_ts]
    # A Claude subagent with no task of its own works for its parent session's task.
    parents = {s["id"]: s for s in sessions if s["kind"] == "main"}
    for s in sessions:
        if s["kind"] == "subagent" and not s["task"] and s["parent_id"] in parents:
            s["task"] = parents[s["parent_id"]]["task"]
    return sessions


def brokan_info(db_path, task_ids):
    if not task_ids or not db_path or not Path(db_path).is_file():
        return {}
    info = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        try:
            for task in task_ids:
                slug, number = task.split("#", 1)
                row = conn.execute(
                    "SELECT t.status, t.created_at, t.updated_at, t.title FROM tasks t "
                    "JOIN projects p ON p.id = t.project_id WHERE p.slug = ? AND t.id = ?",
                    (slug, int(number))).fetchone()
                if not row:
                    continue
                tracked = 0
                for table in ("time_entries", "automatic_time_entries"):
                    try:
                        tracked += conn.execute(f"SELECT COALESCE(SUM(seconds), 0) FROM {table} WHERE task_id = ?",
                                                (int(number),)).fetchone()[0] or 0
                    except sqlite3.Error:
                        pass
                info[task] = {"status": row[0], "created": row[1], "updated": row[2],
                              "title": command_head("", row[3] or ""), "tracked_s": int(tracked)}
        finally:
            conn.close()
    except sqlite3.Error:
        return info
    return info


def merge(sessions):
    total = {"sessions": len(sessions), "wall_s": 0, "time_s": Counter(), "tool_time_s": Counter(),
             "tool_calls": 0, "failed_tool_calls": 0, "retries": 0, "retries_after_error": 0,
             "provider_errors": Counter(), "compactions": 0, "idle_gaps": 0, "idle_gap_s": 0,
             "tokens": Counter(), "failed_by_tool": Counter(), "calls_by_tool": Counter()}
    for s in sessions:
        total["wall_s"] += s["wall_s"]
        total["time_s"].update(s["time_s"])
        total["tool_time_s"].update(s["tool_time_s"])
        total["provider_errors"].update(s["provider_errors"])
        total["tokens"].update(s["tokens"])
        total["failed_by_tool"].update(s.get("failed_by_tool", {}))
        total["calls_by_tool"].update(s.get("calls_by_tool", {}))
        for key in ("tool_calls", "failed_tool_calls", "retries", "retries_after_error", "compactions"):
            total[key] += s[key]
        total["idle_gaps"] += len(s["idle_gaps"])
        total["idle_gap_s"] += sum(g["seconds"] for g in s["idle_gaps"])
    for key in ("time_s", "tool_time_s", "provider_errors", "tokens", "failed_by_tool", "calls_by_tool"):
        total[key] = dict(total[key].most_common())
    return total


def build_report(args):
    since_ts = time.time() - args.since.total_seconds()
    roots = []
    if args.source in ("pi", "all"):
        roots += [("pi", r) for r in args.pi_root]
    if args.source in ("claude", "all"):
        roots += [("claude", r) for r in args.claude_root]
    if args.source in ("codex", "all"):
        roots += [("codex", r) for r in args.codex_root]
    sessions = collect(roots, since_ts, args.gap * 60, args.jobs, strict_io=args.strict_io)
    if args.task:
        wanted = args.task.lower()
        sessions = [s for s in sessions if s["task"] == wanted or wanted in s["task_ids"]]
    sessions.sort(key=lambda s: -s["wall_s"])
    for s in sessions:
        s["slowest_tools"] = s["slowest_tools"][:args.top]
        s.pop("end_ts", None)
    groups = defaultdict(list)
    for s in sessions:
        if s["task"]:
            groups[s["task"]].append(s)
    brokan = {} if args.no_brokan else brokan_info(args.brokan_db, list(groups))
    tasks = []
    for task, members in groups.items():
        entry = {"task": task, **merge(members)}
        entry["first"] = min(s["start"] for s in members)
        entry["last"] = max(s["end"] for s in members)
        entry["span_s"] = round(parse_ts(entry["last"]) - parse_ts(entry["first"]))
        if task in brokan:
            entry["brokan"] = brokan[task]
        tasks.append(entry)
    tasks.sort(key=lambda t: -t["span_s"])
    return {"since": _iso(since_ts), "sessions": sessions, "tasks": tasks, "summary": merge(sessions)}


# ---------------------------------------------------------------- text output

def dur(seconds):
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


def num(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def time_line(time_s, wall):
    parts = []
    for key in ("model", "tool", "user_wait", "background_wait", "stall", "provider_error", "compaction", "other"):
        if time_s.get(key):
            share = f" {100 * time_s[key] / wall:.0f}%" if wall else ""
            parts.append(f"{key} {dur(time_s[key])}{share}")
    return " | ".join(parts)


def counts_line(s):
    errors = ", ".join(f"{k}×{v}" for k, v in s["provider_errors"].items()) or "0"
    idle = s["idle_gaps"] if isinstance(s["idle_gaps"], int) else len(s["idle_gaps"])
    idle_s = s.get("idle_gap_s", sum(g["seconds"] for g in s["idle_gaps"]) if isinstance(s["idle_gaps"], list) else 0)
    return (f"tools {s['tool_calls']} (failed {s['failed_tool_calls']}, retries {s['retries']}, "
            f"after-error {s['retries_after_error']}) | provider errors {errors} | compactions {s['compactions']}"
            f" | idle gaps {idle} ({dur(idle_s)})")


def token_line(tokens):
    return (f"tokens in {num(tokens.get('input', 0))} + cache {num(tokens.get('cache_read', 0))} read / "
            f"{num(tokens.get('cache_write', 0))} write, out {num(tokens.get('output', 0))}")


def render(report, args):
    lines = [f"Agent time since {report['since']} — {len(report['sessions'])} sessions, "
             f"{len(report['tasks'])} tasks (gaps charged to the event that ends them)"]
    shown = report["sessions"] if args.sessions == 0 else report["sessions"][:args.sessions]
    lines.append(f"\n== Sessions (longest wall time first, {len(shown)} of {len(report['sessions'])}) ==")
    for s in shown:
        label = " ".join(x for x in (s["title"] and f'"{s["title"]}"', s["project"] and f"[{s['project']}]",
                                    s["task"] and f"task={s['task']}") if x)
        lines.append(f"\n[{s['source']}{'/sub' if s['kind'] == 'subagent' else ''}] {s['start']} "
                     f"{s['id'][:12]} {label} {','.join(s['models'][:2])}".rstrip())
        lines.append(f"  wall {dur(s['wall_s'])}: {time_line(s['time_s'], s['wall_s'])}")
        lines.append(f"  {counts_line(s)}")
        lines.append(f"  {token_line(s['tokens'])}")
        for t in s["slowest_tools"]:
            lines.append(f"    {dur(t['seconds']):>7}  {t['tool'][:28]:<28} {'ERR ' if t['error'] else ''}{t['head']}")
    if report["tasks"]:
        lines.append("\n== Tasks (first→last session event) ==")
        for t in report["tasks"][:max(args.sessions, 20) if args.sessions else None]:
            b = t.get("brokan")
            extra = f" | brokan {b['status']}, created {b['created']}, tracked {dur(b['tracked_s'])}" if b else ""
            lines.append(f"\n{t['task']}: span {dur(t['span_s'])}, {t['sessions']} sessions, "
                         f"summed wall {dur(t['wall_s'])}{extra}")
            lines.append(f"  {time_line(t['time_s'], t['wall_s'])}")
            lines.append(f"  {counts_line(t)}")
    summary = report["summary"]
    lines.append("\n== Biggest time sinks (all sessions) ==")
    sinks = []
    for name, secs in summary["tool_time_s"].items():
        sinks.append((secs, f"tool wait: {name}"))
    for key, label in (("model", "model time"), ("user_wait", "idle / waiting on user"),
                       ("stall", "stall (gap beyond the recorded tool/model run)"),
                       ("background_wait", "waiting on background task / subagent / peer"),
                       ("provider_error", "provider errors"), ("compaction", "compaction"), ("other", "other")):
        if summary["time_s"].get(key):
            sinks.append((summary["time_s"][key], label))
    total = summary["wall_s"] or 1
    for secs, label in sorted(sinks, reverse=True)[:max(args.top * 3, 10)]:
        lines.append(f"  {dur(secs):>9}  {100 * secs / total:5.1f}%  {label}")
    lines.append(f"  total wall {dur(summary['wall_s'])}; {counts_line(summary)}")
    lines.append(f"  {token_line(summary['tokens'])}")
    if summary["failed_by_tool"]:
        lines.append("\n== Failed tool calls by tool ==")
        for name, count in list(summary["failed_by_tool"].items())[:max(args.top * 2, 10)]:
            calls = summary["calls_by_tool"].get(name, 0)
            share = f"{100 * count / calls:5.1f}%" if calls else "    ?"
            lines.append(f"  {count:>6} of {calls:>6}  {share}  {name[:40]}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="megai-task-metrics", description=__doc__.split("\n\n")[0])
    parser.add_argument("--since", type=parse_since, default=parse_since("7d"), help="window, e.g. 7d, 12h (default 7d)")
    parser.add_argument("--source", choices=("pi", "claude", "codex", "all"), default="all")
    parser.add_argument("--task", help="only sessions that mention this task id, e.g. megai#1790")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--top", type=int, default=5, help="slowest tool calls per session (default 5)")
    parser.add_argument("--sessions", type=int, default=15, help="sessions listed in text mode (0 = all)")
    parser.add_argument("--gap", type=float, default=5, help="idle gap threshold in minutes (default 5)")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--pi-root", action="append", help="Pi sessions dir (repeatable)")
    parser.add_argument("--claude-root", action="append", help="Claude Code projects dir (repeatable)")
    parser.add_argument("--codex-root", action="append", help="Codex sessions dir (repeatable)")
    parser.add_argument("--brokan-db", default=os.environ.get("BROKAN_DB", str(Path.home() / "brokan/brokan.db")))
    parser.add_argument("--no-brokan", action="store_true")
    parser.add_argument("--strict-io", action="store_true", help="fail on session scan, read or record errors")
    args = parser.parse_args(argv)
    args.pi_root = args.pi_root or [str(Path.home() / ".pi/agent/sessions")]
    # Every Claude home: T3 Code runs extra accounts from ~/.claude-<N>.
    args.codex_root = args.codex_root or [str(Path.home() / ".codex/sessions")]
    args.top = max(0, args.top)
    try:
        if not args.claude_root:
            if args.strict_io:
                with os.scandir(Path.home()) as entries:
                    args.claude_root = [os.path.join(e.path, "projects") for e in entries
                                        if e.name.startswith(".claude") and e.is_dir()]
            else:
                args.claude_root = [str(p) for p in sorted(Path.home().glob(".claude*/projects")) if p.is_dir()]
        report = build_report(args)
    except (OSError, ValueError):
        if not args.strict_io:
            raise
        parser.error("unable to scan or read agent sessions")
    if args.json:
        json.dump(report, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print(render(report, args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
