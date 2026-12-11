#!/bin/bash
set -eu
if [ "${1:-}" != isolated ]; then
  exec /usr/bin/env -i PATH=/usr/bin:/bin:/opt/homebrew/bin /bin/bash "$0" isolated
fi
tool="$(cd "$(dirname "$0")/.." && pwd)/bin/factory"
tmp=$(mktemp -d)
export HOME=$tmp GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
trap 'python3 -c "import shutil,sys;shutil.rmtree(sys.argv[1])" "$tmp"' EXIT
cd "$tmp"
no() { if "$tool" "$@" > /dev/null 2>&1; then echo "unexpected success: $*"; exit 1; fi; }
reason() {
  local expected=$1; shift
  if "$tool" "$@" > "$tmp/err" 2>&1; then exit 1; fi
  grep -Fq "$expected" "$tmp/err" || exit 1
}
git init -q --bare -b dev hub
git clone -q hub mac
cd mac
echo base > doc
git add doc
git commit -qm base
test "$(git remote get-url --push origin)" = "$tmp/hub"
git push -q origin dev
base=$(git rev-parse HEAD)
no save dev "$base"
git switch -qc task/one
echo v1 > doc
no save task/one "$base"
git commit -qam v1
a=$(git rev-parse HEAD)
no save task/one "$base"
no save task/other "$a"
no show task/../dev
no resume task/one "$a"
git config status.showUntrackedFiles no
touch untracked
reason "Uncommitted" save task/one "$a"
rm untracked
git init -q --bare "$tmp/hub "
git remote set-url --push origin "$tmp/hub "
reason "Expected one matching" save task/one "$a"
test -z "$(git --git-dir="$tmp/hub " for-each-ref)"
git config --unset remote.origin.pushurl
git config --add remote.origin.fetch '+refs/heads/task/one:refs/heads/dev'
no save task/one "$a"
test "$(git rev-parse refs/heads/dev)" = "$base"
test -z "$(git --git-dir=../hub for-each-ref refs/heads/task/one)"
git config --unset-all remote.origin.fetch ':refs/heads/dev$'
git branch "$a" "$base"
"$tool" save task/one "$a"
test "$(git --git-dir=../hub rev-parse refs/heads/task/one)" = "$a"
git clone -q ../hub ../linux
cd ../linux
test "$("$tool" show task/one)" = "task/one $a"
no resume task/one "$base"
git config remote.origin.fetch '+refs/heads/task/*:refs/heads/task/*'
git branch task/one "$base"
reason "Existing local" resume task/one "$a"
test "$(git rev-parse refs/heads/task/one)" = "$base"
git branch -m task/one held
"$tool" resume task/one "$a"
no resume task/one "$a"
test "$(git rev-parse HEAD)" = "$base"
cd "$HOME/.local/state/factory/worktrees/one-${a:0:12}"
test "$(git rev-parse HEAD)" = "$a"
echo v2 > doc
git commit -qam v2
b=$(git rev-parse HEAD)
"$tool" save task/one "$b"
cd "$HOME/mac"
echo stale > doc
git commit -qam stale
no save task/one "$(git rev-parse HEAD)"
test "$("$tool" show task/one)" = "task/one $b"
test "$(git --git-dir=../hub rev-parse dev)" = "$base"
git remote set-url --push origin ../linux
no save task/one "$(git rev-parse HEAD)"
printf 'one' | reason "FileNotFoundError" start one
test ! -d "$HOME/.local/state/factory/requests/one"
mkdir -p "$HOME/.local/bin"
printf '%s\n' '#!/bin/bash' 'echo called >>"$HOME/calls"' 'exit "${RC:-0}"' > "$HOME/.local/bin/t3"
chmod 700 "$HOME/.local/bin/t3"
reason "Expected one nonempty" start one </dev/null
test ! -e "$HOME/calls"
printf 'one' | "$tool" start one
printf 'one' | reason "already claimed" start one
printf 'two' | RC=1 no start two
printf 'two' | reason "already claimed" start two
test "$(wc -l < "$HOME/calls")" -eq 2
python3 - "$tool" <<'PY'
import concurrent.futures as f, sys, subprocess as s
def attempt(i):
    return s.run([sys.argv[1], "start", "race"], input=b"race", stderr=s.PIPE).returncode
with f.ThreadPoolExecutor(2) as pool:
    assert sorted(pool.map(attempt, range(2))) == [0,1]
PY
test "$(wc -l < "$HOME/calls")" -eq 3
echo "PASS isolated Mac -> linux -> stale Mac; dev unchanged, conflicts refused"
