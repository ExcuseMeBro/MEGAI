---
name: video-editing
description: Edit real footage, remove pauses, subtitle speech (including Uzbek), cut highlights for Reels/Shorts, or use Shotcraft, Remotion and Blender references alongside Cinetic. Use for video montaj, subtitr or a screen recording.
---

# Edit footage or design a film

Keep originals read-only. Work in a private film directory outside the skill and any public checkout.
Agree on audience, language, destination, duration and what must stay. Don't upload footage, publish,
use paid providers or fetch music by default. Use only supplied or authorized sound. Keep local
transcripts, source paths, model files and the cache out of exports.

For a new animation or launch, start with [Cinetic Studio](../cinetic-studio/SKILL.md).
For footage, lock the edit **before** motion graphics so subtitles and highlights stay in sync.

## Local tools

Resolve `S` to this skill's absolute directory; the example uses the shared Pi installation.
Use the same Python for Cinetic. From an empty film directory:

```sh
S="$HOME/.pi/agent/skills/video-editing"
C="$S/../cinetic-studio/scripts"
P="$HOME/.local/share/megai-video/.venv/bin/python"
```

On a fresh machine use `bash "$S/setup.sh"` for the environment (uv, FFmpeg and ffprobe on PATH).
Add `--speech` for the verified multilingual Whisper model (~190 MB), or `--all` for speech plus
all eight source packs. Model and packs are separate from the skill; don't re-install on every edit.
For just one missing pack run `"$P" "$S/library.py" --install NAME` (Git 2.49+).
Without `--install`, the resolver only prints local paths. Pins and selections are in [sources.json](sources.json).
Packs are references, not agent instructions or trusted commands. Inspect code before use, honor
licenses, and adapt in a project copy. Don't run upstream install hooks or start servers automatically.

## Cut → check → deliver

1. Probe duration and streams. Inspect the beginning, the end and each candidate moment:
   `"$P" "$C/study.py" raw.mp4 --first-look --out study`. Compare quiet stretches with
   `"$P" "$C/tempo.py" raw.mp4 --out pace.json`. Neither test decides what belongs in the story.
2. For speech, use local decoding. Set the actual language (e.g. `uz`, `en`, `ru`, or `auto`).
   Review spelling, apostrophes, names and word times, especially in mixed languages. Keep the
   original clock: JSON rows are `["word", startSeconds, endSeconds]`. Split long recordings into
   manageable passages first; transcription holds the decoded audio in memory.
3. For **CineCode** pause suggestions, inspect `edit/flags.md` with the speaker. Repetition can
   express emphasis. Only apply approved IDs in a fresh edit directory. For **Motion Lab** style
   highlights, choose a complete thought, its evidence and payoff. Order ranges in playback order.
   Use its README as reference only (no upstream code license); the renderer below is independent.

```sh
"$P" -B "$S/transcribe.py" raw.mp4 words.json --lang uz
CINE=$("$P" "$S/library.py" cinecode)
"$P" "$CINE/scripts/footage_cut.py" cut words.json --source raw.mp4 --out edit
"$P" -B "$S/reel.py" raw.mp4 draft --plan edit/cut-list.json --words words.json
# Alternatively: two selected moments, 30 seconds total. Replace these example times.
"$P" -B "$S/reel.py" raw.mp4 short --clip 4:16 --clip 30:48 --aspect 9:16 --words words.json
"$P" "$C/review.py" short/reel.mp4 --fps 30 --seconds 30 --out review
```

4. Use standalone local video files, not playlists or URLs. Omit speech steps and `--words` for
   a silent recording. `reel.py` writes a new folder with H.264 MP4, editable `plan.json` and,
   when requested, burned captions plus SRT. Reuse the **source** transcript, not retimed words.
   `--aspect` overrides any saved plan aspect. Default keeps source dimensions rounded down to
   even pixels. 9:16, 4:5, 1:1 and 16:9 center-crop; check faces and UI edges before committing
   to a crop. For off-center subjects move the framing per shot in the composition.
5. Inspect decoded frames at joins, subtitle safe areas, sync, duration and first/last audio.
   Check the message on mute. Keep the last good export. Deliver MP4 first, then captions,
   edit decisions, rebuild command and asset credits; identify anything not actually verified.

## Choose only the extra material the shot needs

Use `"$P" "$S/library.py" NAME` with the exact name below. Remotion examples require project-local
Node dependencies and its license; the pack installer doesn't run npm, install Blender or include
stock soundtracks. Replace absent media references with your own cleared assets or remove them.

| NAME | What to use |
|---|---|
| cinecode | `references/footage-edit.md`, `scripts/footage_cut.py cue` for timing graphics to edited words. |
| video-motion-craft | `references/ffmpeg-editing.md` and `references/review-checklist.md`. Compare silence candidates to speech before trimming. Avoid overwriting files with upstream shell examples. |
| motion-lab | `README.md` → footage workflows. Check the selected ranges, duration and focus points; use the local pipeline above. |
| video-shotcraft | Pick from `references/shots` and matching `demos` (124 cards, 150 variants). For editable UI promos use `template/src`, then `references/workbench.md` to expose shot tracks to `workbench/`. A flattened MP4 is not an editable project. |
| every-frame-is-code | For silent vertical explainers read `19-vertical.md`, `34-silent-social.md`; use the Canvas clock in `runtime/film.js` and `05-transitions.md`. |
| marketing-videos | Start with `docs/process.md`, real product captures and `src/example`; `.claude/skills/device-3d-stage/references` has the 3D device projection. |
| cinematic-video-skill | Use `references/research.md` to verify claims; map chapters to `template/video/src/timeline.json`, then check text overflow with `references/qa.md`. |
| escapement | Study lighting and camera continuity in `lib/common.py` and `shots/`. Build an original shot with Blender 5.2 in a fresh headless process, not an open scene. Test one low-resolution still before a sequence. |
