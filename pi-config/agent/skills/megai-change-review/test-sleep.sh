#!/bin/bash
# End-to-end check of the reviewer timer (megai#1731) with a fake `pi` (MEGAI_REVIEW_PI):
# 1. a reviewer that answers is reported normally;
# 2. a hung reviewer is stopped after --timeout-min of awake time, without a retry;
# 3. a hung reviewer whose review.mjs was frozen (SIGSTOP, like a sleeping Mac) for longer than
#    the sleep gap is stopped by the timer and gets exactly one fresh attempt, which answers.
# Takes about 3.5 minutes (two 1-minute timeouts). Run: bash test-sleep.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
R=$HERE/review.mjs
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pass=0; failn=0
ok() { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1 :: $2"; failn=$((failn+1)); }

cat > "$T/pi" <<'PI'
#!/bin/bash
for a in "$@"; do [[ $a == --list-models ]] && { echo "fake reviewer"; exit 0; }; done
n=$(( $(cat "$FAKE_COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_COUNT"
mode=${FAKE_MODES%%,*}; [[ $n -ge 2 ]] && mode=${FAKE_MODES##*,}
if [[ $mode == hang ]]; then exec sleep 600; fi
printf 'Risk: Low\n\n## Change stack\n- a\n\n## Blast radius\n- none\n\n## Findings\n### none\n\nVerdict: ship\n'
PI
chmod +x "$T/pi"

D=$T/repo; mkdir -p "$D"; git -C "$D" init -q -b dev; git -C "$D" config user.email t@t; git -C "$D" config user.name t
echo a > "$D/a.txt"; git -C "$D" add -A; git -C "$D" commit -qm base; git -C "$D" branch base
echo b >> "$D/a.txt"; git -C "$D" commit -qam change
review() { (cd "$D" && MEGAI_REVIEW_PI="$T/pi" FAKE_COUNT="$T/count" node "$R" --base base --model fake/reviewer --timeout-min 1 --impact off "$@" > "$T/out" 2>&1); }

rm -f "$T/count"; FAKE_MODES=ok,ok review; rc=$?
[[ $rc == 0 && $(cat "$T/count") == 1 ]] && grep -q 'verdict: ship' "$T/out" && ok "answering reviewer: one attempt, exit 0" || bad "answering reviewer" "rc=$rc $(cat "$T/out")"

rm -f "$T/count"; start=$SECONDS; FAKE_MODES=hang,ok review; rc=$?; took=$((SECONDS-start))
[[ $rc == 2 && $(cat "$T/count") == 1 && $took -ge 60 && $took -lt 120 ]] && ! grep -q 'fresh attempt' "$T/out" && ok "hung reviewer without sleep: stopped after ${took}s, no retry" || bad "hung reviewer" "rc=$rc took=$took count=$(cat "$T/count") $(cat "$T/out")"

rm -f "$T/count"; start=$SECONDS
(export FAKE_MODES=hang,ok; review) & runner=$!
for _ in $(seq 50); do node_pid=$(pgrep -f "node $R" | head -1); [[ -n $node_pid ]] && break; sleep 0.2; done
sleep 3; kill -STOP "$node_pid"; sleep 40; kill -CONT "$node_pid"
wait $runner; rc=$?; took=$((SECONDS-start))
# 3 s + 40 s frozen + 60 s awake: a timer that counted the frozen span would stop it near 60 s.
[[ $rc == 0 && $(cat "$T/count") == 2 && $took -ge 95 ]] && grep -q 'fresh attempt' "$T/out" && grep -q 'verdict: ship' "$T/out" && ok "reviewer frozen 40s (sleep): retried once, report ok after ${took}s" || bad "frozen reviewer" "rc=$rc took=$took count=$(cat "$T/count" 2>/dev/null) $(cat "$T/out")"

echo "passed $pass, failed $failn"; [[ $failn == 0 ]]
