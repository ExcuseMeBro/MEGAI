#!/usr/bin/env python3
"""Tell the user that an agent finished a long turn or is waiting for them.

Measured cause (megai#1796): 41% of session wall time was the agent waiting for the user,
who did not know the work had ended. This posts a desktop notification (macOS
Notification Center, `notify-send` on Linux) and, when a bot token is configured, a
Telegram message, so the answer comes in minutes instead of hours.

    megai-notify hook --agent claude --event start|stop|ask   # hook JSON on stdin
    megai-notify hook --agent codex --event start             # hook JSON on stdin
    megai-notify hook --agent codex --event stop '<json>'     # Codex `notify` payload
    megai-notify send --agent pi --seconds 900 --cwd DIR [--kind done|ask]
    megai-notify test                                         # send one now, print the result
    megai-notify last                                         # the last delivery

Settings, environment first, then `~/.config/megai/notify.env` (KEY=VALUE lines, mode 600):
    MEGAI_NOTIFY=0               turn everything off
    MEGAI_NOTIFY_MIN_SECONDS     shortest turn worth a "finished" message (default 180)
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   also send to Telegram

A hook never blocks or fails its agent: it returns at once (delivery runs detached),
prints nothing and always exits 0. Messages carry the agent, the project folder name and
the duration only: no prompt, no output, no path.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AGENTS = {"pi": "Pi", "claude": "Claude", "codex": "Codex"}
DEFAULT_MIN_SECONDS = 180
ASK_EVERY_SECONDS = 60      # at most one "needs you" message per session a minute
STALE_SECONDS = 14 * 86400  # start markers of sessions that never stopped
KEYS = ("MEGAI_NOTIFY", "MEGAI_NOTIFY_MIN_SECONDS", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")


def home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def settings(env=None) -> dict:
    env = os.environ if env is None else env
    out: dict = {}
    path = home() / ".config/megai/notify.env"
    try:
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.strip() in KEYS:
                out[key.strip()] = value.strip().strip("'\"")
    except (OSError, ValueError):  # unreadable or not UTF-8: run on the defaults
        pass
    out.update({k: env[k] for k in KEYS if env.get(k)})
    return out


def enabled(cfg: dict) -> bool:
    return str(cfg.get("MEGAI_NOTIFY", "1")).strip().lower() not in ("0", "off", "false", "no")


def min_seconds(cfg: dict) -> float:
    try:
        return max(0.0, float(cfg.get("MEGAI_NOTIFY_MIN_SECONDS", DEFAULT_MIN_SECONDS)))
    except ValueError:
        return float(DEFAULT_MIN_SECONDS)


def state_dir() -> Path:
    path = home() / ".cache/megai-notify"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def marker(agent: str, session: str, kind: str = "start") -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session)[:120] or "unknown"
    return state_dir() / f"{agent}-{safe}.{kind}"


def duration_text(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return f"{int(seconds)} s"
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def message(agent: str, kind: str, cwd: str | None, seconds: float | None) -> tuple[str, str]:
    name = AGENTS.get(agent, agent)
    title = f"{name} needs you" if kind == "ask" else f"{name} finished"
    parts = [Path(cwd).name] if cwd and Path(cwd).name else []
    if seconds is not None and kind != "ask":
        parts.append(duration_text(seconds))
    host = host_name()
    if host:
        parts.append(host)
    return title, " · ".join(parts)


def host_name() -> str:
    """Which machine speaks (Mac or worker); empty when the name is only an IP address."""
    name = platform.node()
    if sys.platform == "darwin":
        try:
            done = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                                  timeout=3, check=False)
            name = done.stdout.strip() or name
        except (OSError, subprocess.TimeoutExpired):
            pass
    name = name.split(".")[0]
    return "" if re.fullmatch(r"[0-9]*", name) else name


# ---------------------------------------------------------------- delivery

def desktop(title: str, body: str) -> str:
    """Post a local notification. Returns "sent", "unavailable" or "failed"."""
    if sys.platform == "darwin":
        osascript = shutil.which("osascript")
        if not osascript:
            return "unavailable"
        # Text travels as argv, never inside the script source.
        cmd = [osascript, "-e", "on run argv",
               "-e", 'display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"',
               "-e", "end run", title, body]
        env = None
    else:
        tool = shutil.which("notify-send")
        if not tool:
            return "unavailable"
        cmd = [tool, "-a", "megai", title, body]
        env = dict(os.environ)
        bus = Path(f"/run/user/{os.getuid()}/bus")
        if not env.get("DBUS_SESSION_BUS_ADDRESS") and bus.exists():  # ssh and tmux sessions
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    try:
        done = subprocess.run(cmd, env=env, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "failed"
    return "sent" if done.returncode == 0 else "failed"


def telegram(cfg: dict, title: str, body: str) -> str:
    """Returns "sent", "unconfigured" or "failed: <reason without the token>"."""
    token, chat = cfg.get("TELEGRAM_BOT_TOKEN"), cfg.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return "unconfigured"
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        return "failed: TELEGRAM_BOT_TOKEN has an unexpected shape"
    data = urllib.parse.urlencode({"chat_id": chat, "text": f"{title}\n{body}".strip()}).encode()
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    try:
        with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310 (fixed https host)
            return "sent" if response.status == 200 else f"failed: HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return f"failed: HTTP {exc.code}"
    except (OSError, ValueError) as exc:  # the URL holds the token: report the class only
        # A Python without a CA store (python.org builds before "Install Certificates") cannot
        # verify any server; curl uses the system trust store. Never turn verification off.
        if isinstance(exc, ssl.SSLCertVerificationError) or isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
            via_curl = curl_post(token, data)
            if via_curl is not None:
                return via_curl
        return f"failed: {type(exc).__name__}"


def curl_post(token: str, data: bytes) -> str | None:
    """POST through curl with the URL (which holds the token) on stdin, never in argv."""
    curl = shutil.which("curl")
    if not curl:
        return None
    config = f'url = "https://api.telegram.org/bot{token}/sendMessage"\ndata = "{data.decode()}"\n'
    try:
        done = subprocess.run([curl, "-sS", "--max-time", "8", "-o", "/dev/null", "-w", "%{http_code}", "-K", "-"],
                              input=config, capture_output=True, text=True, timeout=12, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"failed: {type(exc).__name__}"
    code = done.stdout.strip()
    return "sent" if done.returncode == 0 and code == "200" else f"failed: curl HTTP {code or done.returncode}"


def deliver(agent: str, kind: str, cwd: str | None, seconds: float | None, cfg: dict) -> dict:
    title, body = message(agent, kind, cwd, seconds)
    result = {"at": int(time.time()), "title": title, "body": body,
              "desktop": desktop(title, body), "telegram": telegram(cfg, title, body)}
    try:  # the last delivery, for `megai-notify last` and for checking a new setup
        (state_dir() / "last.json").write_text(json.dumps(result, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return result


def deliver_detached(agent: str, kind: str, cwd: str | None, seconds: float | None) -> None:
    """Hooks have a few seconds: hand delivery to a child that outlives the hook."""
    cmd = [sys.executable, str(Path(__file__).resolve()), "send", "--agent", agent, "--kind", kind, "--force"]
    if cwd:
        cmd += ["--cwd", cwd]
    if seconds is not None:
        cmd += ["--seconds", str(int(seconds))]
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)


# ---------------------------------------------------------------- hooks

def sweep(now: float) -> None:
    for path in state_dir().iterdir():
        try:
            if now - path.stat().st_mtime > STALE_SECONDS:
                path.unlink()
        except OSError:
            pass


def asks(text) -> bool:
    """True when a reply ends by asking the user something: its last non-empty line, without
    markdown emphasis, ends with a question mark (a turn waiting for an answer, at any length)."""
    if not isinstance(text, str):
        return False
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return bool(lines) and lines[-1].rstrip("*_` ").endswith(("?", "\uff1f"))


def hook(agent: str, event: str, payload: dict, cfg: dict, now: float | None = None, send=deliver_detached) -> str:
    """Returns what happened ("started", "sent", "short", "off", ...) for tests."""
    if not enabled(cfg):
        return "off"
    now = time.time() if now is None else now
    session = str(payload.get("session_id") or payload.get("thread-id") or payload.get("thread_id") or "")
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    if not session:
        return "no-session"
    start = marker(agent, session)
    if event == "start":
        start.write_text(str(now))
        sweep(now)
        return "started"
    # Codex reports every turn as a stop; a turn that ends with a question waits for the user.
    if event == "ask" or (event == "stop" and asks(payload.get("last-assistant-message"))):
        last = marker(agent, session, "ask")
        try:
            if now - float(last.read_text()) < ASK_EVERY_SECONDS:
                return "rate-limited"
        except (OSError, ValueError):
            pass
        last.write_text(str(now))
        send(agent, "ask", cwd, None)
        return "sent"
    try:
        began = float(start.read_text())
    except (OSError, ValueError):
        return "no-start"
    # The start marker stays (the next prompt overwrites it) and `done` remembers the turn,
    # so a second stop of the same turn is not announced twice.
    elapsed = now - began
    if elapsed < min_seconds(cfg):
        return "short"
    done = marker(agent, session, "done")
    try:
        if float(done.read_text()) == began:
            return "already-sent"
    except (OSError, ValueError):
        pass
    done.write_text(str(began))
    send(agent, "done", cwd, elapsed)
    return "sent"


def read_payload(extra: list[str]) -> dict:
    raw = extra[-1] if extra else ("" if sys.stdin.isatty() else sys.stdin.read())
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="megai-notify", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    h = sub.add_parser("hook", help="agent hook entry point; always exits 0")
    h.add_argument("--agent", required=True, choices=sorted(AGENTS))
    h.add_argument("--event", required=True, choices=("start", "stop", "ask"))
    h.add_argument("payload", nargs="*", help="Codex notify passes its JSON as the last argument")
    s = sub.add_parser("send", help="send one notification")
    s.add_argument("--agent", required=True, choices=sorted(AGENTS))
    s.add_argument("--kind", default="done", choices=("done", "ask"))
    s.add_argument("--cwd")
    s.add_argument("--seconds", type=float)
    s.add_argument("--force", action="store_true", help="skip the shortest-turn threshold")
    sub.add_parser("test", help="send a test notification and print where it went")
    sub.add_parser("last", help="print the last delivery (time, text, where it went)")
    args = parser.parse_args(argv)

    if args.command == "hook":
        try:
            hook(args.agent, args.event, read_payload(args.payload), settings())
        except Exception:  # noqa: BLE001 (a notification must never break the agent)
            pass
        return 0
    cfg = settings()
    if args.command == "last":
        try:
            print((state_dir() / "last.json").read_text().strip())
        except OSError:
            print("nothing sent yet")
        return 0
    if args.command == "test":
        if not enabled(cfg):
            print("off (MEGAI_NOTIFY=0)")
            return 0
        result = deliver("pi", "done", os.getcwd(), 0, cfg)
        print(f"desktop: {result['desktop']}\ntelegram: {result['telegram']}")
        return 0 if "sent" in (result["desktop"], result["telegram"]) else 1
    if not enabled(cfg):
        return 0
    if not args.force and args.kind == "done" and (args.seconds or 0) < min_seconds(cfg):
        return 0
    deliver(args.agent, args.kind, args.cwd, args.seconds, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
