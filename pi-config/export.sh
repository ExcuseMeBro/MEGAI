#!/usr/bin/env bash
# Regenerate this snapshot from the live Pi setup on the source Mac:
#   ./export.sh            then commit and push (the branch keeps a single commit).
#
# Copies configuration only: no credentials, sessions, caches or installs. ui-taste's
# screenshot library (~460 MB) stays out; install.sh fetches it at the commit pinned in
# skills/ui-taste/.source. Secret-looking MCP
# env values become ${VAR} placeholders, home paths become __HOME__. The snapshot is built and
# checked in a private folder: on any failure the repository stays as it was.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
A="${PI_AGENT_DIR:-$HOME/.pi/agent}"
cd "$HERE"

# The fleet switch ships only as a verified pair (megai#1665): copy the live pair and its test
# into a private dir, test those copies, and export exactly them; check before anything in the
# snapshot is deleted.
fleet_stage=$(mktemp -d); OUT=$(mktemp -d); trap 'rm -rf "$fleet_stage" "$OUT"' EXIT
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
cd "$OUT"
mkdir -p agent/npm extras

# skills/ego-browser is a link into the ego lite app; install.sh links it where the app exists.
(cd "$A" && rsync -a --exclude node_modules --exclude .DS_Store --exclude __pycache__ \
	--exclude /skills/ui-taste/library/screens --exclude /skills/ego-browser \
	AGENTS.md APPEND_SYSTEM.md models.json defaults extensions prompts rules skills local-packages "$OUT/agent/")
# The model router is off on every host, but root CHECKS.md still tests its source: keep it.
ROUTER=agent/extensions/megai-model-router
[ ! -d "$HERE/$ROUTER" ] || [ -d "$ROUTER" ] || cp -R "$HERE/$ROUTER" "$ROUTER"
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

# export_filter.py holds the rules for what may leave this Mac (tests/pi_config_export.py).
python3 -I "$HERE/export_filter.py" pi "$A" "$OUT" "$HOME"

# Codex CLI config: config.toml, global AGENTS.md and the keep-going Stop hook. Never auth,
# sessions, sqlite state or backups. Secret-looking values become ${VAR} placeholders that
# install.sh fills from the environment.
C="${CODEX_HOME:-$HOME/.codex}"
if [ -f "$C/config.toml" ]; then
	mkdir -p codex/hooks
	cp "$C/AGENTS.md" codex/AGENTS.md
	[ -f "$C/hooks.json" ] && cp "$C/hooks.json" codex/hooks.json
	[ -d "$C/hooks" ] && cp "$C"/hooks/*.mjs codex/hooks/
	python3 -I "$HERE/export_filter.py" codex "$C/config.toml" "$OUT/codex/config.toml" "$HOME"
fi

# Versions the installer reproduces.
pibolt=$(sed -n 's/^Pi-Bolt \([0-9.]*\) .*/\1/p' "$HOME/.pi-bolt/pi-bolt-darwin-arm64/pi-bolt.txt")
pi_version=$(cat "$A/install/current-version")
brokan_rev=$(sed -n 's/^BROKAN_REV=//p' "$HERE/versions.env" 2>/dev/null || true)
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

# Leak check: no credential value from the live machine and no literal secret may be in the snapshot.
python3 -I "$HERE/export_filter.py" check "$A" "$OUT" "$C"
cd "$HERE"
rm -rf agent extras codex
for part in agent extras codex versions.env; do [ ! -e "$OUT/$part" ] || mv "$OUT/$part" "$part"; done
# Once more over the whole folder: the scripts and notes written by hand live here too.
python3 -I export_filter.py check "$A" "$HERE" "$C" >/dev/null
echo "snapshot: $(find agent extras codex -type f 2>/dev/null | wc -l | tr -d ' ') files, $(du -sh agent | cut -f1)"
