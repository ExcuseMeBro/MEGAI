#!/usr/bin/env bash
# megai#1609: install crit (https://crit.md) for Pi, Claude Code and Codex on this host.
# Human review surface only: no plan hooks, no sharing, no agent_cmd. Safe to re-run.
# To move to a new crit release, change VERSION and sha256_for, then re-run to refresh the
# per-agent skills.
#
#   bash install-crit.sh [--receipt-dir NEW_DIR]
set -euo pipefail

VERSION=0.24.0
sha256_for() { # macOS ships bash 3.2: no associative arrays
	case "$1" in
	darwin-arm64) echo 5670f79f2f06c4e15b7c64dd11423357208917d4b25f18ba4c904a5c725b138a ;;
	darwin-amd64) echo 4213fa2d09a1771d35042e6c68796fd758694c9aacc92224010be53d9d577e2f ;;
	linux-amd64) echo f58dbcc865a0c310845faeb88bde11f8d90b5ca811ac7d9f5384c9e51e3b0499 ;;
	linux-arm64) echo abe4ce73ca9ced0603781429132ec82e5d1b40684254443f25f71299e5ed5b8f ;;
	esac
}
HERE=$(cd "$(dirname "$0")" && pwd)
PI="$HOME/.pi/agent"
BIN="$HOME/.local/bin"
CL="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CX="${CODEX_HOME:-$HOME/.codex}"
SKILLS="crit crit-cli crit-story"
RECEIPT="$PI/local-change-receipts/crit-1609-$(date +%Y%m%d-%H%M%S)"
if [ "${1:-}" = "--receipt-dir" ]; then RECEIPT="${2:?--receipt-dir needs a path}"; fi
die() { echo "install-crit: $*" >&2; exit 1; }
is_version() { # capture first: with pipefail an early-exiting grep could SIGPIPE the producer
	[ -x "$1" ] || return 1
	local v
	v=$("$1" --version 2>/dev/null || true)
	v=${v%%$'\n'*}
	echo "$v" | grep -Eq "^crit v?${VERSION//./\\.}( |$)"
}
sha() { (command -v sha256sum >/dev/null && sha256sum "$1" || shasum -a 256 "$1") | awk '{print $1}'; }
# Fingerprint of everything outside this script's own targets that crit could write to.
fingerprint() {
	set -- "$CL/settings.json" "$CL/plugins/installed_plugins.json" \
		"$CL/plugins/known_marketplaces.json" "$CX/config.toml" "$CX/hooks.json" \
		"$CX/plugins" "$HOME/.agents" "$HOME/.gemini" "$HOME/.crit.config.json" "$HOME/.config/crit" \
		"$PI/settings.json" "$PI/skills/crit" "$PI/skills/crit-cli" "$PI/skills/crit-story"
	for d in "$CL/skills" "$CX/skills" "$CL/commands"; do
		set -- "$@" "$d/crit" "$d/crit-cli" "$d/crit-story" "$d/crit.md"
	done
	for p in "$@"; do
		[ -e "$p" ] || { echo "absent $p"; continue; }
		find "$p" -type f -o -type l 2>/dev/null | LC_ALL=C sort | while read -r f; do
			if [ -L "$f" ]; then echo "link $f $(readlink "$f")"; else echo "file $f $(sha "$f")"; fi
		done
	done
}

# 0. Preflight: nothing on the host changes until all of this holds.
[ -e "$RECEIPT" ] && die "receipt dir $RECEIPT already exists"
[ -f "$HERE/megai-crit-findings" ] || die "megai-crit-findings must sit next to this script"
command -v python3 >/dev/null || die "python3 missing"
python3 -I - "$PI/settings.json" <<'PY' || die "$PI/settings.json is not a JSON object with a skills list"
import json, os, sys
p = sys.argv[1]
s = json.load(open(p)) if os.path.exists(p) else {}
assert isinstance(s, dict) and isinstance(s.get("skills", []), list)
PY
if [ -f "$HOME/.crit.config.json" ]; then
	python3 -I -c 'import json,sys; assert isinstance(json.load(open(sys.argv[1])), dict)' "$HOME/.crit.config.json" \
		|| die "~/.crit.config.json is not a JSON object"
fi
os=$(uname -s | tr 'A-Z' 'a-z'); arch=$(uname -m)
[ "$arch" = x86_64 ] && arch=amd64
[ "$arch" = aarch64 ] && arch=arm64
PLATFORM="$os-$arch"
CUR=$(command -v crit || true)
if [ -n "$CUR" ] && [ "$CUR" != "$BIN/crit" ] && ! is_version "$CUR"; then
	die "$CUR is $("$CUR" --version | head -1), not $VERSION; update VERSION/sha256_for here or remove that crit"
fi
# Agents call bare `crit`: unless a pinned crit already wins on PATH, ~/.local/bin must be on it.
if ! is_version "${CUR:-/nonexistent}"; then
	case ":$PATH:" in *":$BIN:"*) ;; *) die "$BIN is not on PATH; add it so agents find crit" ;; esac
fi

gen=$(mktemp -d)
trap 'rm -rf "$gen"' EXIT
if is_version "${CUR:-/nonexistent}"; then
	CRIT="$CUR"
	NEW_BIN=""
else
	[ -n "$(sha256_for "$PLATFORM")" ] || die "no pinned crit build for $PLATFORM"
	curl -fsSL -o "$gen/crit" "https://github.com/tomasz-tomczyk/crit/releases/download/v$VERSION/crit-$PLATFORM"
	[ "$(sha "$gen/crit")" = "$(sha256_for "$PLATFORM")" ] || die "checksum mismatch for crit-$PLATFORM"
	chmod 755 "$gen/crit"
	CRIT="$gen/crit"
	NEW_BIN="$gen/crit"
fi
is_version "$CRIT" || die "$CRIT is not $VERSION"

# 1. Receipt, before anything (crit included) can touch the real home.
mkdir -p "$RECEIPT" "$BIN"
chmod 700 "$RECEIPT"
backup() { if [ -e "$1" ] || [ -L "$1" ]; then cp -a "$1" "$RECEIPT/$(echo "${1#"$HOME"/}" | sed 's#/#__#g')"; fi; }
for p in "$PI/settings.json" "$HOME/.crit.config.json" "$CL/settings.json" "$CL/CLAUDE.md" "$CX/config.toml" \
	"$CX/hooks.json" "$CX/AGENTS.md" "$BIN/crit" "$BIN/megai-crit-findings"; do backup "$p"; done
for s in $SKILLS; do
	for d in "$PI/skills" "$CL/skills" "$CX/skills"; do backup "$d/$s"; done
done
cp "$0" "$HERE/megai-crit-findings" "$RECEIPT/"
if [ -f "$HERE/test_megai_crit_findings.py" ]; then cp "$HERE/test_megai_crit_findings.py" "$RECEIPT/"; fi

# Generate the per-agent skills with crit itself, in a throwaway repo and HOME, and prove the
# real home did not change. Each agent gets its own variant (Claude Code runs the blocking loop
# in the background, Pi and Codex in the foreground). Only skills: the Claude marketplace plugin
# and `crit install codex-plugin` add plan hooks that stop agents until a human approves.
before=$(fingerprint)
mkdir -p "$gen/home" "$gen/repo"
(cd "$gen/repo" && git init -q . && for a in pi claude-code codex; do
	HOME="$gen/home" XDG_CONFIG_HOME="$gen/home/.config" CODEX_HOME="$gen/home/.codex" \
		CLAUDE_CONFIG_DIR="$gen/home/.claude" CRIT_NO_UPDATE_CHECK=1 "$CRIT" install "$a" >/dev/null
done)
if [ "$before" != "$(fingerprint)" ]; then
	diff <(echo "$before") <(fingerprint) >"$RECEIPT/unexpected-home-changes.diff" || true
	die "crit install changed the real home (see $RECEIPT/unexpected-home-changes.diff); restore those paths from $RECEIPT"
fi
for s in $SKILLS; do
	for d in .pi/skills .claude/skills .agents/skills; do
		[ -f "$gen/repo/$d/$s/SKILL.md" ] || die "crit did not generate $d/$s"
	done
done

# 2. Binary (only when no pinned crit was already on PATH, e.g. from Homebrew).
if [ -n "$NEW_BIN" ]; then install -m 755 "$NEW_BIN" "$BIN/crit"; CRIT="$BIN/crit"; fi

# 3. Global config (~/.crit.config.json). An explicit empty share_targets disables sharing: no
#    review is uploaded to crit.md. A repo .crit.config.json cannot turn it back on.
python3 -I - "$HOME/.crit.config.json" <<'PY'
import json, os, sys
p = sys.argv[1]
c = json.load(open(p)) if os.path.exists(p) else {}
c.update({"host": "127.0.0.1", "share_url": "", "share_targets": [], "no_update_check": True, "agent_cmd": ""})
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(c, f, indent=2)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, p)
PY

# 4. Skills, then enable them in Pi (settings.json is an allow-list after "!**").
place() { # src-dir dst-dir
	for s in $SKILLS; do
		mkdir -p "$2"
		rm -rf "$2/$s.new"
		cp -R "$1/$s" "$2/$s.new"
		if [ -L "$2/$s" ]; then rm "$2/$s"; fi
		rm -rf "$2/$s"
		mv "$2/$s.new" "$2/$s"
	done
}
place "$gen/repo/.pi/skills" "$PI/skills"
place "$gen/repo/.claude/skills" "$CL/skills"
place "$gen/repo/.agents/skills" "$CX/skills"
mkdir -p "$PI"
python3 -I - "$PI/settings.json" $SKILLS <<'PY'
import json, os, sys
p, names = sys.argv[1], sys.argv[2:]
s = json.load(open(p)) if os.path.exists(p) else {}
lst = s.setdefault("skills", [])
for n in names:
    e = f"+skills/{n}/SKILL.md"
    if e not in lst:
        lst.append(e)
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(s, f, indent=2, ensure_ascii=False)
    f.write("\n")
os.replace(tmp, p)
PY

# 5. Bridge: megai-change-review findings -> crit inline comments.
install -m 755 "$HERE/megai-crit-findings" "$BIN/megai-crit-findings"

# 6. Mirror into Claude Code / Codex, then prove each agent still has its own variant and the
#    sync has nothing left to do.
if command -v megai-agent-sync >/dev/null; then
	megai-agent-sync >/dev/null
	sync_out=$(megai-agent-sync --check 2>/dev/null || true)
	echo "$sync_out" | grep -Eq '(^|[^0-9])0 change\(s\)' || die "megai-agent-sync --check still reports changes"
fi
for pair in ".claude/skills:$CL/skills" ".agents/skills:$CX/skills" ".pi/skills:$PI/skills"; do
	for s in $SKILLS; do
		diff -rq "$gen/repo/${pair%%:*}/$s" "${pair#*:}/$s" >/dev/null || die "${pair#*:}/$s is not crit's ${pair%%:*} variant"
	done
done

# 7. Smoke checks: bare `crit` resolves to the pinned build, sharing is refused before any upload.
is_version "$(command -v crit || echo /nonexistent)" || die "\`crit\` on PATH is not $VERSION"
#    The second case is a repo whose .crit.config.json tries to turn sharing back on (its target is
#    a closed loopback port, so even a failing check uploads nothing).
mkdir -p "$gen/smoke" && echo '# smoke' >"$gen/smoke/plan.md"
for hostile in no yes; do
	if [ $hostile = yes ]; then
		echo '{"share_url":"http://127.0.0.1:9","share_targets":[{"name":"repo","url":"http://127.0.0.1:9","default":true,"auth":{}}]}' \
			>"$gen/smoke/.crit.config.json"
	fi
	out=$(cd "$gen/smoke" && crit share -o "$gen/smoke/.crit" plan.md </dev/null 2>&1 || true)
	case "$out" in *"sharing is disabled"*) ;; *) die "crit share was not refused (repo config: $hostile): $out" ;; esac
done
echo "crit $VERSION ready ($CRIT); receipt $RECEIPT"
