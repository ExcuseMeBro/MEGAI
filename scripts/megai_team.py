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
import subprocess
import sys
import tempfile


HOME = Path.home()
STATE = HOME / ".pi/agent/state/team"
SLUG = r"[a-z0-9][a-z0-9_-]{0,63}"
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


def summarize(projects, now, project=None, details=False):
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
        events = []
        for task in board["tasks"]:
            if not isinstance(task["human"], bool) or not isinstance(task["comments"], list):
                raise ValueError("card schema")
            key = task["key"]
            if not re.fullmatch(re.escape(slug) + r"#[0-9]{1,15}", key):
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

            if status in ("todo", "doing", "review"):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launch-agent", action="store_true", help="print the macOS LaunchAgent plist")
    parser.add_argument("--project", help="active Brokan slug")
    parser.add_argument("--details", action="store_true", help="include all matching IDs and suggestions")
    parser.add_argument("--refresh", action="store_true", help="update private launchd snapshots")
    args = parser.parse_args()
    if args.project is not None and not re.fullmatch(SLUG, args.project):
        parser.error("invalid project slug")
    if args.launch_agent:
        sys.stdout.buffer.write(plistlib.dumps(launch_agent()))
        return 0
    if args.refresh and (args.project is not None or args.details):
        parser.error("--refresh is only for the global summary")
    try:
        projects = export_board()
        now = datetime.now().astimezone()
        report = summarize(projects, now, args.project, args.details)
        if args.refresh:
            refresh(report, now, STATE)
        else:
            print(report, end="")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError,
            OverflowError, RecursionError) as exc:
        print(f"megai-team: {type(exc).__name__}; check local Brokan, project or snapshot/notification",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
