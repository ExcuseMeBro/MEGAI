"""Local speech → editable [word, start seconds, end seconds] JSON for reel.py and CineCode."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np
from pywhispercpp.model import Model

from reel import LOCAL, probe


def transcribe(source, language):
    model = Path.home() / ".local/share/megai-video/ggml-small-q5_1.bin"
    if not model.is_file():
        raise ValueError("Missing offline model. Run bash setup.sh --speech first.")
    duration, tracks = probe(source)
    if "audio" not in tracks:
        raise ValueError("No audio stream")
    engine = Model(str(model), language=language, n_threads=3, token_timestamps=True,
                   split_on_word=True, max_len=1, print_progress=False,
                   redirect_whispercpp_logs_to=None, context_params={"use_gpu": False})
    pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", *LOCAL, "-i", source,
                                   "-map", "0:a:0", "-af",
                                   "asetpts=PTS-STARTPTS,aresample=16000:async=1:first_pts=0",
                                   "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
    samples = np.frombuffer(pcm, dtype=np.float32)
    if not samples.size or not np.max(np.abs(samples)) > 0.0001:
        raise ValueError("Empty or silent audio")
    # Keep leading container silence out of Whisper's first token. Convert
    # sample-relative timestamps back to the same source clock as the edit.
    offset = tracks["audio"]
    words = []
    for seg in engine.transcribe(samples):
        start = max(0, offset + seg.t0 / 100)
        end = min(duration, offset + seg.t1 / 100)
        if seg.text.strip() and 0 <= start < end:
            words.append([seg.text.strip(), start, end])
    if not words:
        raise ValueError("No timed speech found")
    return words


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lang", choices=["auto", *Model.available_languages()], default="auto")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new transcript path")
    try:
        result = transcribe(args.source.resolve(strict=True), args.lang)
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
        print(f"{len(result)} timed pieces — {args.output}")
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Transcription failed: {error}\n")
