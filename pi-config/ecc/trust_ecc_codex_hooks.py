#!/usr/bin/env python3
"""Trust the ECC native Codex plugin hooks at their current hash (same [hooks.state] form /hooks writes).

Only hooks whose sourcePath is inside ~/.codex/plugins/cache/ecc/ are touched.
--check lists them without writing.
"""
import json, os, re, select, subprocess, sys, time
try:
    import tomllib  # Python 3.11+; without it the edit is not validated, the regex path still works
except ModuleNotFoundError:
    tomllib = None
from pathlib import Path

CODEX = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
ECC_CACHE = str(CODEX / "plugins/cache/ecc") + "/"


def hooks_list():
    proc = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        def send(m):
            proc.stdin.write(json.dumps(m) + "\n"); proc.stdin.flush()

        def recv(want, timeout=30):
            end = time.time() + timeout
            while time.time() < end:
                if select.select([proc.stdout], [], [], 1)[0]:
                    line = proc.stdout.readline()
                    if not line:
                        return None
                    msg = json.loads(line)
                    if msg.get("id") == want:
                        return msg
            return None

        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ecc-trust", "version": "1"}}})
        recv(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(Path.home())]}})
        res = recv(2) or {}
        return [h for d in res.get("result", {}).get("data", []) for h in d.get("hooks", [])]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    check = "--check" in sys.argv
    hooks = hooks_list()
    ecc = [h for h in hooks if str(h.get("sourcePath", "")).startswith(ECC_CACHE)]
    if not ecc:
        sys.exit("no ECC hooks found in hooks/list (is ecc@ecc installed and enabled?)")
    path = CODEX / "config.toml"
    if not path.is_file():
        sys.exit(f"{path} not found; run Codex once (or set CODEX_HOME) first")
    text = path.read_text()
    changed = 0
    unresolved = []
    for h in ecc:
        print(f"{h.get('key')} {h.get('eventName', '')} trust={h.get('trustStatus')}")
        if h.get("trustStatus") in ("trusted", "rejected"):  # never overturn a /hooks rejection
            continue
        if not h.get("currentHash"):
            unresolved.append(h.get("key"))
            continue
        header = f'[hooks.state.{json.dumps(h["key"])}]'
        # Any spelling of this table (quote style, spacing, CRLF) is replaced in place; if it exists in a
        # form the pattern cannot find, stop rather than append a duplicate table.
        key_re = re.escape(h["key"])
        pat = re.compile(rf"""(?m)^[ \t]*\[[ \t]*hooks\.state\.(?:"{key_re}"|'{key_re}')[ \t]*\][ \t]*\r?\n(?:(?![ \t]*\[).*\r?\n?)*""")
        exists = bool(tomllib) and h["key"] in tomllib.loads(text).get("hooks", {}).get("state", {})
        if exists and not pat.search(text):
            sys.exit(f"{path} has a [hooks.state] table for {h['key']} in a form this script cannot edit; use /hooks")
        # Plugin hooks report "<definition hash>/<content hash>"; Codex stores them as two keys.
        cmd_hash, _, content_hash = h["currentHash"].partition("/")
        block = f'{header}\ntrusted_hash = {json.dumps(cmd_hash)}\n'
        if content_hash:
            block += f'trusted_content_hash = {json.dumps(content_hash)}\n'
        text = pat.sub(block + "\n", text) if pat.search(text) else text.rstrip("\n") + "\n\n" + block
        changed += 1
    if changed and not check and tomllib:
        try:
            state = tomllib.loads(text).get("hooks", {}).get("state", {})
        except tomllib.TOMLDecodeError as exc:
            sys.exit(f"edited {path} would not parse ({exc}); left unchanged, use /hooks")
        if any(h.get("currentHash") and h["key"] not in state for h in ecc if h.get("trustStatus") not in ("trusted", "rejected")):
            sys.exit(f"edited {path} lost a trust entry; left unchanged, use /hooks")
    if changed and not check:
        tmp = path.with_suffix(".toml.ecc-tmp")
        tmp.write_text(text)
        tmp.chmod(0o600)
        tmp.replace(path)
    print(f"{changed} hook(s) {'to trust' if check else 'trusted'}")
    if unresolved:
        sys.exit(f"no hash reported for {', '.join(unresolved)}; trust it in Codex with /hooks")


if __name__ == "__main__":
    main()
