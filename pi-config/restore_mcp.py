#!/usr/bin/env python3
"""Leave out the MCP servers whose program this Mac does not have.

    restore_mcp.py PI_MCP_JSON CODEX_CONFIG_TOML

install.sh does not install firecrawl-local or argent, so a new Mac would start with two servers
that fail on every session. When the program is found elsewhere on PATH, Pi's entry points there
and Codex gets it from Pi through megai-agent-sync. Prints one line per server left out.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

OPTIONAL = {
    "firecrawl": ("firecrawl-local", "cargo install firecrawl-local"),
    "argent": ("argent", "npm install -g @swmansion/argent"),
}


def runnable(spec):
    """The command exists, and so does the script it runs (`node /path/cli.js mcp`)."""
    scripts = [arg for arg in spec.get("args") or [] if arg.startswith("/") and arg.endswith((".js", ".mjs"))]
    return bool(shutil.which(spec.get("command") or "")) and all(Path(arg).is_file() for arg in scripts)


def restore_pi(path):
    data = json.loads(path.read_text())
    servers = data.get("mcpServers", {})
    missing = []
    for name, (program, _) in OPTIONAL.items():
        if name not in servers or runnable(servers[name]):
            continue
        found = shutil.which(program)
        if found:
            servers[name]["command"] = found
        else:
            del servers[name]
            missing.append(name)
    write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return missing


def restore_codex(path):
    # macOS python3 (3.9) has no tomllib: read the two plain tables the snapshot writes.
    text = path.read_text()
    for name in OPTIONAL:
        table = re.search(rf"(?m)^\[mcp_servers\.{name}\]\n((?:(?!\[).*\n?)*)", text)
        if not table:
            continue
        command = re.search(r'(?m)^command = "([^"]*)"', table.group(1))
        args = re.search(r"(?m)^args = \[(.*)\]", table.group(1))
        spec = {"command": command and command.group(1), "args": re.findall(r'"([^"]*)"', args.group(1)) if args else []}
        if not runnable(spec):
            text = re.sub(rf"(?m)^\[mcp_servers\.{name}(?:\.[^\]\n]*)?\]\n(?:(?!\[).*\n?)*", "", text)
    write(path, text)


def write(path, text):
    if path.read_text() == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.chmod(0o600)
    os.replace(tmp, path)


def main(argv):
    pi, codex = map(Path, argv)
    missing = restore_pi(pi) if pi.is_file() else []
    if codex.is_file():
        restore_codex(codex)
    for name in missing:
        print(f"{name}: install it with `{OPTIONAL[name][1]}`, then run the restore again")


if __name__ == "__main__":
    main(sys.argv[1:])
