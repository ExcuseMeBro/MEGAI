#!/usr/bin/env python3
"""Leave out the MCP servers whose program this Mac does not have.

    restore_mcp.py PI_MCP_JSON CODEX_CONFIG_TOML      (a missing file is skipped)

The snapshot names every server of the source Mac, but install.sh does not install all of their
programs, and a step can be skipped or fail; such a server would fail in every session. A program
found elsewhere on PATH is used from there. URL servers stay. Prints one line per server left out.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

# server: (program on PATH, how to get it); every other server is looked up by its own command
KNOWN = {
    "firecrawl": ("firecrawl-local", "`cargo install firecrawl-local`"),
    "argent": ("argent", "`npm install -g @swmansion/argent`"),
}


def missing_scripts(args):
    return [arg for arg in args if arg.startswith("/") and arg.endswith((".js", ".mjs")) and not Path(arg).is_file()]


def resolve(name, command, args):
    """(command, args) that can run here, or None."""
    lost = missing_scripts(args)
    if shutil.which(command) and not lost:
        return command, args
    program = KNOWN[name][0] if name in KNOWN else None if lost else os.path.basename(command)
    found = shutil.which(program) if program else None
    return (found, [arg for arg in args if arg not in lost]) if found else None


def restore_pi(path):
    data = json.loads(path.read_text())
    servers = data.get("mcpServers", {})
    left_out = []
    for name, spec in list(servers.items()):
        if not spec.get("command"):
            continue
        runs = resolve(name, spec["command"], spec.get("args") or [])
        if runs:
            spec["command"] = runs[0]
            if "args" in spec:
                spec["args"] = runs[1]
        else:
            del servers[name]
            left_out.append(name)
    write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return left_out


def restore_codex(path):
    # macOS python3 (3.9) has no tomllib: read the plain tables the snapshot writes.
    text = path.read_text()
    left_out = []
    for name in re.findall(r"(?m)^\[mcp_servers\.([\w-]+)\]$", text):
        table = re.search(rf"(?m)^\[mcp_servers\.{name}\]\n(?:(?!\[).*\n?)*", text)
        command = re.search(r'(?m)^command = "([^"]*)"$', table.group(0))
        if not command:
            continue
        line = re.search(r"(?m)^args = \[(.*)\]$", table.group(0))
        args = re.findall(r'"([^"]*)"', line.group(1)) if line else []
        runs = resolve(name, command.group(1), args)
        if runs is None:
            text = re.sub(rf"(?m)^\[mcp_servers\.{name}(?:\.[^\]\n]*)?\]\n(?:(?!\[).*\n?)*", "", text)
            left_out.append(name)
        elif runs != (command.group(1), args):
            fixed = table.group(0).replace(command.group(0), f"command = {json.dumps(runs[0])}")
            if line:
                fixed = fixed.replace(line.group(0), f"args = {json.dumps(runs[1])}")
            text = text.replace(table.group(0), fixed)
    write(path, text)
    return left_out


def write(path, text):
    if path.read_text() == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.chmod(0o600)
    os.replace(tmp, path)


def main(argv):
    pi, codex = map(Path, argv)
    left_out = restore_pi(pi) if pi.is_file() else []
    left_out += restore_codex(codex) if codex.is_file() else []
    for name in dict.fromkeys(left_out):
        print(f"{name}: install {KNOWN[name][1] if name in KNOWN else 'its program'}, then run the restore again")


if __name__ == "__main__":
    main(sys.argv[1:])
