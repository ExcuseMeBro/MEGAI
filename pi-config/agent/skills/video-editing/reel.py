"""Build a local, editable 30 fps cut with optional source-timed captions."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from imageio_ffmpeg import get_ffmpeg_exe

FPS = 30
SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
LOCAL = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi,mpegts,webm,mp4,wav,mp3,flac,aiff"]


def probe(path, expected_frames=None):
    if not path.is_file():
        raise ValueError("Expected a local media file")
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", *LOCAL, *(["-count_frames"] if expected_frames else []),
        "-show_entries", "format=duration,start_time:stream=codec_type,start_time,nb_read_frames",
        "-of", "json", path]))
    if expected_frames:
        frames = [s.get("nb_read_frames") for s in data["streams"] if s["codec_type"] == "video"]
        if frames != [str(expected_frames)]:
            raise ValueError(f"Incomplete picture: expected {expected_frames} frames, decoded {frames}")
    origin = float(data["format"].get("start_time", 0))
    tracks = {}
    for stream in data["streams"]:
        tracks.setdefault(stream["codec_type"], float(stream.get("start_time", origin)) - origin)
    duration = float(data["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Missing media duration")
    return duration, tracks


def schedule(ranges, duration):
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 256:
        raise ValueError("Expected 1–256 keep intervals")
    cuts = []
    cursor = 0
    for pair in ranges:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Expected pairs of start and end times")
        start, end = map(float, pair)
        if not 0 <= start < end <= duration + 0.001:
            raise ValueError(f"Invalid range {start}:{end} for {duration:g} s")
        # A contiguous split isn't a replay: avoid repeating a word at the seam.
        if cuts and cuts[-1][1] == start:
            start, _, _, previous = cuts.pop()
            cursor -= previous
        frames = round((end - start) * FPS)
        if not frames:
            raise ValueError("Clip is shorter than one frame")
        cuts.append((start, end, cursor / FPS, frames))
        cursor += frames
    return cuts


def clock(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return f"{minutes // 60:02}:{minutes % 60:02}:{ms // 1000:02},{ms % 1000:03}"


def captions(path, cuts):
    words = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        if isinstance(item, dict):
            item = [item["word"], item["start"], item["end"]]
        text, start, end = item
        # Only plain speech, never subtitle styling or control sequences.
        text = " ".join(text.translate(str.maketrans("", "", "{}<>\\")).split())
        start, end = float(start), float(end)
        if not text or not 0 <= start < end or not math.isfinite(end):
            raise ValueError("Invalid word or time in transcript")
        words.append((start, end, text))
    words.sort()
    cues = []
    for a, b, offset, frames in cuts:
        for start, end, text in words:
            if end <= a or start >= b:
                continue
            first = offset + max(0, start - a)
            last = offset + min(end - a, b - a, frames / FPS)
            if last - first < 0.001:
                continue
            if (cues and 0 <= first - cues[-1][1] <= 0.35 and last - cues[-1][0] <= 2.5
                    and len(cues[-1][2]) + len(text) < 32):
                cues[-1] = (cues[-1][0], last, cues[-1][2] + " " + text)
            else:
                cues.append((first, last, text))
    if not cues:
        raise ValueError("No speech overlaps this cut; omit --words for a silent passage")
    return "".join(f"{i}\n{clock(a)} --> {clock(b)}\n{text}\n\n"
                   for i, (a, b, text) in enumerate(cues, 1))


def render(args):
    source = args.source.resolve(strict=True)
    duration, tracks = probe(source)
    if "video" not in tracks:
        raise ValueError("No video stream")
    ranges = [v.split(":") for v in args.clip] if args.clip else [[0, duration]]
    plan = json.loads(args.plan.read_text()) if args.plan else {}
    if args.plan:
        ranges = plan["keep"]
    aspect = args.aspect or plan.get("aspect", "source")
    if aspect not in ("source", *SIZES):
        raise ValueError("Unknown aspect in plan")
    cuts = schedule(ranges, duration)
    audio = "audio" in tracks
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        draft = Path(tmp)
        cmd = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-n"]
        filters, labels = [], []
        for i, (a, b, _, frames) in enumerate(cuts):
            seconds = frames / FPS
            cmd.extend(["-ss", f"{a:.6f}", "-t", f"{b-a:.6f}", "-threads", "2", *LOCAL, "-i", str(source)])
            # FFmpeg's input seek defines t=0 for both streams. Resetting each to
            # its own first packet would move a late microphone track early.
            filters.append(f"[{i}:v:0]fps={FPS}:start_time=0,tpad=stop_mode=clone:stop=1,"
                           f"trim=end_frame={frames}[v{i}]")
            labels.append(f"[v{i}]")
            if audio:
                filters.append(f"[{i}:a:0]aresample=48000:async=1:first_pts=0,apad,"
                               f"atrim=duration={seconds:.6f}[a{i}]")
                labels.append(f"[a{i}]")
        filters.append("".join(labels) + f"concat=n={len(cuts)}:v=1:a={int(audio)}[joined]" +
                       ("[audio]" if audio else ""))
        size = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        if aspect != "source":
            w, h = SIZES[aspect]
            size = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        finish = f"[joined]{size},setsar=1"
        if args.words:
            (draft / "captions.srt").write_text(captions(args.words, cuts), encoding="utf-8")
            finish += ",subtitles=captions.srt:force_style='FontSize=16,MarginV=36,Outline=2'"
        filters.append(finish + "[video]")
        cmd.extend(["-filter_complex_threads", "2", "-filter_complex", ";".join(filters), "-map", "[video]"])
        if audio:
            cmd.extend(["-map", "[audio]", "-c:a", "aac"])
        cmd.extend(["-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-crf", "18",
                    "-movflags", "+faststart", "reel.mp4"])
        subprocess.run(cmd, cwd=draft, check=True)
        total = sum(c[3] for c in cuts)
        length, streams = probe(draft / "reel.mp4", total)
        if audio != ("audio" in streams) or abs(length - total / FPS) > 0.05:
            raise ValueError("Export stream or timing mismatch")
        plan = {"keep": [[a, b] for a, b, _, _ in cuts], "aspect": aspect, "fps": FPS}
        (draft / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        args.output.mkdir(mode=0o700)
        for file in draft.iterdir():
            file.rename(args.output / file.name)
    print(args.output / "reel.mp4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="a NEW directory")
    parser.add_argument("--aspect", choices=["source", *SIZES])
    select = parser.add_mutually_exclusive_group()
    select.add_argument("--clip", action="append", metavar="IN:OUT", help="seconds, repeat in edit order")
    select.add_argument("--plan", type=Path, help="approved JSON keep list in source seconds")
    parser.add_argument("--words", type=Path, help="source words JSON to retime and burn in")
    options = parser.parse_args()
    if options.output.exists():
        parser.error("Choose a new output directory")
    try:
        render(options)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Edit failed: {error}\n")
