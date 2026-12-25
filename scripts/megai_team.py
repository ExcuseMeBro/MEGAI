#!/usr/bin/python3 -I
"""Local, read-only Chief of Staff. The board is the event log, not an instruction source."""

import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time


HOME = Path.home()
STATE = HOME / ".pi/agent/state/team"
SLUG = r"[a-z0-9][a-z0-9_-]{0,63}"
FLOW_FILE = "flow-v1.json"
TASK = re.compile(rf"{SLUG}#[0-9]{{1,15}}")
METRICS_KEY = re.compile(r"[a-z][a-z0-9_-]{1,30}#[0-9]{1,6}")
HISTORY = 32
STATES = ("backlog", "todo", "doing", "review", "done", "other")
ACTIONS = ("human", "approval", "access", "scope", "decision")
NEED = re.compile(r"TEAM:need (approval|access|scope|decision)")
LESSON = re.compile(rf"TEAM:lesson ({SLUG}) ({SLUG})")
CLOSED = re.compile(rf"TEAM:closed ({SLUG})")
RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}


def launch_agent():
    return {
        "Label": "uz.megai.team",
        "ProgramArguments": [str(HOME / ".local/bin/megai-team"), "--refresh"],
        "WatchPaths": [str(HOME / "brokan/brokan.db")],
        "StartCalendarInterval": {"Hour": 9, "Minute": 0},
        "RunAtLoad": True,
        "ThrottleInterval": 30,
        "ProcessType": "Background",
    }


def export_board():
    # No shell, network client, or board writes. Use the same home as the Mac service.
    result = subprocess.run(
        [HOME / ".local/bin/brokan", "export", "--home", HOME / "brokan", "-f", "json"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=30,
    )
    return json.loads(result.stdout)["projects"]


def summarize(projects, now, project=None, details=False, *, view=None):
    needs, reviews, suggestions = [], [], []
    titles = {}
    doing = 0
    found = False
    if not isinstance(projects, list):
        raise ValueError("projects")
    for board in projects:
        slug = board["slug"]
        if not isinstance(board["archived"], bool) or not isinstance(board["tasks"], list):
            raise ValueError("project schema")
        if board["archived"] or (project is not None and project != slug):
            continue
        if not re.fullmatch(SLUG, slug):
            raise ValueError("project id")
        found = True
        if view is not None:
            view["projects"].append(slug)
        events = []
        for task in board["tasks"]:
            if not isinstance(task["human"], bool) or not isinstance(task["comments"], list):
                raise ValueError("card schema")
            key = task["key"]
            if not TASK.fullmatch(key) or not key.startswith(slug + "#"):
                raise ValueError("card id")
            status = task["status"]
            reason = None
            for comment in sorted(task["comments"], key=lambda c: int(c["id"])):
                for line in comment["body"].splitlines():
                    if not line.startswith("TEAM:") or len(line) > 150:
                        continue
                    if line == "TEAM:clear":
                        reason = None
                    elif (match := NEED.fullmatch(line)):
                        reason = match[1]
                    elif LESSON.fullmatch(line) or CLOSED.fullmatch(line):
                        events.append((int(comment["id"]), key, line))

            active = status in ("todo", "doing", "review")
            if view is not None:
                if key in view["cards"] or not re.fullmatch(SLUG, status):
                    raise ValueError("card state")
                state = status if status in STATES else "other"
                view["cards"][key] = {"status": state, "need": None}
            if active:
                if details:
                    title = " ".join(task["title"].split())
                    titles[key] = "".join(ch for ch in title[:100] if ch.isprintable())
                updated = datetime.fromisoformat(task["updated_at"].replace("Z", "+00:00"))
                if status == "doing":
                    doing += 1
                if status == "review" and now - timedelta(hours=24) <= updated <= now:
                    reviews.append((updated, key))
                if reason or (task["human"] and status != "review"):
                    needs.append((not reason, RANK.get(task["priority"], 5), -updated.timestamp(),
                                  key, reason or "human"))
                    if view is not None:
                        view["cards"][key]["need"] = reason or "human"

        # Replay in board order even when cards have moved. Retries of a correction
        # keep the same occurrence ID; closing a proposal starts a fresh window.
        lessons = defaultdict(dict)
        seen = set()
        for _, key, line in sorted(events, key=lambda event: event[0]):
            if (match := CLOSED.fullmatch(line)):
                lessons.pop(match[1], None)
            else:
                name, occurrence = LESSON.fullmatch(line).groups()
                identity = (key, name, occurrence)
                if identity not in seen:
                    lessons[name][identity] = key
                    seen.add(identity)
        for name, occurrences in lessons.items():
            if len(occurrences) >= 2:
                keys = list(occurrences.values())
                suggestions.append(f"{slug}: {name} ×{len(keys)} ({', '.join(dict.fromkeys(keys[-2:]))})")

    if project is not None and not found:
        raise ValueError("unknown or archived project")
    if view is not None:
        view["inbox"] = [{"task": key, "action": reason} for *_, key, reason in sorted(needs)]
        view["inbox"].extend({"task": key, "action": "review"}
                             for _, key in sorted(reviews, reverse=True))
    lines = [f"MEGAI · {now:%Y-%m-%d %H:%M %Z} · {project or 'Brokan'}",
             f"Jarayonda: {doing} · 24 soatda yangilangan review: {len(reviews)}",
             f"Sizdan qaror/ish: {len(needs)} · Qoida takliflari: {len(suggestions)}"]
    if reviews:
        lines.append("Review: " + ", ".join(key for _, key in sorted(reviews, reverse=True)[:None if details else 4]))
    for _, _, _, key, reason in sorted(needs)[:None if details else 3]:
        lines.append(f"→ {key} · {reason}" + (f" · {titles[key]}" if details else ""))
    lines.extend("Taklif: " + s for s in sorted(suggestions)[:None if details else 1])
    return "\n".join(lines) + "\n"


def save(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        try:
            f.write(text)
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def refresh(report, now, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    save(directory / "latest.txt", report)
    morning = directory / "morning.txt"
    if not 9 <= now.hour < 12:
        return
    # Lock a stable inode, not the atomically replaced snapshot.
    with (directory / ".morning.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if morning.exists() and morning.read_text(encoding="utf-8").startswith(f"MEGAI · {now:%Y-%m-%d} "):
            return
        save(morning, report)
    # Keep card data off the lock screen. No interpolation into AppleScript.
    subprocess.run(["/usr/bin/osascript", "-e",
                    'display notification "Ertalabki xulosa tayyor: megai-team" with title "MEGAI"'],
                   timeout=10, check=True, stderr=subprocess.DEVNULL)


def discover(*, worker_host=False):
    """Inventory only. Never run a candidate, load a plugin or interpret a skill."""
    binaries = HOME / ".local/bin"
    commands = sorted(p.name for p in binaries.glob("*")
                      if re.fullmatch(r"megai-[a-z0-9-]{1,64}|brokan|worker|fleet", p.name)
                      and p.is_file() and os.access(p, os.X_OK))
    skills = sorted(p.parent.name for p in (HOME / ".pi/agent/skills").glob("*/SKILL.md")
                    if re.fullmatch(SLUG, p.parent.name) and p.is_file())
    indexed = not worker_host and (STATE / FLOW_FILE).is_file()
    return {"commands": commands, "pi_skills": skills, "operations": {
        "refresh": {"argv": ["--refresh"], "available": not worker_host and "brokan" in commands},
        "inbox": {"argv": ["--inbox"], "available": indexed},
        "inbox.triage": {"argv": ["--inbox", "--counts", "--ready"], "available": indexed},
        "trace": {"argv": ["--trace", "PROJECT#ID"], "available": indexed},
        "trace.sessions": {"argv": ["--trace", "PROJECT#ID", "--sessions"],
                           "available": (worker_host or indexed) and "megai-task-metrics" in commands},
    }}


def read_flow(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(data, dict) and isinstance(data["cards"], dict) and isinstance(data["inbox"], list)
            and isinstance(data["projects"], list) and datetime.fromisoformat(data["observed_at"]).tzinfo):
        raise ValueError("flow")
    projects = set(data["projects"])
    if not all(re.fullmatch(SLUG, p) for p in projects):
        raise ValueError("project")
    needs = set()
    for key, card in data["cards"].items():
        if not TASK.fullmatch(key) or key.partition("#")[0] not in projects or set(card) != {"status", "need", "events"}:
            raise ValueError("card")
        history = card["events"]
        if not isinstance(history, list) or not 1 <= len(history) <= HISTORY:
            raise ValueError("history")
        for event in history:
            if (set(event) != {"at", "status", "need"} or event["status"] not in STATES
                    or event["need"] not in (*ACTIONS, None) or not datetime.fromisoformat(event["at"]).tzinfo):
                raise ValueError("event")
        if any(history[-1][field] != card[field] for field in ("status", "need")):
            raise ValueError("inconsistent history")
        if card["need"] is not None:
            if card["status"] not in ("todo", "doing", "review"):
                raise ValueError("inactive need")
            needs.add((key, card["need"]))
    reviews = set()
    for item in data["inbox"]:
        if set(item) != {"task", "action"}:
            raise ValueError("action")
        key, action = item["task"], item["action"]
        if action == "review":
            if key in reviews or data["cards"][key]["status"] != "review":
                raise ValueError("review")
            reviews.add(key)
        elif (key, action) in needs:
            needs.remove((key, action))
        else:
            raise ValueError("unexpected need")
    if needs:
        raise ValueError("missing need")
    return data


def publish_flow(view, now, directory):
    # One generation: readers cannot see a new inbox with an old timeline.
    path = directory / FLOW_FILE
    previous = read_flow(path)["cards"] if path.exists() else {}
    observed = now.isoformat()
    for key, card in view["cards"].items():
        old = previous.get(key)
        history = [] if old is None else old["events"]
        if old is None or (old["status"], old["need"]) != (card["status"], card["need"]):
            event = {"at": observed, "status": card["status"], "need": card["need"]}
            history = (history + [event])[-HISTORY:]
        card["events"] = history
    save(path, json.dumps({"observed_at": observed, **view}, separators=(",", ":")))


def refresh_board():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Serialize *before* the export: a slow earlier export must not undo a later clear.
    with (STATE / ".refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        projects = export_board()
        now = datetime.now().astimezone()
        view = {"cards": {}, "projects": []}
        report = summarize(projects, now, view=view)
        try:
            publish_flow(view, now, STATE)
        finally:
            # A damaged history must not suppress a valid brief or its notification.
            refresh(report, now, STATE)


def session_spans(key):
    # megai_task_metrics.TASK_RE cannot attribute all valid Brokan keys.
    if not METRICS_KEY.fullmatch(key):
        raise ValueError("unsupported metrics key")
    # Optional on-demand join. Do not persist or forward raw CLI output or tool names.
    result = subprocess.run(
        [HOME / ".local/bin/megai-task-metrics", "--task", key, "--since", "1d",
         "--json", "--no-brokan", "--strict-io", "--top", "0", "--jobs", "1"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=60,
    )
    data = json.loads(result.stdout)
    if not isinstance(data, dict) or not isinstance(data["sessions"], list):
        raise ValueError("sessions")
    spans = []
    for row in data["sessions"]:
        if not isinstance(row, dict) or not METRICS_KEY.fullmatch(row["task"]):
            raise ValueError("session")
        span = checked_span(row)
        if row["task"] == key:  # task-metrics also matches incidental mentions
            spans.append(span)
    return sorted(spans, key=lambda s: s["start"])


def joined_spans(key):
    from concurrent.futures import ThreadPoolExecutor

    # Only the validated key leaves the Mac. The remote command cannot query its old board.
    command = [HOME / ".local/bin/worker", "exec", "--", ".local/bin/megai-team",
               "--worker-v1", "--trace", key, "--sessions"]
    deadline = time.monotonic() + 90
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as proc, ThreadPoolExecutor(max_workers=1) as pool:
        # Join the reader before Popen closes its fd (closing can drop a pending kqueue event).
        try:
            remote = pool.submit(worker_spans, key, proc, deadline)
            local = session_spans(key)
            spans = remote.result()
            if proc.wait(timeout=deadline - time.monotonic()):
                raise subprocess.CalledProcessError(proc.returncode, command)
            return local, spans
        except BaseException:
            # Interrupt the SSH group before waiting on either its pipe or the reader.
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            raise


def worker_spans(key, proc, deadline):
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise subprocess.TimeoutExpired(proc.args, 90)
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            if len(output) + len(chunk) > 1024 * 1024:
                raise ValueError("oversized worker response")
            output.extend(chunk)
    data = json.loads(output)
    if (not isinstance(data, dict) or data["host"] != "worker" or data["task"] != key
            or not isinstance(data["sessions_1d"], list)):
        raise ValueError("worker response")
    return [checked_span(row) for row in data["sessions_1d"]]


def checked_span(row):
    if (not isinstance(row, dict) or row["source"] not in ("pi", "claude", "codex")
            or row["kind"] not in ("main", "subagent")):
        raise ValueError("session type")
    span = {"source": row["source"], "kind": row["kind"]}
    start, end = (datetime.strptime(row[f], "%Y-%m-%dT%H:%M:%SZ") for f in ("start", "end"))
    span.update(start=start.isoformat() + "Z", end=end.isoformat() + "Z")
    if end < start:
        raise ValueError("session interval")
    for field in ("wall_s", "tool_calls", "failed_tool_calls", "retries"):
        value = row[field]
        if type(value) is not int or value < 0:
            raise ValueError("session metric")
        span[field] = value
    # Timestamps are truncated while wall_s is rounded from sub-second times.
    if abs((end - start).total_seconds() - span["wall_s"]) > 1:
        raise ValueError("session duration")
    return span


def inbox_view(items, counts, ready):
    if not counts and not ready:
        return {"inbox": items}
    result = {}
    if counts:
        totals = {}
        for item in items:
            group = totals.setdefault(item["task"].partition("#")[0], {})
            action = item["action"]
            group[action] = group.get(action, 0) + 1
        result["counts"] = totals
    if ready:
        blocked = {i["task"] for i in items if i["action"] != "review"}
        result["ready"] = [i["task"] for i in items
                           if i["action"] == "review" and i["task"] not in blocked]
    return result


def inspect_flow(args):
    if args.discover:
        return discover()
    data = read_flow(STATE / FLOW_FILE)
    result = {"observed_at": data["observed_at"]}
    if args.inbox:
        if args.project and args.project not in data["projects"]:
            raise ValueError("unknown project")
        items = [item for item in data["inbox"]
                 if not args.project or item["task"].startswith(args.project + "#")]
        result.update(inbox_view(items, args.counts, args.ready))
    else:
        result.update(task=args.trace, **data["cards"][args.trace])
        if args.sessions:
            if args.worker:
                if not METRICS_KEY.fullmatch(args.trace):
                    raise ValueError("unsupported metrics key")
                result["sessions_1d"], result["worker_sessions_1d"] = joined_spans(args.trace)
            else:
                result["sessions_1d"] = session_spans(args.trace)
    return result


def main(*, worker_host=False):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    if worker_host:
        parser.description = "Worker metrics only. Use the Mac for Brokan history and inbox."
        parser.add_argument("--worker-v1", action="store_true", help=argparse.SUPPRESS)
        parser.set_defaults(inbox=False, launch_agent=False, project=None, details=False, refresh=False)
    else:
        modes.add_argument("--inbox", action="store_true", help="cached decisions and recent reviews (JSON)")
        parser.add_argument("--counts", action="store_true", help="inbox counts by project and action")
        parser.add_argument("--ready", action="store_true", help="inbox review IDs without a pending need")
    modes.add_argument("--discover", action="store_true", help="local commands, Pi skills and operations (JSON)")
    modes.add_argument("--trace", metavar="PROJECT#ID",
                       help="worker metrics with --sessions" if worker_host else "cached task transitions (JSON)")
    parser.add_argument("--sessions", action="store_true", help="join primary agent sessions (1d) to --trace")
    if not worker_host:
        parser.add_argument("--worker", action="store_true", help="also join worker metrics with --trace --sessions")
        modes.add_argument("--launch-agent", action="store_true", help="print the macOS LaunchAgent plist")
        parser.add_argument("--project", help="active Brokan slug")
        parser.add_argument("--details", action="store_true", help="include all matching IDs and suggestions")
        modes.add_argument("--refresh", action="store_true", help="update private launchd snapshots")
    args = parser.parse_args()
    if worker_host and not (args.discover or (args.trace and args.sessions)):
        parser.error("use --discover or --trace PROJECT#ID --sessions; Brokan is on the Mac")
    if args.project is not None and not re.fullmatch(SLUG, args.project):
        parser.error("invalid project slug")
    if args.trace is not None and not TASK.fullmatch(args.trace):
        parser.error("invalid task key")
    if not worker_host and (args.counts or args.ready) and not args.inbox:
        parser.error("--counts and --ready require --inbox")
    if not worker_host and args.worker and not args.sessions:
        parser.error("--worker requires --trace and --sessions")
    if args.sessions and not args.trace:
        parser.error("--sessions requires --trace")
    if (args.details and args.inbox) or ((args.project or args.details) and (args.trace or args.discover)):
        parser.error("invalid query scope")
    if args.launch_agent:
        sys.stdout.buffer.write(plistlib.dumps(launch_agent()))
        return 0
    if args.refresh and (args.project is not None or args.details):
        parser.error("--refresh is only for the global summary")
    try:
        if worker_host:
            result = discover(worker_host=True) if args.discover else {
                "task": args.trace, "sessions_1d": session_spans(args.trace)}
            print(json.dumps({"host": "worker", **result}, indent=2))
        elif args.refresh:
            refresh_board()
        elif args.inbox or args.trace or args.discover:
            print(json.dumps(inspect_flow(args), indent=2))
        else:
            projects = export_board()
            print(summarize(projects, datetime.now().astimezone(), args.project, args.details), end="")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError,
            OverflowError, RecursionError) as exc:
        print(f"megai-team: {type(exc).__name__}; check scope, Mac snapshot, metrics, fleet or notification",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
