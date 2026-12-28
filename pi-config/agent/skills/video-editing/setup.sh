#!/bin/bash
# Per-user runtime. Never install into the repository, the skill or system Python.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
root="$HOME/.local/share/megai-video"
case "${1:-}" in ""|--speech|--all) ;; *) echo 'usage: bash setup.sh [--speech|--all]' >&2; exit 2;; esac
for cmd in uv ffmpeg ffprobe; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd on PATH" >&2; exit 1; }
done
mkdir -p "$root"
py="$root/.venv/bin/python"
if [[ ! -x "$py" ]]; then uv venv --no-config --python 3.12 "$root/.venv"; fi
uv pip install --no-config --python "$py" --index-url https://pypi.org/simple \
    --only-binary :all: --no-deps -r "$here/requirements.txt"
uv pip check --no-config --python "$py"
if [[ -n "${1:-}" ]]; then
    model="$root/ggml-small-q5_1.bin"
    sha=ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb
    verify() { printf '%s  %s\n' "$sha" "$1" | shasum -a 256 -c -; }
    if [[ -e "$model" ]]; then
        verify "$model"
    else
        part=$(mktemp "$root/.model.XXXXXX")
        trap 'rm -f "$part"' EXIT
        curl -fLsS --proto '=https' --max-time 110 --max-filesize 190085487 -o "$part" \
            https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small-q5_1.bin
        verify "$part"
        ln "$part" "$model"
    fi
fi
if [[ "${1:-}" == --all ]]; then "$py" -B "$here/library.py" --install all; fi
printf 'Video Python: %s\n' "$py"
