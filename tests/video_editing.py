"""Offline MEGAI video regressions. Run with the video environment's Python."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = Path(os.environ.get("MEGAI_SKILLS", ROOT / "pi-config/agent/skills"))
VIDEO = SKILLS / "video-editing"
sys.path.insert(0, str(SKILLS / "cinetic-studio/scripts"))


class VideoTests(unittest.TestCase):
    def test_spaced_title(self):
        import graphic
        import kinetic

        font = next(p for p in (Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
                                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")) if p.is_file())
        phrase = "Which blue looks lighter?"
        run = kinetic.title(font, phrase, size=112, tracking=-0.033)
        graphic.Slot(run, "Which", "looks lighter?")
        self.assertEqual("".join(part.text for part in run.clusters), "Whichbluelookslighter?")
        self.assertGreater(run.select("blue").ink[0], run.select("Which").ink[2])

    def test_delayed_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "delayed.mp4"
            # A visible flash and a tone both start at source t=1.0.
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=black:s=160x90:r=30:d=3,drawbox=color=white:t=fill:enable='gte(t,1)'",
                            "-itsoffset", "1", "-f", "lavfi", "-i", "sine=440:d=2",
                            "-c:v", "libx264", "-c:a", "aac", src], check=True)
            subprocess.run([sys.executable, "-B", VIDEO / "reel.py", src, work / "cut",
                            "--clip", "0.5:2.5"], check=True)
            base = ["ffmpeg", "-v", "error", "-i", work / "cut/reel.mp4"]
            frames = subprocess.check_output(base + ["-vf", "scale=2:2", "-pix_fmt", "gray",
                                                     "-f", "rawvideo", "-"])
            self.assertLess(frames[4 * 12], 20)
            self.assertGreater(frames[4 * 17], 230)
            audio = subprocess.check_output(base + ["-ac", "1", "-ar", "8000", "-f", "u8", "-"])
            first = next(i for i, a in enumerate(audio) if abs(a - 128) > 5)
            self.assertAlmostEqual(first / 8000, 0.5, delta=0.05)

    def test_audio_tail_does_not_mask_missing_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "short.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=black:s=160x90:r=30:d=1", "-f", "lavfi", "-i", "sine=440:d=3",
                            "-c:v", "libx264", "-c:a", "aac", src], check=True)
            done = subprocess.run([sys.executable, "-B", VIDEO / "reel.py", src, work / "cut"],
                                  capture_output=True, text=True, timeout=20)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("picture", done.stderr.lower())
            self.assertFalse((work / "cut").exists())

    def test_word_across_join_and_deliberate_replay(self):
        sys.path.insert(0, str(VIDEO))
        import reel
        with tempfile.TemporaryDirectory() as tmp:
            words = Path(tmp) / "text.json"
            words.write_text('[["Salom",0.8,1.2]]')
            cut = reel.captions(words, reel.schedule([[0, 1], [1, 2], [0, 2]], 2))
            self.assertEqual(cut.count("Salom"), 2)
            self.assertIn("00:00:00,800 --> 00:00:01,200", cut)
            self.assertIn("00:00:02,800 --> 00:00:03,200", cut)

    def test_silent_plan_and_invalid_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "silent.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=red:s=160x90:r=24:d=2", "-c:v", "libx264", src], check=True)
            plan = work / "keep.json"
            plan.write_text('{"keep":[[1,1.5]],"aspect":"1:1"}')
            cmd = [sys.executable, "-B", VIDEO / "reel.py", src, work / "cut", "--plan", plan]
            subprocess.run(cmd, check=True)
            probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                        "-of", "json", work / "cut/reel.mp4"]))["streams"]
            self.assertEqual(len(probe), 1)
            self.assertEqual((probe[0]["width"], probe[0]["height"]), (1080, 1080))
            self.assertEqual(int(probe[0]["nb_frames"]), 15)
            for bad in ("[]", "[[1,0]]", "[[0,5]]", "[[0,1,2]]", '[["nan",1]]'):
                plan.write_text('{"keep":' + bad + '}')
                cmd[4] = work / "bad"
                self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
                self.assertFalse((work / "bad").exists())

    def test_tampered_pack_is_not_a_cache_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ".local/share/megai-video/packs/escapement-02cf7a489e10-285ccb18b66b"
            for path in ("lib", "shots", "tools"):
                (folder / path).mkdir(parents=True)
            for path in ("LICENSE", "BRIEF.md", "shotlist.json", "tools/exposure_check.py"):
                (folder / path).write_text("modified")
            result = subprocess.run([sys.executable, "-B", VIDEO / "library.py", "escapement"],
                                    env={"HOME": tmp}, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("integrity", result.stderr.lower())

    def test_review_uses_display_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            source = work / "landscape.mp4"
            portrait = work / "portrait.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=s=320x180:r=30:d=2", "-c:v", "libx264", source], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-display_rotation:v:0", "90", "-i", source,
                            "-c", "copy", portrait], check=True)
            subprocess.run([sys.executable, "-B", SKILLS / "cinetic-studio/scripts/review.py", portrait,
                            "--silent", "--size", "180x320", "--out", work / "review"],
                           stdout=subprocess.DEVNULL, check=True)
            report = json.loads((work / "review/report.json").read_text())
            self.assertEqual(report["dimensions"], [180, 320])

    def test_clip_order_in_picture_and_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "markers.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=black:s=160x90:r=30:d=2,drawbox=color=white:t=fill:enable='gte(t,1)'",
                            "-f", "lavfi", "-i", "sine=300:d=1[a];sine=600:d=1[b];[a][b]concat=v=0:a=1",
                            "-c:v", "libx264", "-c:a", "aac", src], check=True)
            subprocess.run([sys.executable, "-B", VIDEO / "reel.py", src, work / "cut",
                            "--clip", "1:1.5", "--clip", "0:0.5"], check=True)
            base = ["ffmpeg", "-v", "error", "-i", work / "cut/reel.mp4"]
            picture = subprocess.check_output(base + ["-vf", "scale=2:2", "-pix_fmt", "gray",
                                                       "-f", "rawvideo", "-"])
            self.assertGreater(picture[4 * 7], 230)
            self.assertLess(picture[4 * 22], 20)
            audio = subprocess.check_output(base + ["-ac", "1", "-ar", "8000", "-f", "u8", "-"])
            for start, frequency in ((800, 600), (4800, 300)):
                samples = audio[start:start+2000]
                rising = sum(a < 128 <= b for a, b in zip(samples, samples[1:]))
                self.assertAlmostEqual(rising * 4, frequency, delta=8)

    def test_snapshot_routes_without_network(self):
        config = json.loads((SKILLS.parent / "settings.json").read_text())
        for name in ("video-editing", "cinetic-studio"):
            self.assertIn(f"+skills/{name}/SKILL.md", config["skills"])
            self.assertTrue((SKILLS / name / "SKILL.md").is_file())
        packs = json.loads((VIDEO / "sources.json").read_text())
        self.assertEqual(set(packs), {"cinecode", "video-shotcraft", "motion-lab", "marketing-videos",
                                     "cinematic-video-skill", "every-frame-is-code", "escapement",
                                     "video-motion-craft"})
        for name, spec in packs.items():
            self.assertRegex(spec["commit"], "^[a-f0-9]{40}$")
            self.assertIn(name, (VIDEO / "SKILL.md").read_text())
        self.assertEqual(packs["motion-lab"]["paths"], ["README.md"])
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run([sys.executable, "-B", VIDEO / "library.py", "cinecode"],
                                    env={"HOME": home}, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Not cached", result.stderr)
            self.assertFalse(list(Path(home).iterdir()))

    def test_reel(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "raw clip.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=black:s=320x180:r=30:d=3", "-f", "lavfi", "-i",
                            "sine=440:d=3", "-c:v", "libx264", "-c:a", "aac", src], check=True)
            words = work / "words.json"
            words.write_text('[["old",0,0.2],["Salom",1.1,1.45],["dunyo",2,2.3]]')
            target = work / "draft"
            cmd = [sys.executable, "-B", VIDEO / "reel.py", src, target, "--aspect", "9:16",
                   "--clip", "1:1.5", "--clip", "2:2.5", "--words", words]
            subprocess.run(cmd, check=True)
            self.assertIn("00:00:00,100 --> 00:00:00,800", (target / "captions.srt").read_text())
            self.assertIn("Salom dunyo", (target / "captions.srt").read_text())
            video = target / "reel.mp4"
            info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                       "-of", "json", video]))["streams"]
            self.assertEqual([s["codec_type"] for s in info], ["video", "audio"])
            self.assertEqual((info[0]["width"], info[0]["height"]), (1080, 1920))
            self.assertEqual(int(info[0]["nb_frames"]), 30)
            # White subtitle ink must actually appear in the otherwise black frame.
            frame = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", "0.3",
                                             "-i", video, "-frames:v", "1", "-pix_fmt", "gray",
                                             "-f", "rawvideo", "-"])
            self.assertGreater(max(frame), 180)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertTrue(src.is_file())


if __name__ == "__main__":
    unittest.main()
