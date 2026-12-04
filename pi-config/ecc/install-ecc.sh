#!/usr/bin/env bash
# megai#1659: install ECC (https://github.com/affaan-m/ECC, MIT) on this host the way its README says,
# everything enabled:
#   - Claude Code: native plugin ecc@ecc (skills, agents, commands, plugin hooks, hook profile
#     "standard") plus every rule pack copied to ~/.claude/rules/ecc/ (plugins cannot ship rules).
#   - Codex: native plugin ecc@ecc and trust for its SessionStart hook (what /hooks would record).
#   - Pi: the ecc-pi-core package (138 skills, 24 prompts). The config step of install.sh restores it
#     to ~/.pi/agent/local-packages/ecc-pi-core-<version> and lists it in settings.json; this script
#     only checks that it is there.
# Safe to re-run: existing installs are kept, configs are backed up first.
#
#   bash install-ecc.sh [--receipt-dir NEW_DIR]
#
# To move to a new ECC release: change ECC_REF and ECC_VERSION, refresh agent/local-packages from the
# new pi/core, run `claude plugin marketplace update ecc && claude plugin update ecc@ecc` and
# `codex plugin marketplace upgrade ecc && codex plugin add ecc@ecc`, then run this script again.
set -euo pipefail

ECC_REPO=https://github.com/affaan-m/ECC.git
ECC_REF=4adeee6732a12d1540f49a4d50a38ce8c97f9a53
ECC_VERSION=2.2.3
HERE=$(cd "$(dirname "$0")" && pwd)
PI="$HOME/.pi/agent"
CL="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CX="${CODEX_HOME:-$HOME/.codex}"
SRC="$HOME/.cache/megai/ecc-src"
RECEIPT="$PI/local-change-receipts/ecc-1659-$(date +%Y%m%d-%H%M%S)"
if [ "${1:-}" = "--receipt-dir" ]; then RECEIPT="${2:?--receipt-dir needs a path}"; fi
die() { echo "install-ecc: $*" >&2; exit 1; }
say() { echo "install-ecc: $*"; }

# 0. Preflight
[ -e "$RECEIPT" ] && die "receipt dir $RECEIPT already exists"
command -v git >/dev/null || die "git missing"
command -v node >/dev/null || die "node missing (ECC needs Node.js 18+)"
node -e 'process.exit(+process.versions.node.split(".")[0] >= 18 ? 0 : 1)' || die "ECC needs Node.js 18+"
command -v python3 >/dev/null || die "python3 missing"

# 1. Backups of every config the plugin managers write
mkdir -p "$RECEIPT" && chmod 700 "$RECEIPT"
for f in "$CL/settings.json" "$CL/plugins/known_marketplaces.json" "$CL/plugins/installed_plugins.json" \
	"$CX/config.toml" "$CX/hooks.json" "$PI/settings.json"; do
	[ -f "$f" ] && cp -p "$f" "$RECEIPT/$(echo "${f#"$HOME"/}" | tr / _)"
done
# Plugin registries and caches the plugin managers rewrite (Codex keeps both under plugins/).
for d in "$CX/plugins" "$CL/plugins/marketplaces"; do
	[ -d "$d" ] && cp -Rp "$d" "$RECEIPT/$(echo "${d#"$HOME"/}" | tr / _)"
done
[ -d "$CL/rules/ecc" ] && cp -Rp "$CL/rules/ecc" "$RECEIPT/claude-rules-ecc"

# 2. Pinned source (rules come from here)
if [ -d "$SRC/.git" ]; then
	git -C "$SRC" fetch -q origin "$ECC_REF" 2>/dev/null || git -C "$SRC" fetch -q origin
else
	mkdir -p "$(dirname "$SRC")"
	git clone -q "$ECC_REPO" "$SRC"
fi
git -C "$SRC" -c advice.detachedHead=false checkout -q --force "$ECC_REF"
[ "$(git -C "$SRC" rev-parse HEAD)" = "$ECC_REF" ] || die "could not check out $ECC_REF"

# 3. Claude Code
if command -v claude >/dev/null; then
	if ! claude plugin list 2>/dev/null | grep -q 'ecc@ecc'; then
		claude plugin marketplace add affaan-m/ECC
		claude plugin install ecc@ecc --scope user
	fi
	printf '{"hooks_enabled":"true","hook_profile":"standard"}' | claude plugin configure ecc@ecc --values-stdin >/dev/null
	# Read back what Claude Code stored: plugin enabled, pinned version installed, hooks on, profile standard.
	python3 -I - "$CL" "$ECC_VERSION" <<'PY' || die "Claude Code ecc@ecc state check failed (see above)"
import json, sys
from pathlib import Path
cl, want = Path(sys.argv[1]), sys.argv[2]
s = json.loads((cl / "settings.json").read_text())
opts = s.get("pluginConfigs", {}).get("ecc@ecc", {}).get("options", {})
inst = json.loads((cl / "plugins/installed_plugins.json").read_text())
vers = {e.get("version") for e in inst.get("plugins", {}).get("ecc@ecc", [])}
errs = []
if s.get("enabledPlugins", {}).get("ecc@ecc") is not True: errs.append("plugin not enabled")
if vers != {want}: errs.append(f"installed version {sorted(map(str, vers))} != {want}")
if opts.get("hooks_enabled") not in (True, "true"): errs.append(f"hooks_enabled={opts.get('hooks_enabled')!r}")
if opts.get("hook_profile") != "standard": errs.append(f"hook_profile={opts.get('hook_profile')!r}")
if errs: sys.exit("ecc@ecc: " + "; ".join(errs))
PY
	# Rules: every pack, directory structure kept (language packs are path-scoped by frontmatter).
	tmp="$CL/rules/.ecc-new"
	rm -rf "$tmp" && mkdir -p "$tmp"
	cp -R "$SRC/rules/." "$tmp/"
	diff -r "$SRC/rules" "$tmp" >/dev/null || die "rule copy differs from source"
	rm -rf "$CL/rules/ecc" && mv "$tmp" "$CL/rules/ecc"
	say "Claude Code: ecc@ecc enabled (hooks on, profile standard), rules in $CL/rules/ecc"
else
	say "Claude Code CLI not found: skipped"
fi

# 4. Codex
if command -v codex >/dev/null; then
	codex_state() {
		codex plugin list --json | python3 -I -c '
import json, sys
want = sys.argv[1]
d = json.load(sys.stdin)
p = next((p for p in d.get("installed", []) if p.get("pluginId") == "ecc@ecc" and p.get("installed")), None)
if not p: sys.exit("absent")
if not p.get("enabled"): sys.exit("ecc@ecc is installed but disabled in Codex")
v = p.get("version")
if v != want: sys.exit(f"Codex ecc@ecc version {v} != {want}")' "$ECC_VERSION"
	}
	if ! codex_state >/dev/null 2>&1; then
		codex plugin marketplace add affaan-m/ECC >/dev/null
		codex plugin add ecc@ecc >/dev/null
	fi
	codex_state || die "Codex ecc@ecc state check failed (trust not recorded)"
	if [ ! -d "$SRC/node_modules" ]; then
		(cd "$SRC" && npm install --ignore-scripts --no-audit --no-fund --loglevel=error >/dev/null)
	fi
	(cd "$SRC" && node scripts/codex/check-plugin-cache.js >/dev/null) || die "Codex plugin cache check failed"
	# Codex migrates the plugin's commands into skills on its first session, which changes the hook's
	# content hash; let that happen before recording trust when a login is available.
	# python3 bounds it (macOS has no timeout(1)); a hang or failure only skips the warm-up.
	if ! CODEX_HOME="$CX" python3 -I "$HERE/trust_ecc_codex_hooks.py" --check 2>/dev/null | grep -q '^0 hook' &&
		codex login status >/dev/null 2>&1; then
		warm=$(mktemp -d)
		(cd "$warm" && python3 -I -c '
import subprocess, sys
try:
    subprocess.run(["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "Reply OK"], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
except subprocess.TimeoutExpired:
    sys.exit(1)') || say "Codex warm-up session did not finish; trust is recorded for the current hash"
		rmdir "$warm" 2>/dev/null || true
	fi
	CODEX_HOME="$CX" python3 -I "$HERE/trust_ecc_codex_hooks.py" >/dev/null ||
		die "could not trust the ECC Codex hook"
	CODEX_HOME="$CX" python3 -I "$HERE/trust_ecc_codex_hooks.py" --check | grep -q '^0 hook' ||
		die "ECC Codex hook still untrusted; run: python3 $HERE/trust_ecc_codex_hooks.py"
	say "Codex: ecc@ecc enabled, SessionStart hook trusted (re-run trust_ecc_codex_hooks.py after the first Codex session if /hooks shows it modified)"
else
	say "Codex CLI not found: skipped"
fi

# 5. Pi
if [ -f "$PI/local-packages/ecc-pi-core-$ECC_VERSION/package.json" ] &&
	python3 -I -c 'import json,sys; s=json.load(open(sys.argv[1])); sys.exit(0 if sys.argv[2] in s.get("packages", []) else 1)' \
		"$PI/settings.json" "local-packages/ecc-pi-core-$ECC_VERSION"; then
	say "Pi: ecc-pi-core $ECC_VERSION listed in settings.json"
else
	die "Pi: ecc-pi-core $ECC_VERSION missing; run install.sh's config step first"
fi
say "done (backups in $RECEIPT)"
