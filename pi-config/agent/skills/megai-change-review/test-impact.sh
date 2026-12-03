#!/bin/bash
# Fixture tests for review.mjs --impact (megai#1608): temp repos, one commit on a base, --packet-only.
# Run from anywhere: bash test-impact.sh (needs git, node, go and the blast module cache, like the review).
# CACHE=<dir> picks the binary cache (default ~/.cache/megai). Unit tests: node --test review-core.test.mjs
# and (cd blast && go test ./...).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
R=$HERE/review.mjs
T=$(mktemp -d); trap "chmod -R u+w \"$T\" 2>/dev/null; rm -rf \"$T\"" EXIT
CACHE=${CACHE:-$HOME/.cache/megai}
pass=0; failn=0
ok() { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1 :: $2"; failn=$((failn+1)); }
mkrepo() { # dir
  rm -rf "$1"; mkdir -p "$1"; git -C "$1" init -q -b dev; git -C "$1" config user.email t@t; git -C "$1" config user.name t
}
commit() { git -C "$1" add -A; git -C "$1" commit -qm "$2"; }
run() { # dir extra-env... ; prints output, sets rc
  local d=$1; shift
  out=$(cd "$d" && env "$@" node "$R" --base base --packet-only 2>&1); rc=$?
  pkt=$(echo "$out" | sed -n 's/^packet: \([^ ]*\) .*/\1/p')
}
gomod() { printf 'module example.com/fx\n\ngo 1.22\n' > "$1/go.mod"; }

# 1. non-Go repo
D=$T/nongo; mkrepo $D; echo a > $D/README.md; commit $D base; git -C $D branch base; echo b >> $D/README.md; commit $D change
run $D; [[ $rc == 0 && "$out" == *"impact: not a Go change"* ]] && ! grep -q '^## Impact\|^Impact:' "$pkt" && ok "non-Go repo: no Impact section" || bad "non-Go repo" "$out"

# 1b. Go repo, only a _test.go change
D=$T/testonly; mkrepo $D; gomod $D; printf 'package fx\n\nfunc A() int { return 1 }\n' > $D/a.go; commit $D base; git -C $D branch base
printf 'package fx\n\nimport "testing"\n\nfunc TestA(t *testing.T) { _ = A() }\n' > $D/a_test.go; commit $D change
run $D; [[ $rc == 0 && "$out" == *"impact: not a Go change"* ]] && ok "test-only Go change: skipped" || bad "test-only" "$out"

# Go fixture with an HTTP route that reaches a changed helper
mkgo() {
  mkrepo $1; gomod $1; mkdir -p $1/cmd/srv
  cat > $1/cmd/srv/main.go <<'GO'
package main

import "net/http"

func helper() string { return "v1" }

func hook(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte(helper())) }

func main() {
	http.HandleFunc("/hook/", hook)
	_ = http.ListenAndServe(":0", nil)
}
GO
  commit $1 base; git -C $1 branch base
}

# 2. happy path + --impact off
D=$T/happy; mkgo $D; sed -i '' 's/"v1"/"v2"/' $D/cmd/srv/main.go; commit $D change
run $D MEGAI_CACHE_DIR=$CACHE
if [[ $rc == 0 && "$out" == *"impact: included"* ]] && grep -q '^## Impact (computed call graph; informational)' "$pkt" && grep -q 'cmd/srv.helper.*reached from' "$pkt" && grep -q '/hook/ → cmd/srv.hook → cmd/srv.helper' "$pkt"; then ok "Go route: helper reached from /hook/"; else bad "happy" "$out $(grep -A8 '^## Impact' "$pkt" 2>/dev/null)"; fi
out=$(cd $D && node "$R" --base base --packet-only --impact off 2>&1); [[ "$out" == *"impact: off"* ]] && ok "--impact off" || bad "--impact off" "$out"
out=$(cd $D && node "$R" --base base --packet-only --impact maybe 2>&1); [[ $? == 2 ]] && ok "--impact bad value exits 2" || bad "--impact bad value" "$out"

# 3. no toolchain (empty cache, go not on PATH)
NB=$T/nodebin; mkdir -p $NB; ln -s "$(command -v node)" $NB/node
run $D MEGAI_CACHE_DIR=$T/emptycache PATH=$NB:/usr/bin:/bin
[[ $rc == 0 && "$out" == *"impact: unavailable (no Go toolchain on PATH)"* ]] && grep -q '^Impact: unavailable (no Go toolchain on PATH)' "$pkt" && ok "no toolchain: unavailable note, exit 0" || bad "no toolchain" "$out"

# 4. no cache: builds into an empty cache dir, then reuses it
run $D MEGAI_CACHE_DIR=$T/newcache
n=$(ls $T/newcache 2>/dev/null | grep -c '^megai-blast-')
[[ $rc == 0 && "$out" == *"impact: included"* && $n == 1 ]] && ok "no cache: built once into empty cache" || bad "no cache" "$out n=$n"

# 5. compile error in the changed package: nothing analysed -> unavailable with the reason
D=$T/broken; mkgo $D; printf 'package main

func broken() int { return "x" }
' > $D/cmd/srv/broken.go; commit $D change
run $D MEGAI_CACHE_DIR=$CACHE
[[ $rc == 0 ]] && grep -q '^Impact: unavailable (changed packages do not type-check: example.com/fx/cmd/srv)' "$pkt" && ok "type error: Impact unavailable with reason, exit 0" || bad "type error" "$out"
D=$T/syntax; mkgo $D; printf 'package main

func broken( {
' > $D/cmd/srv/broken.go; commit $D change
run $D MEGAI_CACHE_DIR=$CACHE
[[ $rc == 0 ]] && grep -q '^Impact: unavailable (' "$pkt" && ok "syntax error: $(grep '^Impact:' "$pkt" | cut -c1-90)" || bad "syntax error" "$out $(grep -A4 '^## Impact' "$pkt")"
# 5b. one broken package, one healthy: partial section that names the unanalysed lines
D=$T/partial; mkgo $D; mkdir -p $D/lib; printf 'package lib

func X() int { return "x" }
' > $D/lib/x.go; sed -i '' 's/"v1"/"v4"/' $D/cmd/srv/main.go; commit $D change
run $D MEGAI_CACHE_DIR=$CACHE
[[ $rc == 0 ]] && grep -q 'cmd/srv.helper.*reached from' "$pkt" && grep -q 'impact unknown: lib/x.go' "$pkt" && ok "partial: healthy package traced, broken one listed" || bad "partial" "$(grep -A8 '^## Impact' "$pkt")"

# 5c. offline: empty module cache. Building blast fails -> unavailable; a repo needing a module -> unavailable.
EM=$T/emptymod; mkdir -p $EM
run $T/happy MEGAI_CACHE_DIR=$T/emptycache2 GOMODCACHE=$EM
[[ $rc == 0 ]] && grep -q '^Impact: unavailable (build failed offline' "$pkt" && ok "empty module cache: blast build unavailable, exit 0" || bad "empty modcache build" "$out"
D=$T/dep; mkgo $D; printf 'module example.com/fx

go 1.22

require golang.org/x/text v0.3.8
' > $D/go.mod; mkdir -p $D/lib; printf 'package lib

import "golang.org/x/text/language"

func T() string { return language.English.String() }
' > $D/lib/t.go; commit $D dep
run $D MEGAI_CACHE_DIR=$CACHE GOMODCACHE=$EM
[[ $rc == 0 ]] && grep -q '^Impact: unavailable (' "$pkt" && ok "missing module, GOPROXY=off: $(grep '^Impact:' "$pkt" | cut -c1-100)" || bad "missing module" "$out $(grep -A6 '^## Impact' "$pkt")"
[[ -z "$(find $EM -name "*.zip" -o -name "*.mod" -path "*download*" | head -1)" ]] && ok "nothing downloaded into the empty module cache ($(find $EM -maxdepth 3 | tr "\n" " " | cut -c1-120))" || bad "download" "$(ls $EM)"

# 6. timeout
D=$T/happy
run $D MEGAI_CACHE_DIR=$CACHE MEGAI_BLAST_TIMEOUT_MS=1
[[ $rc == 0 && "$out" == *"impact: unavailable (megai-blast stopped after 0.001s)"* ]] && ok "timeout: unavailable note, exit 0" || bad "timeout" "$out"

# 7. redaction: a secret-looking route pattern never reaches the packet
D=$T/secret; mkgo $D; sed -i '' 's#"/hook/"#"/hook/sk-live_ABCDEFGHIJKLMNOPQRSTUVWX/"#; s/"v1"/"v3"/' $D/cmd/srv/main.go; commit $D change
run $D MEGAI_CACHE_DIR=$CACHE
if [[ $rc == 0 ]] && grep -q '^## Impact' "$pkt" && ! grep -q 'sk-live_ABCDEFGHIJKLMNOPQRSTUVWX' "$pkt" && [[ "$out" != *ABCDEFGHIJ* ]]; then ok "redaction: secret-looking route redacted in packet and console"; else bad "redaction" "$(grep -n 'sk-live' "$pkt")"; fi

# 8. repo with diff.noprefix still maps changed lines
D=$T/happy; git -C $D config diff.noprefix true
run $D MEGAI_CACHE_DIR=$CACHE
grep -q 'cmd/srv.helper.*reached from' "$pkt" && ok "diff.noprefix repo: changes still mapped" || bad "noprefix" "$out"

# 9. environment allowlist: a planted binary that prints its environment sees no caller secrets
FC=$T/fakecache; mkdir -p $FC
H=$(node -e "const {createHash}=require('crypto'),fs=require('fs');const d=process.argv[1];const h=createHash('sha256');for(const f of ['main.go','go.mod','go.sum'])h.update(f+'\0').update(fs.readFileSync(d+'/'+f));console.log(h.digest('hex').slice(0,16))" "$HERE/blast")
printf '#!/bin/sh
env | sort
' > $FC/megai-blast-$H; chmod +x $FC/megai-blast-$H
run $T/happy MEGAI_CACHE_DIR=$FC OPENAI_API_KEY_FAKE=zzzfakevalue123 MY_PROVIDER_TOKEN=yyyfakevalue456
if [[ $rc == 0 ]] && grep -q '^GOPROXY=off' "$pkt" && grep -q '^CGO_ENABLED=0' "$pkt" && ! grep -q 'zzzfakevalue123\|yyyfakevalue456\|OPENAI_API_KEY_FAKE' "$pkt"; then ok "env allowlist: caller variables not passed to blast"; else bad "env allowlist" "$(grep -A12 '^## Impact' "$pkt" | head -14)"; fi

# 10. load deadline: go list is stopped by blast itself
(cd $T/happy && "$CACHE/megai-blast-$H" --dir . --load-timeout 1ns >/dev/null 2>$T/lt.err); lrc=$?
[[ $lrc == 2 ]] && grep -q 'context deadline exceeded' $T/lt.err && ok "load deadline: exit 2 ($(head -c 80 $T/lt.err))" || bad "load deadline" "rc=$lrc $(cat $T/lt.err)"

# 11. a group/world-writable binary cache is never executed from
WC=$T/opencache; mkdir -p $WC; chmod 777 $WC
run $T/happy MEGAI_CACHE_DIR=$WC
[[ $rc == 0 ]] && grep -q "^Impact: unavailable (.*is not owned by this user or is group/world-writable)" "$pkt" && ok "writable cache folder refused" || bad "writable cache" "$out"

# 12. our own binary built under umask 002 (0775) is tightened to 0755 and used, not refused
LC=$T/loosecache; mkdir -p $LC; chmod 700 $LC; cp "$CACHE/megai-blast-$H" $LC/; chmod 775 $LC/megai-blast-$H
run $T/happy MEGAI_CACHE_DIR=$LC
m=$(stat -f %Lp $LC/megai-blast-$H)
[[ $rc == 0 && "$out" == *"impact: included"* && $m == 755 ]] && ok "loose-mode binary tightened to 755 and used" || bad "loose binary" "$out mode=$m"

echo "passed $pass, failed $failn"
[[ $failn == 0 ]]
