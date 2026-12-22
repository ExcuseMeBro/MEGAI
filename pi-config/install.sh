#!/usr/bin/env bash
# Restore this Pi setup on a Mac (Apple silicon) with one command:
#
#   curl -fsSL https://raw.githubusercontent.com/ExcuseMeBro/MEGAI/main/pi-config/install.sh | bash
#
# Installs, per user and without sudo:
# - Pi, Pi-Bolt and the npm-installed Pi packages;
# - the MCP servers (brokan, figma-console);
# - megai-task-resources, megai-deliver, megai-task-metrics, megai-context, megai-agent-sync and megai-ci;
# - this snapshot's config into ~/.pi/agent, and the Codex CLI config into ~/.codex.
# Logins are left to you; the list is printed at the end.
#
# Safe to run again: existing config files are backed up first. Credentials, sessions and
# trust decisions in ~/.pi/agent are never touched. Skip steps with PI_RESTORE_SKIP, a
# comma list of: pi,pibolt,config,codex,packages,mcp,brokan,uitaste,skillruntime,megai.
set -euo pipefail

REPO_URL="${PI_RESTORE_REPO:-https://github.com/ExcuseMeBro/MEGAI.git}"
BRANCH="${PI_RESTORE_BRANCH:-main}"

# Run from a checkout; when piped from curl, fetch one first (old pi snapshots keep install.sh at the root).
HERE=""
src="${BASH_SOURCE[0]:-}"
if [ -n "$src" ] && [ -f "$src" ]; then HERE=$(cd "$(dirname "$src")" && pwd); fi
if [ -z "$HERE" ] || [ ! -f "$HERE/versions.env" ] || [ ! -d "$HERE/agent" ]; then
	command -v git >/dev/null || { echo "git is missing: run 'xcode-select --install', then run this again" >&2; exit 1; }
	tmp=$(mktemp -d)
	git clone -q --depth 1 -b "$BRANCH" "$REPO_URL" "$tmp/src"
	[ -f "$tmp/src/pi-config/install.sh" ] && exec bash "$tmp/src/pi-config/install.sh" "$@"
	exec bash "$tmp/src/install.sh" "$@"
fi

# shellcheck source=/dev/null
. "$HERE/versions.env"
A="$HOME/.pi/agent"
BIN="$HOME/.local/bin"
SHARE="$HOME/.local/share"
LOG="$HOME/.pi/restore-$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$BIN" "$SHARE" "$A" "$(dirname "$LOG")"
export PATH="$BIN:$HOME/.cargo/bin:$PATH"

skip() { case ",${PI_RESTORE_SKIP:-}," in *",$1,"*) return 0 ;; esac; return 1; }
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '    \033[33m! %s\033[0m\n' "$*"; WARNINGS+=("$*"); }
die() { printf '\033[31mfailed: %s\033[0m (log: %s)\n' "$*" "$LOG" >&2; exit 1; }
WARNINGS=()
quiet() { "$@" >>"$LOG" 2>&1 || die "$* (see log)"; }
# fetch URL FILE: download an installer script before running it with stdin closed.
fetch() { curl --proto '=https' --tlsv1.2 -fsSL "$1" -o "$2" || die "download $1"; }
DL=$(mktemp -d)

[ "$(uname -s)" = Darwin ] || die "this snapshot is for macOS"
[ "$(uname -m)" = arm64 ] || warn "snapshot was made on Apple silicon; $(uname -m) is untested"
xcode-select -p >/dev/null 2>&1 || die "Xcode Command Line Tools are missing: run 'xcode-select --install', then run this again"
note "log: $LOG"

# ---------------------------------------------------------------- Node
# Pi's installer only installs Node when it can prompt in a terminal, so provide it here: the
# latest Node 22 from nodejs.org (checksum verified), where Pi's installer would put it.
node_ok() { command -v node >/dev/null && node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>22||(a===22&&b>=19)?0:1)' 2>/dev/null; }
BREW_BIN=/opt/homebrew/bin; [ -z "${PI_RESTORE_IGNORE_BREW:-}" ] || BREW_BIN=/nonexistent
for c in "$BREW_BIN" "$SHARE"/pi-node/*/bin; do [ -x "$c/node" ] && export PATH="$c:$PATH"; done
if ! node_ok; then
	step "Node.js 22 (nodejs.org)"
	base=https://nodejs.org/dist/latest-v22.x
	fetch "$base/SHASUMS256.txt" "$DL/SHASUMS256.txt"
	tarball=$(awk '/node-v22\.[0-9.]+-darwin-arm64\.tar\.gz$/ {print $2}' "$DL/SHASUMS256.txt")
	[ -n "$tarball" ] || die "no darwin-arm64 Node 22 build listed at $base"
	fetch "$base/$tarball" "$DL/$tarball"
	(cd "$DL" && grep " $tarball\$" SHASUMS256.txt | shasum -a 256 -c - >>"$LOG" 2>&1) || die "Node checksum mismatch"
	mkdir -p "$SHARE/pi-node"
	tar -xzf "$DL/$tarball" -C "$SHARE/pi-node"
	export PATH="$SHARE/pi-node/${tarball%.tar.gz}/bin:$PATH"
	node_ok || die "Node install"
	note "node $(node --version)"
fi

# ---------------------------------------------------------------- Pi and Pi-Bolt
if ! skip pi; then
	step "Pi (snapshot: $PI_VERSION)"
	if [ -x "$BIN/pi" ]; then
		note "already installed: $("$BIN/pi" --version 2>/dev/null | head -1)"
	else
		# Stdout is not a terminal here, so the installer does not offer to start pi.
		fetch https://pi.dev/install.sh "$DL/pi.sh"
		sh "$DL/pi.sh" >>"$LOG" 2>&1 </dev/null || die "Pi installer"
	fi
	v=$("$BIN/pi" --version 2>/dev/null | head -1 || true)
	[ "$v" = "$PI_VERSION" ] && note "pi $v" || warn "pi is $v, snapshot was made with $PI_VERSION (pi.dev installs the latest)"
fi

if ! skip pibolt; then
	step "Pi-Bolt ($PIBOLT_VERSION)"
	if [ -x "$BIN/pi-bolt" ] && "$BIN/pi-bolt" --version 2>/dev/null | grep -q "Pi-Bolt ${PIBOLT_VERSION#bolt-v},"; then
		note "already installed: $("$BIN/pi-bolt" --version)"
	else
		fetch https://pi-bolt.opensec.in/install.sh "$DL/pi-bolt.sh"
		PIBOLT_VERSION="$PIBOLT_VERSION" PIBOLT_YES=1 PIBOLT_EXTENSIONS=no sh "$DL/pi-bolt.sh" >>"$LOG" 2>&1 </dev/null ||
			die "Pi-Bolt installer"
		note "$("$BIN/pi-bolt" --version)"
	fi
fi

# Node for npm installs and the MCP servers: Pi's own, else whatever is on PATH.
NODE=""
for c in "$BREW_BIN/node" "$SHARE"/pi-node/*/bin/node "$(command -v node 2>/dev/null || true)"; do
	[ -n "$c" ] && [ -x "$c" ] && { NODE="$c"; break; }
done
[ -n "$NODE" ] || die "no node found (the Pi installer normally provides one)"
NPM="$(dirname "$NODE")/npm"
[ -x "$NPM" ] || NPM=$(command -v npm) || die "npm not found next to $NODE"
export PATH="$(dirname "$NODE"):$PATH"

# ---------------------------------------------------------------- config
if ! skip config; then
	step "Config into $A"
	backup="$A/backups/pre-restore-$(date +%Y%m%d-%H%M%S)"
	for f in settings.json mcp.json models.json factory.json AGENTS.md APPEND_SYSTEM.md defaults extensions prompts rules skills local-packages npm/package.json npm/package-lock.json; do
		if [ -e "$A/$f" ]; then
			mkdir -p "$backup/$(dirname "$f")"
			cp -R "$A/$f" "$backup/$f"
		fi
	done
	[ -d "$backup" ] && note "previous config backed up to $backup"
	# Replace the snapshot's directories as a whole so removed extensions/skills do not linger.
	# Keep ui-taste's downloaded screenshot library when the pinned upstream commit is unchanged.
	keep=""
	if [ -d "$A/skills/ui-taste/library/screens" ] && [ -f "$HERE/agent/skills/ui-taste/.source" ] &&
		[ "$(sed -n 's/^commit: //p' "$A/skills/ui-taste/.source" 2>/dev/null)" = "$(sed -n 's/^commit: //p' "$HERE/agent/skills/ui-taste/.source" 2>/dev/null)" ]; then
		keep=$(mktemp -d) && mv "$A/skills/ui-taste/library/screens" "$keep/screens"
	fi
	for d in defaults extensions prompts rules skills local-packages; do rm -rf "${A:?}/$d"; done
	(cd "$HERE/agent" && tar cf - .) | (cd "$A" && tar xf -)
	# The ego-browser skill belongs to the ego lite app: link it only where the app installed it.
	[ ! -d "$HOME/.local/share/ego/ego-skills" ] || ln -sfn "$HOME/.local/share/ego/ego-skills" "$A/skills/ego-browser"
	if [ -n "$keep" ]; then mv "$keep/screens" "$A/skills/ui-taste/library/screens" && rmdir "$keep"; fi
	# Retired (megai#1790): the ipython kernel and ECC are no longer part of this setup.
	rm -rf "$A/uh-kernel" "$A/local-packages/ecc-pi-core-"*
	python3 -I - "$A/mcp.json" "$HOME" "$NODE" <<'PY'
import sys, pathlib
p, home, node = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
p.write_text(p.read_text().replace("__HOME__", home).replace("__NODE__", node))
PY
	chmod 600 "$A/mcp.json"
	if [ -d "$HERE/extras/config" ]; then
		(cd "$HERE/extras/config" && find . -type f) | while read -r f; do
			f=${f#./}
			[ -e "$HOME/.config/$f" ] && { mkdir -p "$backup/.config/$(dirname "$f")"; cp "$HOME/.config/$f" "$backup/.config/$f"; }
			mkdir -p "$HOME/.config/$(dirname "$f")"
			cp "$HERE/extras/config/$f" "$HOME/.config/$f"
			note "~/.config/$f"
		done
	fi
	note "$(find "$HERE/agent" -type f | wc -l | tr -d ' ') files restored"
	# Fleet switch (megai#1665). A new machine starts in the default `mac` mode (no mode file).
	# `fleet` and the `worker` wrapper that enforces it are one unit: both are verified in a
	# staging dir (fake ssh, temp mode file) and replaced together, or neither is touched.
	if [ ! -f "$HERE/extras/bin/fleet" ] || [ ! -f "$HERE/extras/bin/worker" ]; then
		warn "this snapshot has no verified fleet/worker pair; the fleet rules in AGENTS.md are NOT enforced here until ~/.local/bin/worker has the fleet gate"
	else
		stage=$(mktemp -d)
		for f in fleet worker fleet.test.sh; do [ -f "$HERE/extras/bin/$f" ] && install -m 755 "$HERE/extras/bin/$f" "$stage/$f"; done
		if [ -d "$HOME/.local/bin/fleet" ] || [ -d "$HOME/.local/bin/worker" ]; then
			# A directory (or a link to one) would swallow the rename (mv moves into it).
			warn "fleet switch NOT installed: ~/.local/bin/fleet or worker is a directory; move it away and rerun"
		elif [ -x "$stage/fleet.test.sh" ] &&
			FLEET_BIN="$stage/fleet" WORKER_BIN="$stage/worker" "$stage/fleet.test.sh" </dev/null >>"$LOG" 2>&1; then
			mkdir -p "$HOME/.local/bin" "$HOME/.local/share/fleet"
			had=""
			for f in fleet worker; do
				# -L too: a (dangling) symlink is an entry to keep; -P copies the link itself.
				[ -e "$HOME/.local/bin/$f" ] || [ -L "$HOME/.local/bin/$f" ] || continue
				had="$had $f"; mkdir -p "$stage/orig"; cp -pP "$HOME/.local/bin/$f" "$stage/orig/$f"
				cmp -s "$HOME/.local/bin/$f" "$stage/$f" 2>/dev/null || { mkdir -p "$backup/.local/bin"; cp -pP "$HOME/.local/bin/$f" "$backup/.local/bin/$f"; }
			done
			# Copy both into a fresh private dir next to the targets (same filesystem), rename them
			# in (atomic per file), then check the final paths hold exactly the tested bytes; on
			# any failure put the previous state back so the pair never ends up mixed.
			if ! pub=$(mktemp -d "$HOME/.local/bin/.fleet-publish.XXXXXX"); then
				warn "fleet switch NOT installed: cannot write to ~/.local/bin; nothing was changed"
			elif cp "$stage/worker" "$pub/worker" && cp "$stage/fleet" "$pub/fleet" && chmod 755 "$pub/worker" "$pub/fleet" &&
				mv -f "$pub/worker" "$HOME/.local/bin/worker" && mv -f "$pub/fleet" "$HOME/.local/bin/fleet" &&
				[ -f "$HOME/.local/bin/worker" ] && [ ! -L "$HOME/.local/bin/worker" ] && cmp -s "$HOME/.local/bin/worker" "$stage/worker" &&
				[ -f "$HOME/.local/bin/fleet" ] && [ ! -L "$HOME/.local/bin/fleet" ] && cmp -s "$HOME/.local/bin/fleet" "$stage/fleet"; then
				rm -rf "$pub"
				install -m 755 "$stage/fleet.test.sh" "$HOME/.local/share/fleet/fleet.test.sh"
				note "~/.local/bin/fleet + worker gate verified (mode: $("$HOME/.local/bin/fleet" mode))"
			else
				rm -rf "${pub:-/nonexistent}"
				rb=ok
				for f in fleet worker; do
					case " $had " in
						*" $f "*) rm -f "$HOME/.local/bin/$f" && cp -pP "$stage/orig/$f" "$HOME/.local/bin/$f" || rb=failed ;;
						*) rm -f "$HOME/.local/bin/$f" || rb=failed ;;
					esac
				done
				if [ "$rb" = ok ]; then warn "fleet switch NOT installed: could not replace ~/.local/bin/fleet and worker; the previous state was restored"
				else warn "fleet switch NOT installed and rollback FAILED: check ~/.local/bin/fleet and worker by hand (originals in $backup/.local/bin)"; fi
			fi
		else
			warn "fleet switch NOT installed: the snapshot's fleet/worker pair failed fleet.test.sh (see $LOG); ~/.local/bin/fleet and worker were left as they were"
		fi
		rm -rf "$stage"
	fi
fi

# ---------------------------------------------------------------- Codex CLI config
# config.toml (model, xhigh reasoning, no approvals, full-access sandbox), the global
# AGENTS.md and the keep-going Stop hook. auth.json, sessions and state are never touched.
if ! skip codex && [ -f "$HERE/codex/config.toml" ]; then
	CX="${CODEX_HOME:-$HOME/.codex}"
	step "Codex CLI config into $CX"
	mkdir -p "$CX/hooks"
	cbackup="$CX/backups/pre-restore-$(date +%Y%m%d-%H%M%S)"
	for f in config.toml AGENTS.md hooks.json hooks; do
		if [ -e "$CX/$f" ]; then mkdir -p "$cbackup"; cp -R "$CX/$f" "$cbackup/$f"; fi
	done
	[ -d "$cbackup" ] && note "previous Codex config backed up to $cbackup"
	cp "$HERE/codex/AGENTS.md" "$CX/AGENTS.md"
	# hooks.json names ~/.codex; a custom CODEX_HOME runs its own copy of the hook.
	if [ -f "$HERE/codex/hooks.json" ]; then
		python3 -I - "$HERE/codex/hooks.json" "$CX" "$HOME/.codex" <<'PY'
import pathlib, sys
src, home, default = sys.argv[1:4]
text = pathlib.Path(src).read_text()
pathlib.Path(home, "hooks.json").write_text(text if home == default else text.replace("$HOME/.codex/", home + "/"))
PY
	fi
	cp "$HERE"/codex/hooks/*.mjs "$CX/hooks/" 2>/dev/null || true
	missing=$(python3 -I - "$HERE/codex/config.toml" "$CX/config.toml" "$HOME" "$NODE" <<'PY'
import os, re, sys, pathlib
src, dst, home, node = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4]
t = src.read_text().replace("__HOME__", home).replace("__NODE__", node)
missing = []
def fill(m):
    v = os.environ.get(m.group(1))
    if v is None:
        missing.append(m.group(1))
        return m.group(0)
    return v.replace("\\", "\\\\").replace('"', '\\"')
t = re.sub(r"\$\{([A-Z0-9_]+)\}", fill, t)
dst.write_text(t)
os.chmod(dst, 0o600)
print(" ".join(sorted(set(missing))))
PY
) || die "Codex config"
	[ -z "$missing" ] || warn "Codex config.toml still has placeholders for: $missing (export them and run with PI_RESTORE_SKIP=pi,pibolt,config,packages,mcp,brokan,megai, or edit $CX/config.toml)"
	command -v codex >/dev/null || warn "codex CLI is not installed; config is in place for when it is"
	note "config.toml, AGENTS.md, hooks restored"
fi

# ---------------------------------------------------------------- packages
if ! skip packages; then
	step "Pi packages (exact versions from package-lock.json)"
	# The same peer handling Pi uses for its managed npm installs (package-manager.ts).
	(cd "$A/npm" && quiet "$NPM" ci --omit=dev --legacy-peer-deps --no-audit --no-fund)
	note "$(cd "$A/npm" && "$NODE" -e 'const d=require("./package.json").dependencies;console.log(Object.keys(d).join(", "))')"
fi

if ! skip mcp; then
	step "MCP servers: figma-console"
	for d in figma-console-mcp; do
		[ -d "$HERE/extras/$d" ] || continue
		mkdir -p "$SHARE/$d"
		cp "$HERE/extras/$d/package.json" "$HERE/extras/$d/package-lock.json" "$SHARE/$d/"
		(cd "$SHARE/$d" && quiet "$NPM" ci --no-audit --no-fund)
		note "$d ok"
	done
fi

if ! skip brokan; then
	step "brokan (${BROKAN_REV:0:12})"
	if [ -x "$BIN/brokan" ]; then
		note "already installed: $("$BIN/brokan" --version)"
	else
		if ! command -v cargo >/dev/null; then
			note "installing Rust (rustup, per user)"
			fetch https://sh.rustup.rs "$DL/rustup.sh"
			sh "$DL/rustup.sh" -y --no-modify-path --profile minimal >>"$LOG" 2>&1 </dev/null || die "rustup"
			export PATH="$HOME/.cargo/bin:$PATH"
		fi
		note "building from source (a few minutes)"
		quiet cargo install --locked --git "$BROKAN_REPO" --rev "$BROKAN_REV" --root "$HOME/.local" brokan
		note "$("$BIN/brokan" --version)"
	fi
fi

# ---------------------------------------------------------------- ui-taste screenshots
# The snapshot carries the ui-taste skill without its ~460 MB screenshot library; fetch the
# library from upstream at the commit pinned in skills/ui-taste/.source, plus the Python
# packages and Chromium its scripts use (find_refs.py --sheet, shot.py).
UI_TASTE_REPO="https://github.com/rob1-alt/ui-taste.git"
if ! skip uitaste && [ -f "$A/skills/ui-taste/.source" ]; then
	step "ui-taste screenshot library"
	if [ -d "$A/skills/ui-taste/library/screens" ]; then
		note "already present"
	else
		rev=$(sed -n 's/^commit: //p' "$A/skills/ui-taste/.source")
		tmp=$(mktemp -d)
		if [[ "$rev" =~ ^[0-9a-f]{40}$ ]] &&
			git clone -q --filter=blob:none --no-checkout "$UI_TASTE_REPO" "$tmp/ui-taste" >>"$LOG" 2>&1 &&
			git -C "$tmp/ui-taste" sparse-checkout set skills/ui-taste/library/screens >>"$LOG" 2>&1 &&
			git -C "$tmp/ui-taste" checkout -q "$rev" >>"$LOG" 2>&1 &&
			[ -d "$tmp/ui-taste/skills/ui-taste/library/screens" ]; then
			mv "$tmp/ui-taste/skills/ui-taste/library/screens" "$A/skills/ui-taste/library/screens"
			note "$(find "$A/skills/ui-taste/library/screens" -type f | wc -l | tr -d ' ') screens at ${rev:0:7}"
		else
			warn "could not fetch the ui-taste screenshots; run install.sh again with network access"
		fi
		rm -rf "$tmp"
	fi
	if ! python3 -c 'import PIL, playwright' >/dev/null 2>&1; then
		if python3 -m pip install --user -q pillow==11.3.0 playwright==1.60.0 >>"$LOG" 2>&1 &&
			python3 -m playwright install chromium >>"$LOG" 2>&1; then
			note "pillow, playwright and Chromium for the ui-taste scripts"
		else
			warn "ui-taste scripts need: python3 -m pip install --user pillow==11.3.0 playwright==1.60.0 && python3 -m playwright install chromium"
		fi
	fi
fi

# ---------------------------------------------------------------- fix-layout-shift runtime
# The snapshot carries fix-layout-shift without node_modules; its SKILL.md runs scripts/shifts.cjs in place, so
# install the locked playwright-core there and Playwright's ffmpeg build (for the recorded videos).
FLS="$A/skills/fix-layout-shift/scripts"
if ! skip skillruntime && [ -f "$FLS/package-lock.json" ]; then
	step "fix-layout-shift runtime"
	if (cd "$FLS" && "$NPM" ci --omit=dev --no-audit --no-fund >>"$LOG" 2>&1 &&
		"$(dirname "$NODE")/npx" --no-install playwright-core install ffmpeg >>"$LOG" 2>&1); then
		note "playwright-core and ffmpeg in $FLS"
	else
		warn "fix-layout-shift needs: (cd $FLS && npm ci --omit=dev && npx playwright-core install ffmpeg)"
	fi
	[ -d "/Applications/Google Chrome.app" ] || warn "fix-layout-shift drives Google Chrome; install it from google.com/chrome"
	command -v ffmpeg >/dev/null || warn "fix-layout-shift compare needs a system ffmpeg on PATH: brew install ffmpeg"
fi

# ---------------------------------------------------------------- megai-blast (Go call graph for megai-change-review)
# review.mjs runs it offline and builds it on first use only from the local module cache, so fetch
# golang.org/x/tools once here and prebuild ~/.cache/megai/megai-blast-<hash> (hash as in review.mjs).
BLAST="$A/skills/megai-change-review/blast"
if ! skip skillruntime && [ -f "$BLAST/go.mod" ]; then
	step "megai-blast (Impact section of megai-change-review)"
	# Every failure here warns and moves on: the restore never stops for an optional review aid.
	hash=""
	if ! command -v go >/dev/null; then
		warn "megai-blast needs Go 1.26+ (brew install go); without it reviews say 'Impact: unavailable'"
	elif ! hash=$( (printf 'main.go\0' && cat "$BLAST/main.go" && printf 'go.mod\0' && cat "$BLAST/go.mod" &&
		printf 'go.sum\0' && cat "$BLAST/go.sum") | shasum -a 256 | cut -c1-16) || [ ${#hash} -ne 16 ]; then
		warn "megai-blast source incomplete in $BLAST; reviews say 'Impact: unavailable'"
	elif ! { mkdir -p "$HOME/.cache/megai" && chmod 700 "$HOME/.cache/megai"; } 2>>"$LOG"; then
		warn "cannot prepare ~/.cache/megai (owner or permissions); reviews say 'Impact: unavailable'"
	elif [ -x "$HOME/.cache/megai/megai-blast-$hash" ]; then
		note "already built"
	elif (cd "$BLAST" && GOFLAGS=-mod=readonly GOWORK=off GOTOOLCHAIN=local go mod download >>"$LOG" 2>&1 &&
		GOFLAGS=-mod=readonly GOWORK=off GOTOOLCHAIN=local go build -trimpath -o "$HOME/.cache/megai/megai-blast-$hash" . >>"$LOG" 2>&1 &&
		chmod 755 "$HOME/.cache/megai/megai-blast-$hash"); then
		note "built ~/.cache/megai/megai-blast-$hash"
	else
		warn "megai-blast did not build (Go 1.26+ needed; see log); reviews say 'Impact: unavailable'"
	fi
fi

# ---------------------------------------------------------------- MCP servers without a program
# Every server whose program is still missing after the steps above would fail in each session, so
# its entry is left out and named here. Pi and Codex are filtered on their own: either can be skipped.
pi_mcp="$A/mcp.json"; codex_config="${CODEX_HOME:-$HOME/.codex}/config.toml"
! skip config || pi_mcp=/nonexistent
! skip codex || codex_config=/nonexistent
left_out=$(PATH="$PATH:$BIN:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin" python3 -I "$HERE/restore_mcp.py" "$pi_mcp" "$codex_config") || die "MCP servers"
[ -z "$left_out" ] || while IFS= read -r line; do warn "MCP server left out, $line"; done <<<"$left_out"

# ---------------------------------------------------------------- megai-task-resources, megai-deliver
if ! skip megai; then
	step "megai-task-resources, megai-deliver, megai-task-metrics, megai-agent-sync, megai-ci"
	tmp=$(mktemp -d)
	# The tools of this same checkout; a config-only checkout takes them from the release branch.
	if { [ -f "$HERE/../scripts/install_agent_sync.py" ] && ln -s "$(cd "$HERE/.." && pwd)" "$tmp/megai"; } ||
		git clone -q --depth 1 -b main "$REPO_URL" "$tmp/megai" >>"$LOG" 2>&1; then
		# A skipped or relocated Codex home stays skipped or relocated in both installers.
		set -- --codex-home "${CODEX_HOME:-$HOME/.codex}"
		! skip codex || set -- --no-codex
		quiet python3 "$tmp/megai/scripts/install_task_resources.py" "$@" "$HOME" "$tmp/megai"
		note "installed $BIN/megai-task-resources and $BIN/megai-deliver"
		install -m 755 "$tmp/megai/scripts/megai_task_metrics.py" "$BIN/megai-task-metrics" 2>>"$LOG" &&
			note "installed $BIN/megai-task-metrics" || warn "could not install megai-task-metrics (see log)"
		install -m 755 "$tmp/megai/scripts/megai_context.py" "$BIN/megai-context" 2>>"$LOG" &&
			note "installed $BIN/megai-context" || warn "could not install megai-context (see log)"
		if [ -f "$tmp/megai/scripts/megai_notify.py" ]; then
			install -m 755 "$tmp/megai/scripts/megai_notify.py" "$BIN/megai-notify" 2>>"$LOG" &&
				note "installed $BIN/megai-notify (megai-agent-sync wires it into Claude Code and Codex)" ||
				warn "could not install megai-notify (see log)"
		fi
		# Rules, skills, MCP and guards for Claude Code and Codex, plus the megai-ci push gate.
		if python3 "$tmp/megai/scripts/install_agent_sync.py" --sync "$@" "$HOME" >>"$LOG" 2>&1; then
			note "synced the other agents from ~/.pi/agent ($*) and registered the megai-ci push gate"
		else
			warn "megai-agent-sync did not finish (see log); run it again with: megai-agent-sync"
		fi
	else
		warn "could not clone MEGAI; install megai-task-resources and megai-deliver later with scripts/install_task_resources.py, and megai-task-metrics with install -m 755 scripts/megai_task_metrics.py ~/.local/bin/megai-task-metrics"
	fi
	rm -rf "$tmp"
fi

# ---------------------------------------------------------------- check
step "Check"
if [ -x "$BIN/pi-bolt" ]; then
	"$BIN/pi-bolt" list >>"$LOG" 2>&1 && note "pi-bolt loads the restored settings" || warn "pi-bolt list failed (see log)"
fi
if ! grep -qs '.local/bin' "$HOME/.zshrc" "$HOME/.zprofile"; then
	printf '\n# Pi, Pi-Bolt, brokan, uv (added by the Pi config restore)\nexport PATH="$HOME/.local/bin:$PATH"\n' >>"$HOME/.zprofile"
	note "added ~/.local/bin to PATH in ~/.zprofile (open a new terminal)"
fi

cat <<EOF

Done. What is left is logging in:
  1. pi-bolt, then /login: choose OpenAI and sign in with ChatGPT.
  2. Antigravity accounts (pi-antigravity): sign in again from inside Pi.
  3. Figma MCP: put your token in the environment, e.g.
       echo 'export FIGMA_ACCESS_TOKEN=figd_...' >> ~/.zshrc
  4. MCP servers that use OAuth: /mcp inside Pi.
  5. brokan: run 'brokan service install' to keep the board running; set up board Sync
     in its Settings to bring your board over.
  6. Codex CLI: 'codex login' (ChatGPT). Its config runs with no approvals and no sandbox.
EOF
if [ ${#WARNINGS[@]} -gt 0 ]; then
	printf '\nWarnings:\n'
	printf '  - %s\n' "${WARNINGS[@]}"
fi
