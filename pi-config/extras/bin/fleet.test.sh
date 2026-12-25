#!/usr/bin/env bash
# Tests for the fleet switch and the worker gate (megai#1665). Uses a fake ssh; never
# touches the real worker or ~/.config/fleet.
set -u
# Defaults: the fleet next to this test (snapshot checkout), else the installed one.
HERE=$(cd "$(dirname "$0")" && pwd)
if [ -z "${FLEET_BIN:-}" ] && [ -x "$HERE/fleet" ]; then FLEET_BIN="$HERE/fleet"; fi
if [ -z "${WORKER_BIN:-}" ] && [ -x "$HERE/worker" ]; then WORKER_BIN="$HERE/worker"; fi
FLEET="${FLEET_BIN:-$HOME/.local/bin/fleet}"; WORKER="${WORKER_BIN:-$HOME/.local/bin/worker}"
grep -q fleet_mode "$WORKER" || { echo "FAIL $WORKER has no fleet gate"; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
printf '#!/bin/sh\necho "ssh $*" >> "%s/ssh.log"\n[ -t 0 ] || cat >/dev/null\necho FAKE_REMOTE_OUT\nexit 0\n' "$T" > "$T/bin/ssh"; chmod +x "$T/bin/ssh"
export PATH="$T/bin:$PATH" FLEET_MODE_FILE="$T/fleet/mode" FLEET_PROBE_CACHE="$T/probe-cache"
unset WORKER_HOST WORKER_SHIP_SECRET_FILES FLEET_PROBE_TTL FLEET_PROBE_TIMEOUT FLEET_WORKER_BIN
# Fixture Git ignores the developer's config (signing, hooks, templates).
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
fail=0; n=0
check() { n=$((n+1)); if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected [$3] got [$2]"; fail=1; fi; }
ssh_calls() { [ -f "$T/ssh.log" ] && wc -l < "$T/ssh.log" | tr -d ' ' || echo 0; }

# Production path (no override): fleet and worker agree on ~/.config/fleet/mode.
mkdir -p "$T/home"
check "no override: default is mac" "$(env -u FLEET_MODE_FILE HOME="$T/home" "$FLEET" get)" mac
(env -u FLEET_MODE_FILE HOME="$T/home" "$WORKER" run --image busybox -- true </dev/null >/dev/null 2>&1); check "no override: worker run exits 3 by default" "$?" 3
env -u FLEET_MODE_FILE HOME="$T/home" "$FLEET" mac+worker >/dev/null 2>&1
check "no override: switch writes ~/.config/fleet/mode" "$(cat "$T/home/.config/fleet/mode" 2>/dev/null)" mac+worker
(env -u FLEET_MODE_FILE HOME="$T/home" "$WORKER" exec -- true </dev/null >/dev/null 2>&1); check "no override: worker follows the switched mode" "$?" 0
rm -f "$T/ssh.log"
check "default mode is mac" "$("$FLEET" get)" mac
check "status names the default" "$("$FLEET" | grep -c 'fleet: mac (default)')" 1
out=$("$WORKER" run --image busybox -- true 2>&1); rc=$?
check "mac: worker run exits 3" "$rc" 3
check "mac: refusal names the switch" "$(echo "$out" | grep -c 'fleet mac+worker')" 1
"$WORKER" exec -- uname >/dev/null 2>&1; check "mac: worker exec exits 3" "$?" 3
"$WORKER" agent start x >/dev/null 2>&1; check "mac: agent start exits 3" "$?" 3
check "mac: refused commands never call ssh" "$(ssh_calls)" 0
"$WORKER" status >/dev/null 2>&1; check "mac: status still works" "$?" 0
check "mac: status prints the mode" "$("$WORKER" status 2>/dev/null | head -1)" "fleet: mac"
out=$("$WORKER" jobs 2>&1); check "mac: jobs reaches the worker" "$?:$(echo "$out" | grep -c FAKE_REMOTE_OUT)" 0:1
out=$("$WORKER" agent ls 2>&1); check "mac: agent ls reaches the worker" "$?:$(echo "$out" | grep -c FAKE_REMOTE_OUT)" 0:1
out=$("$WORKER" status 2>&1); check "mac: status reaches the worker" "$(echo "$out" | grep -c FAKE_REMOTE_OUT)" 1

"$FLEET" mac+worker >/dev/null; check "switch on" "$("$FLEET" get)" mac+worker
check "status prints mac+worker" "$("$WORKER" status 2>/dev/null | head -1)" "fleet: mac+worker"
out=$("$WORKER" jobs 2>&1); check "mac+worker: jobs reaches the worker" "$?:$(echo "$out" | grep -c FAKE_REMOTE_OUT)" 0:1
before=$(ssh_calls); "$WORKER" exec -- uname >/dev/null 2>&1; rc=$?
check "mac+worker: exec runs (fake ssh rc 0)" "$rc" 0
check "mac+worker: exec reached ssh" "$(( $(ssh_calls) > before ))" 1

git -C "$T" init -q proj && echo x > "$T/proj/a" && git -C "$T/proj" add a && git -C "$T/proj" commit -qm i || { echo "FAIL fixture repo setup"; exit 1; }
(cd "$T/proj" && "$WORKER" run --detach --image busybox:1.37 -- true </dev/null >"$T/run.out" 2>&1); rc=$?
check "mac+worker: detached run exits 0" "$rc" 0
check "mac+worker: run submitted the job" "$(grep -c 'detached job .* started' "$T/run.out")" 1
check "mac+worker: run sent the systemd-run launch" "$(grep -c 'systemd-run --user' "$T/ssh.log")" 1

before=$(ssh_calls); (cd "$T/proj" && "$WORKER" run --image busybox --cache ../../etc:/c -- true </dev/null >/dev/null 2>&1); rc=$?
check "cache name with .. is refused before ssh" "$rc $(ssh_calls)" "2 $before"
(cd "$T/proj" && "$WORKER" run --image busybox --cache gomod:/c:ro -- true </dev/null >/dev/null 2>&1); rc=$?
check "cache path with ':' is refused before ssh" "$rc $(ssh_calls)" "2 $before"
mkdir -p "$T/nogit" && echo SENTINEL_SECRET > "$T/nogit/.env"
before=$(ssh_calls); (cd "$T/nogit" && "$WORKER" run --image busybox:1.37 -- true </dev/null >/dev/null 2>&1); rc=$?
check "non-Git directory is refused before any upload" "$rc $(ssh_calls)" "2 $before"
# Submodule with an ignored secret: the source ships, the ignored file does not.
git -C "$T" init -q sub && echo code > "$T/sub/lib.txt" && echo .env > "$T/sub/.gitignore" && git -C "$T/sub" add . && git -C "$T/sub" -c user.email=t@t -c user.name=t commit -qm s
git -C "$T/proj" -c protocol.file.allow=always submodule add -q "$T/sub" vendor/sub >/dev/null 2>&1
git -C "$T/proj" -c user.email=t@t -c user.name=t commit -qam sub
echo SENTINEL_SECRET > "$T/proj/vendor/sub/.env"; echo ROOTSECRET > "$T/proj/.env"; echo .env > "$T/proj/.gitignore"
printf '#!/bin/sh\necho "ssh $*" >> "%s/ssh.log"\nif [ -t 0 ]; then :; else cat > "%s/stdin.$$"; fi\nexit 0\n' "$T" "$T" > "$T/bin/ssh"
(cd "$T/proj" && "$WORKER" run --detach --image busybox:1.37 -- true </dev/null >/dev/null 2>&1)
up=$(grep -l 'lib.txt' "$T"/stdin.* 2>/dev/null | head -1)
list=$([ -n "$up" ] && tar -tf "$up" 2>/dev/null) || list=""
check "upload lists the submodule source" "$(printf '%s\n' "$list" | grep -cx 'vendor/sub/lib.txt')" 1
check "upload lists the repository source" "$(printf '%s\n' "$list" | grep -cx 'a')" 1
check "upload leaves ignored .env files out (repo and submodule)" "$(printf '%s\n' "$list" | grep -c '\.env$')" 0
rm -f "$T"/stdin.*
# A deleted tracked file is skipped; a symlinked tracked directory is not read through.
mkdir -p "$T/proj/z" "$T/outside/z" && echo keep > "$T/proj/z/zz" && git -C "$T/proj" add z && git -C "$T/proj" -c user.email=t@t -c user.name=t commit -qm z
echo OUTSIDE_SENTINEL > "$T/outside/z/zz"; rm -rf "$T/proj/z"; ln -s "$T/outside/z" "$T/proj/z"
git -C "$T/proj" rm -q --cached vendor/sub >/dev/null 2>&1 || true; rm -rf "$T/proj/vendor"
(cd "$T/proj" && "$WORKER" run --detach --image busybox:1.37 -- true </dev/null >/dev/null 2>&1); rc=$?
up=$(ls "$T"/stdin.* 2>/dev/null | while read -r s; do [ -s "$s" ] && tar -tf "$s" >/dev/null 2>&1 && echo "$s"; done | head -1)
check "upload with deleted and relinked entries still submits" "$rc" 0
check "upload does not read through a symlinked directory" "$(cat "$up" 2>/dev/null | grep -c OUTSIDE_SENTINEL)" 0
check "upload keeps the regular files" "$(tar -tf "$up" 2>/dev/null | grep -cx a)" 1
rm -f "$T"/stdin.*; rm -f "$T/proj/z"
printf '#!/bin/sh\necho "ssh $*" >> "%s/ssh.log"\n[ -t 0 ] || cat >/dev/null\necho FAKE_REMOTE_OUT\nexit 0\n' "$T" > "$T/bin/ssh"
# --once under macOS's stock Bash 3.2 (empty arrays with set -u) reaches the launch.
if [ -x /bin/bash ]; then
  (cd "$T/proj" && /bin/bash "$WORKER" run --detach --once --ref HEAD --image busybox:1.37 -- true </dev/null >"$T/once.out" 2>&1); rc=$?
  check "--once under /bin/bash submits" "$rc:$(grep -c 'detached job .* started' "$T/once.out")" 0:1
fi
printf 'FROM busybox\n' > "$T/Dockerfile.t"; before=$(ssh_calls)
(cd "$T/proj" && "$WORKER" run --detach --image busybox --build "$T/Dockerfile.t" -- true </dev/null >"$T/ib.out" 2>&1); rc=$?
check "--image with --build is refused" "$rc:$(grep -c 'not both' "$T/ib.out"):$(ssh_calls)" "2:1:$before"
before=$(ssh_calls); (cd "$T/proj" && "$WORKER" run --image busybox --fetch "$(printf 'a\nb')" -- true </dev/null >/dev/null 2>&1); rc=$?
check "--fetch with a line break refused before ssh" "$rc $(ssh_calls)" "2 $before"
# Fetch on the worker side: run the wrapper's fetch_job against a local "remote" (ssh runs the
# command here with HOME=$T/r); a path under a symlinked directory must not be read.
mkdir -p "$T/r/worker/jobs/j1/src/out" "$T/r/worker/jobs/j1/.worker" "$T/r/outside" "$T/dl"
echo ok > "$T/r/worker/jobs/j1/src/out/r.txt"; echo OUTSIDE_SENTINEL > "$T/r/outside/r.txt"; ln -s "$T/r/outside" "$T/r/worker/jobs/j1/src/lnk"
echo ok2 > "$T/r/worker/jobs/j1/src/out/s.txt"
printf 'out/r.txt\nlnk/r.txt\nout/s.txt\n' > "$T/r/worker/jobs/j1/.worker/fetch"
mkdir -p "$T/rbin"; printf '#!/bin/bash\nfor a; do last=$a; done\ncat >/dev/null\nHOME=%s/r exec bash -c "$last"\n' "$T" > "$T/rbin/ssh"; chmod +x "$T/rbin/ssh"
fn() { awk -v n="$1" '$0 ~ "^"n"\\(\\) \\{" {p=1} p {print} p && /^}/ {exit} p && /; }$/ {exit}' "$WORKER"; }
{ echo 'set -euo pipefail'; grep -E '^(ROOT_DIR|SSH|HOST)=' "$WORKER"; fn remote; fn q1; fn q; fn fetch_job
  echo 'fetch_failed=0; stop_on_exit=1; fetch_job j1 "$PWD"; echo "failed=$fetch_failed stop=$stop_on_exit"'; } > "$T/fetch.sh"
(cd "$T/dl" && PATH="$T/rbin:$PATH" bash "$T/fetch.sh" > "$T/fetch.out" 2>&1)
check "fetch copies the normal artifact" "$(cat "$T/dl/out/r.txt" 2>/dev/null)" ok
check "fetch continues after a refused path (ssh does not eat the list)" "$(cat "$T/dl/out/s.txt" 2>/dev/null)" ok2
check "fetch does not read through a symlinked directory" "$(grep -rl OUTSIDE_SENTINEL "$T/dl" 2>/dev/null | wc -l | tr -d ' ')" 0
check "fetch reports the failure and keeps the job" "$(grep -c 'failed=1 stop=0' "$T/fetch.out")" 1
# A fetched archive with a .GIT member (any case) is refused, nothing extracted.
mkdir -p "$T/r/worker/jobs/j1/src/art/.GIT" && echo evil > "$T/r/worker/jobs/j1/src/art/.GIT/config" && echo fine > "$T/r/worker/jobs/j1/src/art/f"
printf 'art\n' > "$T/r/worker/jobs/j1/.worker/fetch"; rm -rf "$T/dl3"; mkdir -p "$T/dl3"
(cd "$T/dl3" && PATH="$T/rbin:$PATH" bash "$T/fetch.sh" > "$T/fetch3.out" 2>&1)
check "fetch refuses an archive with a mixed-case .GIT member" "$(grep -c 'failed=1' "$T/fetch3.out"):$(find "$T/dl3" -type f | wc -l | tr -d ' ')" 1:0
(cd "$T/proj" && "$WORKER" run --detach --image busybox --fetch .GIT/config -- true </dev/null >/dev/null 2>&1); check "--fetch .GIT/config refused" "$?" 2
# Credential-looking files are refused before any ssh, tracked (even once ignored) or not.
cp -R "$T/proj" "$T/sec"; echo TOKEN=SENTINEL_SECRET > "$T/sec/.env"; git -C "$T/sec" add -f .env && git -C "$T/sec" commit -qm env
before=$(ssh_calls); (cd "$T/sec" && "$WORKER" run --detach --image busybox -- true </dev/null >"$T/sec.out" 2>&1); rc=$?
check "tracked-then-ignored .env refused before ssh" "$rc:$(ssh_calls):$(grep -c '  .env$' "$T/sec.out")" "2:$before:1"
(cd "$T/sec" && "$WORKER" run --detach --ref HEAD --image busybox -- true </dev/null >/dev/null 2>&1); check "--ref with a committed .env refused" "$?" 2
(cd "$T/sec" && WORKER_SHIP_SECRET_FILES=1 "$WORKER" run --detach --image busybox -- true </dev/null >/dev/null 2>&1); check "WORKER_SHIP_SECRET_FILES=1 allows it" "$?" 0
echo x > "$T/sec/.env.example"; git -C "$T/sec" rm -q --cached .env; rm "$T/sec/.env"
(cd "$T/sec" && "$WORKER" run --detach --image busybox -- true </dev/null >/dev/null 2>&1); check ".env.example is not refused" "$?" 0
printf 'FROM busybox\n' > "$T/server.pem"; before=$(ssh_calls)
(cd "$T/proj" && "$WORKER" run --detach --build "$T/server.pem" -- true </dev/null >/dev/null 2>&1); rc=$?
check "--build with a credential-looking name refused before ssh" "$rc:$(ssh_calls)" "2:$before"
c_all=$(grep -c 'mkdir -p \$HOME/worker/jobs && mkdir \$HOME/worker/jobs/' "$T/ssh.log"); c_ok=$(grep -cE 'mkdir -p \$HOME/worker/jobs && mkdir \$HOME/worker/jobs/[a-z0-9_.-]+-[0-9]{8}-[0-9]{6}-[0-9]+-[0-9a-f]{8}$' "$T/ssh.log")
check "job dirs are reserved exclusively with a random suffix" "$([ "$c_all" -ge 1 ] && [ "$c_all" = "$c_ok" ] && echo yes)" yes
ln -s "$T/server.pem" "$T/l2"; ln -s l2 "$T/l1"; before=$(ssh_calls)
(cd "$T/proj" && "$WORKER" run --detach --build "$T/l1" -- true </dev/null >/dev/null 2>&1); rc=$?
check "--build through a symlink chain to a credential name refused" "$rc:$(ssh_calls)" "2:$before"
# A corrupt index stops the run before the launch (no partial tree).
cp -R "$T/proj" "$T/bad"; printf 'garbage' > "$T/bad/.git/index"
before=$(grep -c 'systemd-run' "$T/ssh.log"); (cd "$T/bad" && "$WORKER" run --detach --image busybox -- true </dev/null >"$T/bad.out" 2>&1); rc=$?
check "corrupt git index: run fails without launching" "$([ $rc -ne 0 ] && echo fail):$(grep -c 'systemd-run' "$T/ssh.log")" "fail:$before"
# A lost manifest is a failure, not "nothing to fetch".
mv "$T/r/worker/jobs/j1/.worker/fetch" "$T/r/fetch.bak"; rm -rf "$T/dl2"; mkdir -p "$T/dl2"
(cd "$T/dl2" && PATH="$T/rbin:$PATH" bash "$T/fetch.sh" > "$T/fetch2.out" 2>&1)
check "missing fetch manifest fails and keeps the job" "$(grep -c 'failed=1 stop=0' "$T/fetch2.out")" 1
for f in . .. ../x .git/config a/../../b /abs out/./x; do
  before=$(ssh_calls); (cd "$T/proj" && "$WORKER" run --image busybox --fetch "$f" -- true </dev/null >/dev/null 2>&1); rc=$?
  check "--fetch '$f' refused before ssh" "$rc $(ssh_calls)" "2 $before"
done

# auto (megai#1740): the worker when it answers, else this Mac (exit 3, no hanging).
printf '#!/bin/sh\necho "ssh $*" >> "%s/ssh.log"\n[ -t 0 ] || cat >/dev/null\nexit 255\n' "$T" > "$T/bin/ssh.down"; chmod +x "$T/bin/ssh.down"
cp "$T/bin/ssh" "$T/bin/ssh.up"
"$FLEET" auto >/dev/null; check "fleet auto writes auto" "$(cat "$FLEET_MODE_FILE")" auto
check "fleet mode prints the configured mode" "$("$FLEET" mode)" auto
rm -f "$FLEET_PROBE_CACHE"
check "auto + worker up: get is mac+worker" "$("$FLEET" get)" mac+worker
check "auto + worker up: status says reachable" "$("$FLEET" | grep -c 'auto (worker reachable)')" 1
"$WORKER" exec -- uname >/dev/null 2>&1; check "auto + worker up: exec runs" "$?" 0
before=$(ssh_calls); "$WORKER" probe >/dev/null 2>&1; check "probe result is cached (no second ssh)" "$?:$(ssh_calls)" "0:$before"
cp "$T/bin/ssh.down" "$T/bin/ssh"; rm -f "$FLEET_PROBE_CACHE"
start=$(date +%s); out=$(cd "$T/proj" && "$WORKER" run --image busybox -- true </dev/null 2>&1); rc=$?; took=$(( $(date +%s) - start ))
check "auto + worker down: run exits 3" "$rc" 3
check "auto + worker down: refusal says run on this Mac" "$(echo "$out" | grep -c 'run it on this Mac')" 1
check "auto + worker down: answers within 5 s" "$([ "$took" -le 5 ] && echo yes)" yes
"$WORKER" exec -- true >/dev/null 2>&1; check "auto + worker down: exec exits 3" "$?" 3
before=$(ssh_calls); (cd "$T/proj" && "$WORKER" run --image busybox --fetch "$(printf 'a\nb')" -- true </dev/null >/dev/null 2>&1); rc=$?
check "auto: a usage error stays exit 2 with no probe" "$rc $(ssh_calls)" "2 $before"
printf '#!/bin/sh\nexec sleep 30\n' > "$T/bin/ssh"; rm -f "$FLEET_PROBE_CACHE"
start=$(date +%s); "$WORKER" exec -- true </dev/null >/dev/null 2>&1; rc=$?; took=$(( $(date +%s) - start ))
check "auto + worker hangs after connect (default deadline): exit 3 within 5 s" "$rc:$([ "$took" -le 5 ] && echo fast)" 3:fast
cp "$T/bin/ssh.down" "$T/bin/ssh"; rm -f "$FLEET_PROBE_CACHE"
"$WORKER" agent start x >/dev/null 2>&1; check "auto + worker down: agent start exits 3" "$?" 3
check "auto + worker down: get is mac" "$("$FLEET" get)" mac
check "auto + worker down: status says unreachable" "$("$FLEET" | grep -c 'auto (worker unreachable)')" 1
before=$(ssh_calls); "$WORKER" exec -- true >/dev/null 2>&1; check "a down result is cached too (no new ssh)" "$(ssh_calls)" "$before"
cp "$T/bin/ssh.up" "$T/bin/ssh"
check "down cache still answers mac within the TTL" "$("$FLEET" get)" mac
FLEET_PROBE_TTL=0 "$WORKER" exec -- true >/dev/null 2>&1; check "worker back + expired cache: exec runs again" "$?" 0
printf 'up %s\n' "$(date +%s)" > "$FLEET_PROBE_CACHE"; cp "$T/bin/ssh.down" "$T/bin/ssh"
"$WORKER" exec -- true </dev/null >/dev/null 2>&1; check "stale cached up + worker down: exec still exits 3" "$?" 3
printf 'up %s\n' "$(date +%s)" > "$FLEET_PROBE_CACHE"
(cd "$T/proj" && "$WORKER" run --image busybox -- true </dev/null >/dev/null 2>&1); check "stale cached up + worker down: run still exits 3" "$?" 3
for bogus in 'up 0000000001' 'up 99999999999999999999'; do
  echo "$bogus" > "$FLEET_PROBE_CACHE"; before=$(ssh_calls); "$WORKER" probe </dev/null >/dev/null 2>&1
  check "cache '$bogus' is ignored (probes again)" "$?:$(( $(ssh_calls) > before ))" 1:1
done
echo "up notanumber" > "$FLEET_PROBE_CACHE"; cp "$T/bin/ssh.down" "$T/bin/ssh"
before=$(ssh_calls); "$WORKER" probe </dev/null >/dev/null 2>&1; check "a malformed cache is ignored (probe asks ssh, finds it down)" "$?:$(( $(ssh_calls) > before ))" 1:1
rm -f "$FLEET_PROBE_CACHE"; printf 'up %s\n' "$(date +%s)" > "$T/fake-up"; ln -s "$T/fake-up" "$FLEET_PROBE_CACHE"
before=$(ssh_calls); "$WORKER" probe </dev/null >/dev/null 2>&1; check "a symlinked cache is not trusted (probe asks ssh)" "$?:$(( $(ssh_calls) > before ))" 1:1
check "a symlinked cache: fleet get reads mac" "$("$FLEET" get)" mac
rm -f "$FLEET_PROBE_CACHE"; mkdir -p "$T/nogit2"
(cd "$T/nogit2" && "$WORKER" run --image busybox -- true </dev/null >/dev/null 2>&1); check "auto + worker down + non-Git dir: still falls back (exit 3)" "$?" 3
rm -f "$FLEET_PROBE_CACHE"; cp "$T/bin/ssh.up" "$T/bin/ssh"
printf 'auto\n\n' > "$FLEET_MODE_FILE"; check "auto with two newlines reads as mac" "$("$FLEET" mode)" mac
"$FLEET" fallback >/dev/null; check "alias fallback" "$("$FLEET" mode)" auto
"$FLEET" mac+worker >/dev/null
"$FLEET" foo >/dev/null 2>&1; check "unknown mode exits 2" "$?" 2
check "unknown mode keeps state" "$("$FLEET" get)" mac+worker
for a in both worker on; do "$FLEET" mac >/dev/null; "$FLEET" "$a" >/dev/null; check "alias $a" "$("$FLEET" get)" mac+worker; done
"$FLEET" off >/dev/null; check "off -> mac" "$("$FLEET" get)" mac
"$WORKER" run -- true >/dev/null 2>&1; check "back to mac: run refused" "$?" 3

echo garbage > "$FLEET_MODE_FILE"; check "garbage file reads as mac" "$("$FLEET" get)" mac
"$WORKER" exec -- true >/dev/null 2>&1; check "garbage file: worker refuses" "$?" 3
printf 'mac+ worker\n' > "$FLEET_MODE_FILE"; check "embedded space reads as mac" "$("$FLEET" get)" mac
before=$(ssh_calls); "$WORKER" exec -- uname >/dev/null 2>&1; check "embedded space: worker exec refuses" "$?" 3
check "embedded space: no ssh" "$(ssh_calls)" "$before"
printf ' mac+worker\n' > "$FLEET_MODE_FILE"; check "leading space reads as mac" "$("$FLEET" get)" mac
printf 'mac+worker\n' > "$FLEET_MODE_FILE"; check "canonical file with newline" "$("$FLEET" get)" mac+worker
printf 'mac+worker\n\n' > "$FLEET_MODE_FILE"; check "two final newlines read as mac" "$("$FLEET" get)" mac
before=$(ssh_calls); "$WORKER" exec -- uname >/dev/null 2>&1; check "two final newlines: worker exec refuses" "$?" 3
check "two final newlines: no ssh" "$(ssh_calls)" "$before"
{ printf 'mac+worker\n'; head -c 100 /dev/zero | tr '\0' x; } > "$FLEET_MODE_FILE"; check "trailing data reads as mac" "$("$FLEET" get)" mac
"$WORKER" exec -- uname >/dev/null 2>&1; check "trailing data: worker exec refuses" "$?" 3
rm -f "$FLEET_MODE_FILE"; mkdir "$FLEET_MODE_FILE"
"$FLEET" mac+worker >/dev/null 2>&1; check "directory mode path: set fails" "$?" 2
check "directory mode path reads as mac" "$("$FLEET" get)" mac
rmdir "$FLEET_MODE_FILE"; mkfifo "$FLEET_MODE_FILE"
( "$FLEET" get > "$T/fifo.out" 2>&1 & p=$!; sleep 3; kill $p 2>/dev/null && echo hung > "$T/fifo.out"; wait $p 2>/dev/null ) 2>/dev/null
check "FIFO mode path does not hang, reads as mac" "$(cat "$T/fifo.out")" mac
( "$WORKER" jobs >/dev/null 2>&1 & p=$!; sleep 3; if kill $p 2>/dev/null; then echo hung; else echo ok; fi > "$T/fifo.w"; wait $p 2>/dev/null ) 2>/dev/null
check "FIFO mode path: worker jobs does not hang" "$(cat "$T/fifo.w")" ok
rm -f "$FLEET_MODE_FILE"; printf 'mac+worker\n' > "$T/enabled"; ln -s "$T/enabled" "$FLEET_MODE_FILE"
check "symlinked mode file reads as mac" "$("$FLEET" get)" mac
"$WORKER" exec -- true >/dev/null 2>&1; check "symlinked mode file: worker exec refuses" "$?" 3
rm -f "$FLEET_MODE_FILE"
cd "$T"
printf 'mac+worker\n' > ./-; check "file named - with mac+worker" "$(FLEET_MODE_FILE=- "$FLEET" get)" mac+worker
printf 'junk\n' > ./-; check "file named - with junk" "$(FLEET_MODE_FILE=- "$FLEET" get)" mac
FLEET_MODE_FILE=- "$WORKER" exec -- true </dev/null >/dev/null 2>&1; check "file named - with junk: worker exec refuses" "$?" 3
FLEET_MODE_FILE=- "$FLEET" mac+worker >/dev/null 2>&1; check "switch file named - on" "$? $(FLEET_MODE_FILE=- "$FLEET" get)" "0 mac+worker"
FLEET_MODE_FILE=- "$FLEET" mac >/dev/null 2>&1; check "switch file named - off" "$? $(FLEET_MODE_FILE=- "$FLEET" get)" "0 mac"
FLEET_MODE_FILE=- "$WORKER" exec -- true </dev/null >/dev/null 2>&1; check "file named - switched off: worker exec refuses" "$?" 3
cd - >/dev/null
before=$(ssh_calls); WORKER_HOST=bro@localhost "$WORKER" exec -- true >/dev/null 2>&1
check "loopback-looking HOST is still gated on the Mac" "$?" 3
check "loopback-looking HOST: no ssh" "$(ssh_calls)" "$before"
printf '#!/bin/sh\necho Linux\n' > "$T/bin/uname"; chmod +x "$T/bin/uname"
"$WORKER" exec -- true >/dev/null 2>&1; check "a Linux caller is gated too (no OS exemption)" "$?" 3
rm -f "$T/bin/uname"

# auto balances by least connections (megai#1796): the job goes to the machine with fewer
# heavy jobs; a tie, a full Mac or a saturated Mac keeps it on the worker.
cat > "$T/bin/ssh" <<EOF
#!/bin/sh
echo "ssh \$*" >> "$T/ssh.log"
case "\$*" in *fleet1*) cat "$T/wload"; exit 0 ;; esac
[ -t 0 ] || cat >/dev/null
echo FAKE_REMOTE_OUT
exit 0
EOF
cat > "$T/bin/sysctl" <<EOF
#!/bin/sh
case "\$*" in *vm.loadavg*) echo "{ \$(cat "$T/mload") 1.00 1.00 }" ;; *hw.ncpu*) echo 16 ;; *) exit 1 ;; esac
EOF
printf '#!/bin/sh\ncat "%s/mps"\n' "$T" > "$T/bin/ps"
chmod +x "$T/bin/ssh" "$T/bin/sysctl" "$T/bin/ps"
export FLEET_BALANCE_LEDGER="$T/ledger"
unset FLEET_BALANCE FLEET_MAC_UP_TO
# How many jobs this Mac admits comes from the slot helper; a stand-in answers with $T/mcap,
# so no check depends on the memory this Mac has free right now.
export HOME="$T/home"; mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\n[ "$*" = capacity ] && cat "%s/mcap"\n' "$T" > "$HOME/.local/bin/megai-task-resources"
chmod +x "$HOME/.local/bin/megai-task-resources"; echo 3 > "$T/mcap"
git -C "$T" init -q bal && echo x > "$T/bal/a" && git -C "$T/bal" add a && git -C "$T/bal" commit -qm i || { echo "FAIL balance fixture repo"; exit 1; }
# The worker reports $1 heavy jobs (load $2 on 20 CPUs); a new reading starts a new minute.
wjobs() { printf 'fleet1 %s %s 20\n' "$1" "${2:-4.00}" > "$T/wload"; rm -f "$FLEET_PROBE_CACHE" "$FLEET_BALANCE_LEDGER"; }
# The same, a moment later: the reading changes, what was just placed is still remembered.
wnow() { printf 'fleet1 %s %s 20\n' "$1" "${2:-4.00}" > "$T/wload"; rm -f "$FLEET_PROBE_CACHE"; }
# This Mac runs $1 heavy jobs: each is a slot launcher, its forked guardian and the shell that called it.
mjobs() {
  : > "$T/mps"; local i=0
  echo "  1     0 /sbin/launchd" >> "$T/mps"
  while [ "$i" -lt "$1" ]; do i=$((i + 1))
    echo "${i}00     1 /bin/zsh -c megai-task-resources slot -t 3600 -- go test ./..." >> "$T/mps"
    echo "${i}01 ${i}00 /opt/Python.app/Contents/MacOS/Python /Users/u/.local/bin/megai-task-resources slot -t 3600 -- go test ./..." >> "$T/mps"
    echo "${i}02 ${i}01 /opt/Python.app/Contents/MacOS/Python /Users/u/.local/bin/megai-task-resources slot -t 3600 -- go test ./..." >> "$T/mps"
    echo "${i}03 ${i}02 go test ./..." >> "$T/mps"
  done
}
launched() { grep -c 'systemd-run --user' "$T/ssh.log" 2>/dev/null || true; }
# Exit 3 = "run it on this Mac"; anything else means the job was sent (the fake ssh then ends the follow).
run_job() { (cd "$T/bal" && WORKER_RECONNECT_FOR=0 "$WORKER" run "$@" --image busybox:1.37 -- true </dev/null >"$T/bal.out" 2>&1); }
sent() { local before; before=$(launched); run_job "$@"; local rc=$?; [ "$rc" != 3 ] && [ "$(launched)" -gt "$before" ] && echo worker || echo "mac:$rc"; }
"$FLEET" auto >/dev/null; echo 2.00 > "$T/mload"; mjobs 0
wjobs 3; before=$(launched); run_job; rc=$?
check "auto, worker 3 jobs, Mac 0: run exits 3" "$rc" 3
check "fewer jobs here: the message names least connections and run it on this Mac" "$(grep -c 'least connections' "$T/bal.out"):$(grep -c 'run it on this Mac' "$T/bal.out")" 1:1
check "fewer jobs here: the message shows both counts" "$(grep -c 'has 3 heavy jobs and this Mac 0' "$T/bal.out")" 1
check "fewer jobs here: the hint names --no-balance" "$(grep -c -- '--no-balance' "$T/bal.out")" 1
check "fewer jobs here: nothing was launched" "$(launched)" "$before"
check "worker 3, Mac just took 1: the next job comes here too" "$(sent)" mac:3
check "worker 3, Mac just took 2: the next job comes here too" "$(sent)" mac:3
check "worker 3, Mac just took 3: equal, the job goes to the worker" "$(sent)" worker
wjobs 0; check "both idle: a tie goes to the worker" "$(sent)" worker
check "worker just got 1, Mac 0: the next job comes to this Mac" "$(sent)" mac:3
check "worker 1, Mac 1: a tie goes to the worker again" "$(sent)" worker
wjobs 2; mjobs 2; check "worker 2, Mac 2 running: a tie goes to the worker" "$(sent)" worker
wjobs 3; mjobs 2; check "Mac jobs are counted once each (launcher, guardian and shell are one job)" "$(sent)" mac:3
wjobs 9; mjobs 3; check "this Mac's slots are full: the job stays on the worker" "$(sent)" worker
wjobs 9; mjobs 1; echo 1 > "$T/mcap"; check "the live capacity bounds what this Mac takes" "$(sent)" worker
echo 3 > "$T/mcap"
wjobs 9; mjobs 0; echo 20.00 > "$T/mload"
check "a saturated Mac (load 20 on 16 CPUs) takes nothing" "$(sent)" worker
check "FLEET_MAC_UP_TO moves that limit" "$(wjobs 9; FLEET_MAC_UP_TO=2 sent)" mac:3
echo 2.00 > "$T/mload"
wjobs 9; check "a malformed limit falls back to the default" "$(FLEET_MAC_UP_TO='1;id' sent)" mac:3
wjobs 9; check "--no-balance keeps the job on the worker" "$(sent --no-balance)" worker
wjobs 9; check "FLEET_BALANCE=off keeps the job on the worker" "$(FLEET_BALANCE=off sent)" worker
wjobs 9; check "--light is never rebalanced" "$(sent --light)" worker
wjobs 9; (cd "$T/bal" && "$WORKER" run --detach --image busybox:1.37 -- true </dev/null >"$T/bal.out" 2>&1)
check "--detach is never rebalanced" "$?:$(grep -c 'detached job .* started' "$T/bal.out")" 0:1
wjobs 9; "$WORKER" exec -- true >/dev/null 2>&1; check "exec is never rebalanced" "$?" 0
wjobs 9; "$WORKER" agent start x >/dev/null 2>&1; check "agent start is never rebalanced" "$?" 0
"$FLEET" mac+worker >/dev/null; wjobs 9
check "mac+worker: the worker gets the job whatever the counts" "$(sent)" worker
"$FLEET" auto >/dev/null
# The worker's answer is data, never code: only numbers are cached, printed or compared.
wjobs 9; printf 'fleet1 $(touch %s/pwned) 4.00 20\n' "$T" > "$T/wload"
check "a non-numeric job count means worker" "$(sent)" worker
check "a non-numeric reading is not evaluated or cached" "$([ -e "$T/pwned" ] && echo ran):$(grep -c 'touch' "$FLEET_PROBE_CACHE")" ":0"
wjobs 9; printf 'fleet1 9 4.00 0\n' > "$T/wload"
check "zero CPUs in the reading means worker" "$(sent)" worker
wjobs 9; printf 'fleet1 9 invalid 4.00 20 invalid\n' > "$T/wload"
check "a reading with extra words means worker" "$(sent):$(grep -c invalid "$FLEET_PROBE_CACHE")" worker:0
wjobs 9; printf 'fleet1 9 4.00 20 invalid\n' > "$T/wload"
check "a reading with a trailing word means worker" "$(sent):$(grep -c ' 9 4.00 20' "$FLEET_PROBE_CACHE")" worker:0
wjobs 9; printf 'fleet1 9 4.00 20\nfleet1 0 0.10 20\n' > "$T/wload"
check "two readings in one answer mean worker" "$(sent):$(grep -c ' 4.00 20' "$FLEET_PROBE_CACHE")" worker:0
wjobs 9; printf 'Welcome to the worker\nfleet1 9 4.00 20\n' > "$T/wload"
check "a banner before the reading means worker" "$(sent)" worker
wjobs 9; { printf 'fleet1 9 4.00 20 '; head -c 200000 /dev/zero | tr '\0' 'x'; echo; } > "$T/wload"
check "an oversized answer means worker, and the worker still counts as up" "$(sent):$(grep -c '^up [0-9]*$' "$FLEET_PROBE_CACHE")" worker:1
wjobs 9; printf 'FAKE_REMOTE_OUT\n' > "$T/wload"
check "an answer without a reading means worker" "$(sent)" worker
wjobs 9; : > "$T/mps"; printf '#!/bin/sh\nexit 1\n' > "$T/bin/ps"
check "an unreadable process list on this Mac means worker" "$(sent)" worker
printf '#!/bin/sh\ncat "%s/mps"\n' "$T" > "$T/bin/ps"; mjobs 0
wjobs 5 30.50
out=$("$WORKER" probe 2>&1); check "probe prints the worker's jobs and load" "$(echo "$out" | grep -c '5 heavy jobs, load 30.50 on 20 CPUs')" 1
check "the probe cache holds the validated reading" "$(grep -cE '^up [0-9]+ 5 30\.50 20$' "$FLEET_PROBE_CACHE")" 1
before=$(ssh_calls); out=$("$WORKER" balance 2>&1)
check "worker balance names this Mac for the next job (cached probe, no ssh)" "$(echo "$out" | grep -c 'next heavy job: this Mac (least connections: worker 5 jobs, this Mac 0'):$(ssh_calls)" "1:$before"
check "worker balance leaves the ledger alone" "$([ -e "$FLEET_BALANCE_LEDGER" ] && echo written)" ""
check "fleet status shows where the next job goes" "$("$FLEET" | grep -c 'next heavy job: this Mac')" 1
check "fleet status keeps the reachable line" "$("$FLEET" | grep -c 'auto (worker reachable)')" 1
wjobs 0; check "worker balance names the worker on a tie" "$("$WORKER" balance 2>&1 | grep -c 'next heavy job: the worker')" 1
wjobs 5; printf 'up %s\n' "$(date +%s)" > "$FLEET_PROBE_CACHE"; before=$(ssh_calls)
check "worker balance asks again when the cached answer has no reading" "$("$WORKER" balance 2>&1 | grep -c 'next heavy job: this Mac (least connections: worker 5 jobs'):$(( $(ssh_calls) > before ))" 1:1
ln -s "$T/elsewhere" "$T/ledger.link"; wjobs 5
FLEET_BALANCE_LEDGER="$T/ledger.link" run_job; check "a symlinked ledger is not written" "$?:$([ -e "$T/elsewhere" ] && echo written)" "3:"
# One machine off: the other takes everything.
cp "$T/bin/ssh" "$T/bin/ssh.load"; cp "$T/bin/ssh.down" "$T/bin/ssh"; wjobs 0; mjobs 3
check "worker off: the job runs on this Mac even with its slots full" "$(sent)" mac:3
check "worker off: the message says it does not answer" "$(grep -c 'does not answer' "$T/bal.out")" 1
rm -f "$FLEET_PROBE_CACHE"; check "worker off: worker balance names this Mac" "$("$WORKER" balance 2>&1 | grep -c 'next heavy job: this Mac (.*does not answer)')" 1
rm -f "$FLEET_PROBE_CACHE"; check "worker off: fleet says unreachable" "$("$FLEET" | grep -c 'auto (worker unreachable)')" 1
cp "$T/bin/ssh.load" "$T/bin/ssh"; wjobs 0; mjobs 0
check "worker back: jobs go to it again" "$(sent)" worker
# Each job counts once: a placed job that the next reading already shows is not added again.
wjobs 0; mjobs 1; check "worker 0, Mac 1: the job goes to the worker" "$(sent)" worker
wnow 1; check "that job now shows in the reading: worker 1, Mac 1 is a tie, not 2 to 1" "$(sent)" worker
# A submission the worker never got leaves nothing behind.
wjobs 0; mjobs 0; mkdir -p "$T/nogit"
(cd "$T/nogit" && "$WORKER" run --image busybox:1.37 -- true </dev/null >/dev/null 2>&1); check "outside Git: run is refused after the gate" "$?" 2
check "a refused submission is forgotten: both idle is still a tie" "$(sent)" worker
# Only the slot helper itself is a heavy job, not a command line that mentions it.
wjobs 1; mjobs 0
echo "900     1 /usr/bin/vim notes-on-megai-task-resources slot.md" >> "$T/mps"
echo "901     1 /usr/bin/grep -r megai-task-resources slot ." >> "$T/mps"
check "a process that only mentions the slot helper is not a job" "$(sent)" mac:3
wjobs 2; mjobs 0; echo "910     1 /Users/u/.local/bin/megai-task-resources slot -t 60 -- make" >> "$T/mps"
echo "911     1 /usr/bin/python3 /Users/u/.local/bin/megai-task-resources slot -t 60 -- make" >> "$T/mps"
check "the helper run directly or through an interpreter is a job each" "$(sent)" worker
# The live capacity: zero, an odd answer or no helper at all keep the job on the worker.
wjobs 9; mjobs 0; echo 0 > "$T/mcap"; check "capacity 0: this Mac takes nothing" "$(sent)" worker
wjobs 9; mjobs 4; echo 6 > "$T/mcap"; check "capacity 6: a fifth job still fits" "$(sent)" mac:3
for answer in '' 7 -1 03 many '3 4'; do
  wjobs 9; mjobs 0; printf '%s\n' "$answer" > "$T/mcap"
  check "capacity '$answer' is not a reading" "$(sent)" worker
done
echo 3 > "$T/mcap"; mv "$HOME/.local/bin/megai-task-resources" "$T/helper"
wjobs 9; mjobs 0; check "no slot helper: the job stays on the worker" "$(sent)" worker
mv "$T/helper" "$HOME/.local/bin/megai-task-resources"
# A ledger named "-" is a file, not stdin.
wjobs 9; mjobs 0; printf '%s mac 3 t1\n' "$(date +%s)" > "$T/bal/-"
check "a ledger named - is read as a file" "$(FLEET_BALANCE_LEDGER=- sent)" worker
rm -f "$T/bal/-"; rm -rf "$T/bal/-.lock"
# Two sessions at the same moment and one free slot here: one gets it.
wjobs 9; mjobs 2
printf '#!/bin/sh\nsleep 0.4\ncat "%s/mps"\n' "$T" > "$T/bin/ps"
(cd "$T/bal" && WORKER_RECONNECT_FOR=0 "$WORKER" run --image busybox:1.37 -- true </dev/null >"$T/p1.out" 2>&1; echo $? > "$T/p1.rc") &
(cd "$T/bal" && WORKER_RECONNECT_FOR=0 "$WORKER" run --image busybox:1.37 -- true </dev/null >"$T/p2.out" 2>&1; echo $? > "$T/p2.rc") &
wait
check "two callers, one free slot here: exactly one comes to this Mac" "$(cat "$T/p1.rc" "$T/p2.rc" | grep -c '^3$')" 1
printf '#!/bin/sh\ncat "%s/mps"\n' "$T" > "$T/bin/ps"
check "the lock is released" "$([ -e "$T/ledger.lock" ] && echo held)" ""
wjobs 9; mjobs 0; mkdir "$T/ledger.lock"; touch -t 202001010000 "$T/ledger.lock"
check "a lock left behind by a dead caller is taken over" "$(sent):$([ -e "$T/ledger.lock" ] && echo held)" "mac:3:"
# The probe command itself, run against stand-ins for the worker's tools: a tool that fails
# gives no reading (the job stays on the worker) and never makes the worker look off.
mkdir -p "$T/rbin"
cat > "$T/bin/ssh" <<EOF
#!/bin/sh
echo "ssh \$*" >> "$T/ssh.log"
for a; do last=\$a; done
case "\$last" in *fleet1*) PATH="$T/rbin:\$PATH" sh -c "\$last"; exit \$? ;; esac
[ -t 0 ] || cat >/dev/null
echo FAKE_REMOTE_OUT
exit 0
EOF
tool() { printf '#!/bin/sh\n%s\n' "$2" > "$T/rbin/$1"; chmod +x "$T/rbin/$1"; }
tools_ok() {
  tool systemctl 'printf "worker-a.service loaded active running a\nworker-b.service loaded activating start b\n"'
  tool timeout 'shift; exec "$@"'
  tool docker 'echo abc123'
  tool nproc 'echo 20'
  tool cut 'echo 4.00'
  rm -f "$FLEET_PROBE_CACHE" "$FLEET_BALANCE_LEDGER"
}
mjobs 0; tools_ok
check "the real probe command counts units and CI containers" "$("$WORKER" probe 2>&1 | grep -c '3 heavy jobs, load 4.00 on 20 CPUs')" 1
tools_ok; tool systemctl 'exit 1'
out=$("$WORKER" probe 2>&1); check "systemctl fails: the worker answers, without a reading" "$?:$(echo "$out" | grep -c 'answers$')" 0:1
rm -f "$FLEET_PROBE_CACHE"; check "systemctl fails: the job stays on the worker" "$(sent)" worker
tools_ok; tool docker 'exit 1'
out=$("$WORKER" probe 2>&1); rm -f "$FLEET_PROBE_CACHE"
check "docker fails: no reading, the job stays on the worker" "$(echo "$out" | grep -c 'heavy jobs'):$(sent)" 0:worker
tools_ok; tool nproc 'exit 1'
"$WORKER" probe >/dev/null 2>&1; check "nproc fails: the worker still counts as up" "$?" 0
tools_ok; tool systemctl 'true'; tool docker 'true'
check "no units and no CI containers is zero jobs" "$("$WORKER" probe 2>&1 | grep -c '(0 heavy jobs, load 4.00 on 20 CPUs)')" 1
cp "$T/bin/ssh.load" "$T/bin/ssh"
rm -f "$T/bin/sysctl" "$T/bin/ps" "$FLEET_PROBE_CACHE"

echo "$n checks, $([ $fail = 0 ] && echo PASS || echo FAIL)"; exit $fail
