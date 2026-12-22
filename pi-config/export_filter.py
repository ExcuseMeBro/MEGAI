#!/usr/bin/env python3
"""The parts of export.sh that decide what may leave this Mac (tests/pi_config_export.py).

    export_filter.py pi     AGENT_DIR SNAPSHOT HOME      settings.json, mcp.json
    export_filter.py codex  CONFIG_TOML OUT HOME         config.toml without machine-local tables
    export_filter.py check  AGENT_DIR SNAPSHOT CODEX_DIR refuse a snapshot that holds a credential

A credential is recognised twice: by value (anything in the live auth files) and by key name
(`apiKey`, `*_TOKEN`, `Authorization` ...) with a literal value of any length. export.sh runs
`check` on a private copy and touches the repository only after it passes.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

SECRET_NAME = re.compile(
    r"TOKEN(?!S)|SECRET|PASSWORD|PASSWD|CREDENTIAL|(?:API|ACCESS|PRIVATE)[_-]?KEY|AUTHORIZATION|(?:^|[_-])KEY$", re.I)
LOOKUP = re.compile(r"(?:Bearer\s+)?(?:\$\{[A-Za-z_]\w*\}|\$[A-Za-z_]\w*)")
# A bare variable name is a reference only where the field holds one: Codex `env_key` and
# `*_env_var`, and Pi's models.json, which also runs `!command`. Elsewhere it is somebody's token.
VARIABLE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
NAMES_VARIABLE = re.compile(r"(?:^|_)env_(?:key|var)$")
# Machine or app state, not configuration: project paths, trusted hashes, app-bundled tools.
LOCAL_TABLES = (("projects",), ("hooks", "state"), ("marketplaces",), ("plugins",), ("desktop",),
                ("mcp_servers", "node_repl"), ("mcp_servers", "openbot_context7"))
PART = r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|[A-Za-z0-9_-]+)"""
HEADER = re.compile(rf"^\s*\[\[?\s*({PART}(?:\s*\.\s*{PART})*)\s*\]\]?\s*(?:#.*)?$")
STRING_VALUE = re.compile(rf"""({PART})(\s*=\s*)("(?:[^"\\]|\\.)*"|'[^']*')""")


def is_literal_secret(name, value, shortest=1, pi_models=False):
    if not (isinstance(value, str) and SECRET_NAME.search(str(name)) and len(value) >= shortest):
        return False
    if LOOKUP.fullmatch(value) or pi_models and value.startswith("!"):
        return False
    return not ((pi_models or NAMES_VARIABLE.search(str(name))) and VARIABLE.fullmatch(value))


def named_secrets(node, name="", **options):
    """(key, value) of every literal credential, found by key name anywhere in parsed config."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from named_secrets(value, key, **options)
    elif isinstance(node, list):
        for value in node:
            yield from named_secrets(value, name, **options)
    elif is_literal_secret(name, node, **options):
        yield name, node


def placeholder(name):
    return "${" + re.sub(r"\W", "_", name).upper() + "}"


def export_pi(agent, out, home):
    settings = json.loads((agent / "settings.json").read_text())
    settings.pop("deviceId", None)  # per-device ChatGPT login id
    (out / "agent/settings.json").write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    mcp = json.loads((agent / "mcp.json").read_text())
    for server in mcp.get("mcpServers", {}).values():
        for key in list(server.get("env") or {}):
            if re.search(r"TOKEN|KEY|SECRET|PASSWORD", key, re.I):
                server["env"][key] = "${" + key + "}"
        if server.get("command", "").endswith("/node"):
            server["command"] = "__NODE__"  # install.sh picks the node it installed or found
        for key in list(server.get("headers") or {}):
            if not str(server["headers"][key]).startswith("${"):
                server["headers"][key] = "${MCP_" + re.sub(r"\W", "_", key).upper() + "}"
    text = json.dumps(mcp, indent=2, ensure_ascii=False) + "\n"
    (out / "agent/mcp.json").write_text(text.replace(str(home), "__HOME__"))


def table_path(header):
    return tuple(part[1:-1] if part[0] in "\"'" else part for part in re.findall(PART, header))


def codex_text(text, home):
    def hide(match):
        name = match.group(1).strip("\"'")
        return (f'{match.group(1)}{match.group(2)}"{placeholder(name)}"'
                if is_literal_secret(name, match.group(3)[1:-1]) else match.group(0))

    lines, skip, at_root, open_brackets = [], False, True, 0
    for line in text.splitlines():
        if open_brackets > 0:  # the rest of a multi-line `notify = [`
            open_brackets += line.count("[") - line.count("]")
            continue
        header = HEADER.match(line)
        if header:
            path = table_path(header.group(1))
            skip, at_root = any(path[:len(table)] == table for table in LOCAL_TABLES), False
        if skip:
            continue
        if at_root and re.match(r"\s*notify\s*=", line):
            open_brackets = line.count("[") - line.count("]")
            continue
        if re.match(r"\s*command\s*=", line):
            line = re.sub(r"""(["'])[^"']*/bin/node\1""", '"__NODE__"', line)
        lines.append(STRING_VALUE.sub(hide, line).replace(str(home), "__HOME__"))
    result = "\n".join(lines).rstrip("\n") + "\n"

    # The line filter knows the usual spellings; the parser has the last word on the rest.
    data = tomllib.loads(result)
    left = sorted({name for name, _ in named_secrets(data)})
    for table in LOCAL_TABLES:
        node = data
        for part in table:
            node = node.get(part) if isinstance(node, dict) else None
        if node is not None:
            left.append(".".join(table))
    if left or "notify" in data:
        raise SystemExit("export: Codex config.toml still holds " + ", ".join(left or ["notify"])
                         + " in a form the filter does not know; write it as a plain table or `key = \"value\"`")
    return result


def parsed(path):
    return (tomllib.loads if path.suffix == ".toml" else json.loads)(path.read_text())


def live_values(agent, codex):
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif (isinstance(node, str) and len(node) >= 16 and " " not in node
              and not node.startswith(("http", "/", "${"))):
            found.add(node)

    for path in (*(agent / name for name in ("auth.json", "mcp-auth.json", "antigravity-accounts.json")),
                 codex / "auth.json"):
        if path.exists():
            walk(json.loads(path.read_text()))
    for path in (agent / "models.json", agent / "mcp.json", codex / "config.toml"):
        if path.exists():  # short values would match ordinary text; check() finds those by key name
            found.update(value.split()[-1] for _, value in named_secrets(parsed(path), shortest=12, pi_models=path.name == "models.json"))
    for server in json.loads((agent / "mcp.json").read_text()).get("mcpServers", {}).values():
        for value in (*(server.get("env") or {}).values(), *(server.get("headers") or {}).values()):
            if isinstance(value, str) and len(value) >= 12 and not value.startswith("${"):
                found.add(value)
    device = json.loads((agent / "settings.json").read_text()).get("deviceId")
    return found | ({device} if device else set())


def check(agent, out, codex):
    values = [value.encode() for value in live_values(agent, codex)]
    bad = {}
    for path in sorted(out.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        data = path.read_bytes()
        if any(value in data for value in values):
            bad[path] = "a live credential value"
    configs = [out / "agent" / name for name in ("settings.json", "mcp.json", "models.json", "factory.json")]
    configs += [*(out / "extras/config").rglob("*.json"), out / "codex/config.toml", out / "codex/hooks.json"]
    for path in configs:
        if not path.is_file():
            continue
        names = sorted({name for name, _ in named_secrets(parsed(path), pi_models=path.name == "models.json")})
        if names:
            bad.setdefault(path, "a literal value for " + ", ".join(names))
    if bad:
        raise SystemExit("refusing this snapshot: " + "; ".join(
            f"{path.relative_to(out)} ({why})" for path, why in bad.items())
            + ". Use ${VAR} or auth.json in the live file and export again.")
    print(f"leak check ok ({len(values)} live credential values checked)")


def main(argv):
    command, *paths = argv
    first, second, third = map(Path, paths)
    if command == "pi":
        export_pi(first, second, third)
    elif command == "codex":
        second.write_text(codex_text(first.read_text(), third))
    elif command == "check":
        check(first, second, third)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
