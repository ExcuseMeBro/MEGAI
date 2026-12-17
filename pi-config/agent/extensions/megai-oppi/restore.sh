#!/bin/sh
# Fresh restore of this extension only; never overwrite a runtime or its settings.
set -eu
umask 077
cd "$(dirname "$0")"
agent="${HOME:?}/.pi/agent"
mkdir -p "$agent/extensions"
dest="$agent/extensions/megai-oppi"
for old in "$dest" "$agent/extensions/megai-image-label"; do
  if [ -e "$old" ] || [ -L "$old" ]; then
    echo "Move $old to a private backup before restoring." >&2
    exit 1
  fi
done
mkdir "$dest"
cp README.md index.test.mjs restore.sh "$dest/"
cp index.ts "$dest/"
