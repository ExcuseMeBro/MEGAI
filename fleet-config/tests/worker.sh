#!/bin/bash
# Isolate replacement refs from the real clone. The stub inspects the payload, never runs it.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'python3 -c "import shutil,sys;shutil.rmtree(sys.argv[1])" "$tmp"' EXIT
export HOME=$tmp
mkdir -p "$tmp"/{scripts,.local/bin,.config/megai-factory,PROJECTS}
cp "$root/fleet-config/macos/OpenBot/Agents/Ursa/scripts/factory-check" "$tmp/scripts/"
echo private-host > "$tmp/.config/megai-factory/worker-name"
git clone -q --local --no-checkout "$root" "$tmp/PROJECTS/MEGAI"
cd "$tmp/PROJECTS/MEGAI"
tree=992ad0140fe6a52e26f05b2d9ffcafe58527526e:pi-config/agent/skills/megai-change-review
git cat-file blob "$tree/review-core.test.mjs" > "$tmp/wanted"
git replace "$(git rev-parse "$tree/review-core.test.mjs")" "$(echo substitute | git hash-object -w --stdin)"
printf '%s\n' '#!/bin/bash' 'set -eu' \
  'tar -xf - -C "$HOME" review-core.test.mjs' \
  'd=${@: -2:1}' 'echo "host=private-host os=Linux node=v26 sha256=$d"' \
  'echo private-host >&2' 'echo "# tests 12"' 'echo "# pass 12"' 'echo "# fail 0"' \
  'python3 -c "import uuid;print(\"run=\" + str(uuid.uuid4()))"' > "$tmp/.local/bin/worker"
chmod +x "$tmp/.local/bin/worker"
request=0123456789abcdef0123456789abcdef
"$tmp/scripts/factory-check" "$request" > "$tmp/log" 2>&1
cmp "$tmp/wanted" "$tmp/review-core.test.mjs"
cmp "$tmp/state/factory-last" "$tmp/log"
grep -q " request=$request$" "$tmp/log"
if grep -q private-host "$tmp/log"; then exit 1; fi
echo 'PASS pinned worker bytes, private output and request binding'
