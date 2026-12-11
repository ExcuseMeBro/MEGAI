#!/bin/bash
# End-to-end check of the reviewer timer (megai#1731) with a fake `pi` (MEGAI_REVIEW_PI):
# 1. a reviewer that answers is reported normally, in one attempt;
# 2. a hung reviewer that printed a ship report, ignores TERM's group and leaves a descendant
#    holding its stdout is stopped after --timeout-min of awake time (2 test minutes of 3 s: a
#    regression that ignores --timeout-min ends at 3 s and fails the took >= 6 checks), the wrapper does not wait
#    for that descendant, and the review exits 4 (a timed-out attempt never approves), no retry;
# 2b. a reviewer that prints a ship report and exits at once while a descendant keeps its stdout
#    open is settled at the deadline instead of waiting for that descendant;
# 3. the same hung reviewer after a sleep is stopped and gets exactly one fresh attempt, which
#    answers; 4. a reviewer whose provider refuses the request (429 quota) gets exactly one
#    attempt with --fallback-model, and the output names both (megai#1790). Sleep is simulated by a preload that moves the wall clock (Date.now) one hour ahead
#    of the monotonic clock three seconds in (half the 6 s deadline), which is what a sleeping Mac looks like to Node.
# Timer knobs are scaled down by env (6 s deadline, 250 ms tick, 1.5 s grace): about 25 s. Run: bash test-sleep.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
R=$HERE/review.mjs
T=$(mktemp -d)
cleanup() { [[ -f $T/count.orphans ]] && xargs kill < "$T/count.orphans" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
pass=0; failn=0
ok() { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1 :: $2"; failn=$((failn+1)); }

cat > "$T/pi" <<'PI'
#!/bin/bash
for a in "$@"; do [[ $a == --list-models ]] && { printf 'provider model\n'; [[ -n ${FAKE_NO_PRIMARY:-} ]] || echo 'fake reviewer'; echo 'fake other'; echo 'fake vendor/sub'; echo 'openai-codex gpt-6.2-sol'; exit 0; }; done
n=$(( $(cat "$FAKE_COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_COUNT"
prev=; for a in "$@"; do [[ $prev == --model ]] && echo "$a" >> "$FAKE_COUNT.models"; prev=$a; done
mode=${FAKE_MODES%%,*}; [[ $n -ge 2 ]] && mode=${FAKE_MODES##*,}
if [[ $mode == quota ]]; then
  echo '429: {"type":"GoUsageLimitError","message":"usage limit reached (weekly)"}' >&2; exit 1
fi
if [[ $mode == leave ]]; then
  sleep 600 & echo $! >> "$FAKE_COUNT.orphans"; exit 0
fi
if [[ $mode == hang ]]; then
  printf 'Risk: Low\n\n## Change stack\n- a\n\n## Blast radius\n- none\n\n## Findings\n### none\n\nVerdict: ship\n'
  sleep 600 & echo $! >> "$FAKE_COUNT.orphans"; trap 'exit 0' TERM; wait; exit 0
fi
printf 'Risk: Low\n\n## Change stack\n- a\n\n## Blast radius\n- none\n\n## Findings\n### none\n\nVerdict: ship\n'
PI
chmod +x "$T/pi"
cat > "$T/sleep-jump.mjs" <<'JS'
const real = Date.now.bind(Date);
const start = real();
Date.now = () => { const t = real(); return t - start > 3_000 ? t + 3_600_000 : t; };
JS

D=$T/repo; mkdir -p "$D"; git -C "$D" init -q -b dev; git -C "$D" config user.email t@t; git -C "$D" config user.name t
echo a > "$D/a.txt"; git -C "$D" add -A; git -C "$D" commit -qm base; git -C "$D" branch base
echo b >> "$D/a.txt"; git -C "$D" commit -qam change
# Bounded: a review that does not end within 25 s is killed and fails its check.
review() {
  rm -f "$T/count" "$T/count.models"; start=$SECONDS
  (cd "$D" || exit 1
   if [[ -n ${NO_SESSION:-} ]]; then unset PI_PROVIDER PI_MODEL PI_REASONING_LEVEL
   else export PI_PROVIDER=fake PI_MODEL="${TEST_MODEL:-reviewer}" PI_REASONING_LEVEL=high; fi
   MEGAI_REVIEW_PI="$T/pi" MEGAI_REVIEW_MINUTE_MS=3000 MEGAI_REVIEW_TICK_MS=250 MEGAI_REVIEW_KILL_GRACE_MS=1500 FAKE_COUNT="$T/count" node "$R" --base base --timeout-min 2 --impact off "$@" > "$T/out" 2>&1) & local pid=$!
  ( sleep 25; kill $pid 2>/dev/null ) & local dog=$!
  wait $pid; rc=$?; kill $dog 2>/dev/null; wait $dog 2>/dev/null; took=$((SECONDS-start))
}

mkdir -p "$D/~/custom-pi"
echo '{"defaultProvider":"fake","defaultModel":"other"}' > "$D/~/custom-pi/settings.json"
NO_SESSION=1 PI_CODING_AGENT_DIR='~/custom-pi' FAKE_MODES=ok review
[[ $rc == 2 && ! -s "$T/count" ]] && grep -q 'pass --model' "$T/out" && ok "no session: never use repository or Pi defaults" || bad "unknown session" "rc=$rc $(cat "$T/out")"
TEST_MODEL=vendor/sub FAKE_MODES=ok review
[[ $rc == 0 && $(cat "$T/count.models") == fake/vendor/sub:high ]] && ok "namespaced model inherited" || bad "namespaced model" "rc=$rc $(cat "$T/out")"

FAKE_MODES=ok,ok review
[[ $rc == 0 && $(cat "$T/count") == 1 && $(cat "$T/count.models") == fake/reviewer:high ]] && grep -q 'verdict: ship' "$T/out" && ok "answering reviewer: one attempt, exit 0" || bad "answering reviewer" "rc=$rc $(cat "$T/out")"

FAKE_MODES=hang,ok review
[[ $rc == 4 && $(cat "$T/count") == 1 && $took -ge 6 && $took -lt 12 ]] && grep -q 'reviewer timed out' "$T/out" && ! grep -q 'fresh attempt' "$T/out" && ok "hung reviewer without sleep: stopped after ${took}s, fails despite its ship report, no retry" || bad "hung reviewer" "rc=$rc took=$took count=$(cat "$T/count") $(cat "$T/out")"

FAKE_MODES=leave,ok review
[[ $rc == 4 && $(cat "$T/count") == 1 && $took -ge 6 && $took -lt 12 ]] && ok "reviewer gone, descendant holding stdout: settled at the deadline after ${took}s" || bad "orphan-held pipe" "rc=$rc took=$took $(cat "$T/out")"

NODE_OPTIONS="--import $T/sleep-jump.mjs" FAKE_MODES=hang,ok review
[[ $rc == 0 && $(cat "$T/count") == 2 && $took -ge 6 && $took -lt 12 ]] && grep -q 'after the Mac slept 6[0-9] min' "$T/out" && grep -q 'verdict: ship' "$T/out" && ok "hung reviewer after a sleep: retried once, report ok after ${took}s" || bad "slept reviewer" "rc=$rc took=$took count=$(cat "$T/count") $(cat "$T/out")"

FAKE_MODES=quota,ok review --model fake/reviewer --fallback-model fake/other
[[ $rc == 0 && $(cat "$T/count") == 2 && $(tr '\n' ' ' < "$T/count.models") == "fake/reviewer fake/other " ]] && grep -q 'fake/reviewer unavailable (usage limit reached (weekly)); one attempt with fake/other' "$T/out" && grep -q 'reviewer: fake/other' "$T/out" && ok "provider quota: one attempt on the fallback model, named in the output" || bad "provider quota fallback" "rc=$rc models=$(cat "$T/count.models" 2>/dev/null) $(cat "$T/out")"

FAKE_MODES=quota,quota review
[[ $rc == 2 && $(cat "$T/count") == 1 ]] && grep -q 'no fallback model' "$T/out" && grep -q 'reviewer stderr: 429' "$T/out" && ok "provider quota without fallback: exit 2 with the provider's message, no retry" || bad "provider quota no fallback" "rc=$rc $(cat "$T/out")"

FAKE_NO_PRIMARY=1 FAKE_MODES=ok,ok review
[[ $rc == 2 && ! -s "$T/count" ]] && grep -q 'no listed fallback' "$T/out" && ok "unlisted model: no automatic switch" || bad "implicit fallback" "rc=$rc $(cat "$T/out")"

# 5. primary model not listed (no login) but the fallback is: the fallback reviews, named in the output.
FAKE_NO_PRIMARY=1 FAKE_MODES=ok,ok review --model fake/reviewer --fallback-model fake/other
[[ $rc == 0 && $(tr '\n' ' ' < "$T/count.models") == "fake/other " ]] && grep -q 'fake/reviewer not available' "$T/out" && ok "unlisted primary: one attempt on the listed fallback" || bad "unlisted primary" "rc=$rc models=$(cat "$T/count.models" 2>/dev/null) $(cat "$T/out")"
# 6. a stalled git archive during setup ends with exit 4 inside the setup deadline, before any reviewer run.
mkdir -p "$T/slowbin"; REALGIT=$(command -v git)
printf '#!/bin/bash\nfor a in "$@"; do [[ $a == archive ]] && exec sleep 600; done\nexec %s "$@"\n' "$REALGIT" > "$T/slowbin/git"; chmod +x "$T/slowbin/git"
PATH="$T/slowbin:$PATH" MEGAI_REVIEW_SETUP_TIMEOUT_MS=3000 FAKE_MODES=ok,ok review
[[ $rc == 4 && $took -lt 30 && ! -s "$T/count" ]] && grep -q 'setup timed out after 3s (git archive)' "$T/out" && ok "stalled setup git: exit 4 after ${took}s, no reviewer run" || bad "stalled setup" "rc=$rc took=$took $(cat "$T/out")"
echo "passed $pass, failed $failn"; [[ $failn == 0 ]]
