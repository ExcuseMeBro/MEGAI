#!/usr/bin/env bash
# Regenerate this snapshot from the live Pi setup on the source Mac:
#   ./export.sh            then commit and push (the branch keeps a single commit).
#
# Copies configuration only: no credentials, sessions, caches or installs. ui-taste's
# screenshot library (~460 MB) stays out; install.sh fetches it at the commit pinned in
# skills/ui-taste/.source. Secret-looking MCP
# env values become ${VAR} placeholders, home paths become __HOME__, and the run fails if any
# credential value from the live auth files appears in the result.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
A="${PI_AGENT_DIR:-$HOME/.pi/agent}"
cd "$HERE"

# The fleet switch ships only as a verified pair (megai#1665): copy the live pair and its test
# into a private dir, test those copies, and export exactly them; check before anything in the
# snapshot is deleted.
fleet_stage=$(mktemp -d); KEEP=$(mktemp -d); trap 'rm -rf "$fleet_stage" "$KEEP"' EXIT
for f in "$HOME/.local/bin/fleet" "$HOME/.local/bin/worker" "$HOME/.local/share/fleet/fleet.test.sh"; do
	[ -f "$f" ] || { echo "export: $f is missing; the fleet pair cannot be exported (snapshot left as it was)" >&2; exit 1; }
	install -m 755 "$f" "$fleet_stage/"
done
FLEET_BIN="$fleet_stage/fleet" WORKER_BIN="$fleet_stage/worker" "$fleet_stage/fleet.test.sh" </dev/null >/dev/null 2>&1 ||
	{ echo "export: the installed fleet/worker pair fails fleet.test.sh; fix it and export again (snapshot left as it was)" >&2; exit 1; }

# Pi must reach billion-context one of two ways: in process (pi.inline, megai#1684) or through
# the one loopback daemon every agent shares (native.attachUrl, megai#2591). With neither, each
# nested pi starts its own proxy, which is slow; do not export that.
bc="$HOME/.config/billion-context/billion-context.json"
if [ -f "$bc" ]; then
	rc=0; python3 -I - "$bc" <<'PY' || rc=$?
import json, re, sys
try:
    cfg = json.load(open(sys.argv[1]))
except Exception as e:
    print(f"export: cannot read {sys.argv[1]}: {e} (snapshot left as it was)", file=sys.stderr); sys.exit(2)
pi = cfg.get("pi") if isinstance(cfg, dict) else None
native = cfg.get("native") if isinstance(cfg, dict) else None
url = str(native.get("attachUrl") or "") if isinstance(native, dict) else ""
shared = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):\d+/?", url)
sys.exit(0 if shared or isinstance(pi, dict) and pi.get("inline") is True else 1)
PY
	[ "$rc" = 0 ] || {
		[ "$rc" = 1 ] && echo "export: $bc needs \"pi\": {\"inline\": true} or a loopback \"native\": {\"attachUrl\": ...}; add one and export again (snapshot left as it was)" >&2
		exit 1
	}
fi
# The model router is off on every host, but root CHECKS.md still tests its source: keep it.
ROUTER=agent/extensions/megai-model-router
[ ! -d "$ROUTER" ] || cp -R "$ROUTER" "$KEEP/router"
rm -rf agent extras codex
mkdir -p agent/npm extras

# skills/ego-browser is a link into the ego lite app; install.sh links it where the app exists.
(cd "$A" && rsync -a --exclude node_modules --exclude .DS_Store --exclude __pycache__ \
	--exclude /skills/ui-taste/library/screens --exclude /skills/ego-browser \
	AGENTS.md APPEND_SYSTEM.md models.json defaults extensions prompts rules skills local-packages "$HERE/agent/")
[ ! -d "$KEEP/router" ] || [ -d "$ROUTER" ] || cp -R "$KEEP/router" "$ROUTER"
# Factory review gate settings (reviewer model, fail level); no secrets.
[ -f "$A/factory.json" ] && cp "$A/factory.json" agent/factory.json
cp "$A/npm/package.json" "$A/npm/package-lock.json" agent/npm/

for d in figma-console-mcp; do
	if [ -f "$HOME/.local/share/$d/package.json" ]; then
		mkdir -p "extras/$d"
		cp "$HOME/.local/share/$d/package.json" "$HOME/.local/share/$d/package-lock.json" "extras/$d/"
	fi
done

# Package config homes outside ~/.pi/agent that change Pi's behaviour.
# billion-context.json: one loopback daemon for Pi, Claude and Codex, plus acp_delegate limits.
for f in billion-context/billion-context.json; do
	if [ -f "$HOME/.config/$f" ]; then
		mkdir -p "extras/config/$(dirname "$f")"
		cp "$HOME/.config/$f" "extras/config/$f"
	fi
done

# Fleet switch (megai#1665): `fleet mac` (default) or `fleet mac+worker`. The mode file
# (~/.config/fleet/mode) stays per machine and is not exported. The pair and its test were
# verified at the top of this script.
mkdir -p extras/bin
cp "$fleet_stage/fleet" "$fleet_stage/worker" "$fleet_stage/fleet.test.sh" extras/bin/


python3 -I - "$A" "$HERE" "$HOME" <<'PY'
import json, sys, re, pathlib
src, out, home = map(pathlib.Path, sys.argv[1:4])
s = json.loads((src / "settings.json").read_text())
s.pop("deviceId", None)  # per-device ChatGPT login id
(out / "agent/settings.json").write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n")
m = json.loads((src / "mcp.json").read_text())
for srv in m.get("mcpServers", {}).values():
    for k in list(srv.get("env") or {}):
        if re.search(r"TOKEN|KEY|SECRET|PASSWORD", k, re.I):
            srv["env"][k] = "${" + k + "}"
    if srv.get("command", "").endswith("/node"):
        srv["command"] = "__NODE__"  # install.sh picks the node it installed or found
    for k in ("headers",):
        for h in list(srv.get(k) or {}):
            if not str(srv[k][h]).startswith("${"):
                srv[k][h] = "${MCP_" + re.sub(r"\W", "_", h).upper() + "}"
text = json.dumps(m, indent=2, ensure_ascii=False) + "\n"
(out / "agent/mcp.json").write_text(text.replace(str(home), "__HOME__"))
PY

# Codex CLI config: config.toml, global AGENTS.md and the keep-going Stop hook. Never auth,
# sessions, sqlite state or backups. Secret-looking values become ${VAR} placeholders that
# install.sh fills from the environment.
C="${CODEX_HOME:-$HOME/.codex}"
if [ -f "$C/config.toml" ]; then
	mkdir -p codex/hooks
	cp "$C/AGENTS.md" codex/AGENTS.md
	[ -f "$C/hooks.json" ] && cp "$C/hooks.json" codex/hooks.json
	[ -d "$C/hooks" ] && cp "$C"/hooks/*.mjs codex/hooks/
	python3 -I - "$C/config.toml" "$HERE/codex/config.toml" "$HOME" <<'PY'
import re, sys, pathlib
src, out, home = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
lines = []
# Machine or app state, not configuration: project paths, trusted hashes, app-bundled tools.
LOCAL = re.compile(r'\[+(?:projects|hooks\.state|marketplaces|plugins|desktop|mcp_servers\.(?:node_repl|openbot_context7))(?:[.\]])')
skip = False
for line in src.read_text().splitlines():
    if line.startswith("["):
        skip = bool(LOCAL.match(line))
    if skip or re.match(r"notify\s*=", line):
        continue
    m = re.match(r'^(\s*)([A-Za-z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Za-z0-9_]*)\s*=\s*"(.*)"\s*$', line, re.I)
    if m and not m.group(3).startswith("${"):
        line = '%s%s = "${%s}"' % (m.group(1), m.group(2), m.group(2).upper())
    line = re.sub(r'"[^"]*/bin/node"', '"__NODE__"', line) if re.match(r'^\s*command\s*=', line) else line
    lines.append(line.replace(home, "__HOME__"))
out.write_text("\n".join(lines) + "\n")
PY
fi

# Versions the installer reproduces.
pibolt=$(sed -n 's/^Pi-Bolt \([0-9.]*\) .*/\1/p' "$HOME/.pi-bolt/pi-bolt-darwin-arm64/pi-bolt.txt")
pi_version=$(cat "$A/install/current-version")
brokan_rev=$(sed -n 's/^BROKAN_REV=//p' versions.env 2>/dev/null || true)
if [ -d "$HOME/PROJECTS/brokan/.git" ] && command -v brokan >/dev/null; then
	r=$(git -C "$HOME/PROJECTS/brokan" rev-parse HEAD)
	git -C "$HOME/PROJECTS/brokan" branch -r --contains "$r" | grep -q . && brokan_rev=$r
fi
cat >versions.env <<EOF
PI_VERSION=$pi_version
PIBOLT_VERSION=bolt-v$pibolt
BROKAN_REPO=https://github.com/ExcuseMeBro/brokan
BROKAN_REV=$brokan_rev
EOF

# Leak check: no credential value from the live machine may appear in the snapshot.
python3 -I - "$A" "$HERE" <<'PY'
import json, sys, pathlib
a, out = map(pathlib.Path, sys.argv[1:3])
secrets = set()
def walk(o, key=""):
    if isinstance(o, dict):
        for k, v in o.items(): walk(v, k)
    elif isinstance(o, list):
        for v in o: walk(v, key)
    elif isinstance(o, str) and len(o) >= 16 and not o.startswith(("http", "/", "${")) and " " not in o:
        secrets.add(o)
for name in ("auth.json", "mcp-auth.json", "antigravity-accounts.json"):
    p = a / name
    if p.exists():
        walk(json.loads(p.read_text()))
import os, re
codex = pathlib.Path(os.environ.get("CODEX_HOME") or pathlib.Path.home() / ".codex")
if (codex / "auth.json").exists():
    walk(json.loads((codex / "auth.json").read_text()))
if (codex / "config.toml").exists():
    for v in re.findall(r'^\s*[A-Za-z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)[A-Za-z0-9_]*\s*=\s*"([^"]{12,})"', (codex / "config.toml").read_text(), re.M | re.I):
        if not v.startswith("${"): secrets.add(v)
m = json.loads((a / "mcp.json").read_text())
for srv in m.get("mcpServers", {}).values():
    for v in list((srv.get("env") or {}).values()) + list((srv.get("headers") or {}).values()):
        if isinstance(v, str) and len(v) >= 12 and not v.startswith("${"): secrets.add(v)
s = json.loads((a / "settings.json").read_text())
if s.get("deviceId"): secrets.add(s["deviceId"])
bad = []
for f in out.rglob("*"):
    if f.is_file() and ".git" not in f.parts:
        data = f.read_bytes()
        for sec in secrets:
            if sec.encode() in data:
                bad.append(str(f.relative_to(out)))
                break
if bad:
    sys.exit("refusing: live credential values found in " + ", ".join(sorted(set(bad))))
print(f"leak check ok ({len(secrets)} live credential values checked)")
PY
echo "snapshot: $(find agent extras codex -type f 2>/dev/null | wc -l | tr -d ' ') files, $(du -sh agent | cut -f1)"
