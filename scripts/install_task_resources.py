#!/usr/bin/env python3
"""Install the task-resource helper and megai-deliver, and sync the policy block to agent configs."""
import argparse
import os
import stat
import sys
import tempfile
from pathlib import Path

BEGIN = "<!-- megai:task-resources:begin -->"
END = "<!-- megai:task-resources:end -->"
HELPER = Path(__file__).with_name("task_resources.py")
DELIVER = Path(__file__).with_name("megai_deliver.py")
POLICY = Path(__file__).resolve().parents[1] / "docs/task-resources-policy.md"
TARGETS = (".pi/agent/AGENTS.md", ".claude/CLAUDE.md")
DEFAULT_CODEX = object()
RULE = "pi-config/agent/rules/task-resources.md"
REPO_TARGETS = Path(__file__).resolve().parents[1]


class Refused(RuntimeError):
    pass


def policy_block(policy_path=POLICY):
    text = Path(policy_path).read_text().strip()
    if not (text.startswith(BEGIN) and text.endswith(END)):
        raise Refused(f"{policy_path} must start with {BEGIN} and end with {END}")
    return text


def sync_block(target, block):
    """Replace (or append) the marked block; return True when bytes changed."""
    path = Path(target)
    original = path.read_text() if path.exists() else ""
    start = original.find(BEGIN)
    end = original.find(END)
    if start == -1 and end == -1:
        updated = original + ("" if original.endswith("\n") or not original else "\n") + block + "\n"
    elif start == -1 or end == -1 or end < start:
        raise Refused(f"Malformed {BEGIN}/{END} markers in {path}")
    else:
        updated = original[:start] + block + original[end + len(END):]
    if updated == original:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated)
    return True


def publish_executable(source, installed):
    """Atomically replace `installed` with an executable copy of `source`."""
    installed.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=installed.parent, delete=False) as staged:
        temp = Path(staged.name)
        try:
            staged.write(source.read_bytes())
            staged.close()
            mode = stat.S_IMODE(installed.stat().st_mode) if installed.exists() else 0o644
            temp.chmod(mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
            os.replace(temp, installed)
        finally:
            temp.unlink(missing_ok=True)


def install(home=None, repo=None, codex_home=DEFAULT_CODEX):
    """`codex_home` is the Codex folder, ~/.codex by default; None leaves Codex alone."""
    home = Path(home or Path.home())
    codex = home / ".codex" if codex_home is DEFAULT_CODEX else codex_home
    repo = Path(repo or REPO_TARGETS)
    block = policy_block(repo / "docs/task-resources-policy.md")
    installed = home / ".local/bin/megai-task-resources"
    publish_executable(HELPER, installed)
    changed = [str(installed)]
    deliver = home / ".local/bin/megai-deliver"
    if not deliver.is_file() or deliver.read_bytes() != DELIVER.read_bytes():
        publish_executable(DELIVER, deliver)
        changed.append(str(deliver))
    # The policy block points at this rule, so every install that writes the block ships it.
    rule = repo / RULE
    if not rule.is_file():
        raise Refused(f"{rule} is missing; the policy block refers to it")
    rule_target = home / ".pi/agent/rules/task-resources.md"
    if not rule_target.is_file() or rule_target.read_bytes() != rule.read_bytes():
        rule_target.parent.mkdir(parents=True, exist_ok=True)
        rule_target.write_bytes(rule.read_bytes())
        changed.append(str(rule_target))
    for target in (repo / "pi-defaults/AGENTS.md", *(home / name for name in TARGETS),
                   *([Path(codex) / "AGENTS.md"] if codex else [])):
        if sync_block(target, block):
            changed.append(str(target))
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", nargs="?")
    parser.add_argument("repo", nargs="?")
    codex = parser.add_mutually_exclusive_group()
    codex.add_argument("--codex-home", type=Path, default=DEFAULT_CODEX)
    codex.add_argument("--no-codex", dest="codex_home", action="store_const", const=None)
    args = parser.parse_args(argv)
    try:
        changed = install(args.home, args.repo, args.codex_home)
    except (Refused, OSError) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    for path in changed:
        print(f"updated {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
