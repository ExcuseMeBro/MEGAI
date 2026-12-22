#!/usr/bin/env python3
"""Install megai-agent-sync and its hook, then optionally run the sync.

    python3 scripts/install_agent_sync.py          # install only
    python3 scripts/install_agent_sync.py --sync   # install, then run megai-agent-sync
    ... --sync --codex-home DIR | --no-codex       # passed on to megai-agent-sync

Installs `scripts/agent_sync.py` as `~/.local/bin/megai-agent-sync`,
`scripts/megai_notify.py` as `~/.local/bin/megai-notify` (the hooks the sync adds call it),
`scripts/agent-hooks/{test-guard,action-boundary,tgrep-guard}.mjs` into `~/.local/share/megai-agent-hooks/`,
`scripts/agent-hooks/no-coauthor.sh` into `~/.claude/hooks/`, and the push gate: `scripts/megai_ci.py` as
`~/.local/bin/megai-ci` with its `pre-push` shim, registered in the global Git config.
`scripts/agent-hooks/opencode-guard.js` goes to `~/.config/opencode/plugins/megai-guard.js`, where
OpenCode loads it without a config entry.
"""
import argparse
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
FILES = (
    (SCRIPTS / "agent_sync.py", ".local/bin/megai-agent-sync", True),
    (SCRIPTS / "megai_notify.py", ".local/bin/megai-notify", True),
    (SCRIPTS / "agent-hooks/test-guard.mjs", ".local/share/megai-agent-hooks/test-guard.mjs", False),
    (SCRIPTS / "agent-hooks/action-boundary.mjs", ".local/share/megai-agent-hooks/action-boundary.mjs", False),
    (SCRIPTS / "agent-hooks/tgrep-guard.mjs", ".local/share/megai-agent-hooks/tgrep-guard.mjs", False),
    (SCRIPTS / "agent-hooks/no-coauthor.sh", ".claude/hooks/no-coauthor.sh", True),
    (SCRIPTS / "megai_ci.py", ".local/bin/megai-ci", True),
    (SCRIPTS / "megai-ci-pre-push", ".local/share/megai-ci/pre-push", True),
    (SCRIPTS / "agent-hooks/opencode-guard.js", ".config/opencode/plugins/megai-guard.js", False),
)
GIT_HOOKS_SINCE = (2, 54)  # first Git that runs hooks named in its config


def install(home=None):
    home = Path(home or Path.home())
    changed = []
    for src, rel, executable in FILES:
        dst = home / rel
        data = src.read_bytes()
        if dst.is_file() and dst.read_bytes() == data:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".install.tmp")
        tmp.write_bytes(data)
        if executable:
            tmp.chmod(tmp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp, dst)
        changed.append(str(dst))
    return changed


def git(home, *args):
    env = {**os.environ, "HOME": str(home)}
    if home.resolve() != Path.home().resolve():  # another home must not reach this user's config
        env.pop("XDG_CONFIG_HOME", None)
        env.pop("GIT_CONFIG_GLOBAL", None)
    return subprocess.run(["git", *args], env=env, capture_output=True, text=True, check=False)


def register_push_gate(home=None):
    home = Path(home or Path.home())
    changed = []
    for key, value in (("hook.megai-ci.command", str(home / ".local/share/megai-ci/pre-push")),
                       ("hook.megai-ci.event", "pre-push")):
        if git(home, "config", "--global", "--get-all", key).stdout.splitlines() == [value]:
            continue
        done = git(home, "config", "--global", "--replace-all", key, value)
        if done.returncode:
            raise OSError(f"git config {key}: {done.stderr.strip()}")
        changed.append(f"git config {key}")
    found = re.search(r"(\d+)\.(\d+)", git(home, "--version").stdout)
    if not found or tuple(map(int, found.groups())) < GIT_HOOKS_SINCE:
        print("warn: this Git ignores hooks from its config; megai-ci does not gate pushes until Git 2.54+")
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("home", nargs="?", type=Path, default=Path.home())
    ap.add_argument("--sync", action="store_true", help="run megai-agent-sync afterwards")
    ap.add_argument("--codex-home")
    ap.add_argument("--no-codex", action="store_true")
    args = ap.parse_args(argv)
    home = args.home
    try:
        changed = install(home) + register_push_gate(home)
    except OSError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    for path in changed:
        print(f"updated {path}")
    if not changed:
        print("megai-agent-sync already installed")
    if args.sync:
        options = ["--no-codex"] if args.no_codex else ["--codex-home", args.codex_home] if args.codex_home else []
        return subprocess.run([sys.executable, str(home / ".local/bin/megai-agent-sync"), *options], check=False).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
