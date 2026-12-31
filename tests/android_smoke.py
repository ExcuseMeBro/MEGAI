"""android-smoke with a fake Docker: the guest script runs locally against stub adb and Tinydroid."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(os.environ.get("ANDROID_SMOKE") or Path(__file__).resolve().parents[1] / "scripts/android-smoke")

# Stands in for `docker run`: redirects the guest's absolute paths into the sandbox and runs it.
DOCKER = r"""#!/bin/bash
echo start >>"$T/events"
/bin/sleep 0.5
sed -e "s#/tmp/device#$T/guest/device#g" -e "s#/tmp/tiny.log#$T/guest/tiny.log#g" -e "s#HOME=/tmp#HOME=$T/guest#" \
    -e "s#/td #$T/td #" -e "s#/proc/\$pid/status#$T/status#" >"$T/guest.sh"
rm -rf "$T/guest"; mkdir "$T/guest"
bash -c 'echo $$ >"$T/guest.pid"; exec bash "$T/guest.sh" "$1"' _ "${@: -1}"; rc=$?
echo end >>"$T/events"
exit $rc
"""
ADB = r"""#!/bin/bash
case "$*" in
  install*) [[ ! -e $T/timed-out ]] || kill -TERM "$(cat "$T/guest.pid")" ;;
  *"am start"*) echo "Status: ok" ;;
  *pidof*) [[ ! -e $T/app-died ]] && echo 4321 ;;
  *screencap*) echo PNG ;;
esac
"""
RESOURCES = r"""#!/bin/bash
[[ $1 == labels ]] && { cat "$T/labels" 2>/dev/null || echo '{"io.megai.repo":"r","io.megai.task":"t","io.megai.disposable":"true"}'; exit; }
while [[ $1 != -- ]]; do shift; done; shift; exec "$@"
"""
TINYDROID = r"""#!/bin/bash
echo "$*" >"$T/tinydroid-args"
echo " 1.0 E before: noise"
echo "crash: nativeThread fell"
"""
STUBS = {
    "docker": DOCKER,
    "adb": ADB,
    "timeout": '#!/bin/bash\nshift; exec "$@"\n',
    "sleep": "#!/bin/bash\n/bin/sleep 0.3\n",
    "sips": '#!/bin/bash\necho "  pixelWidth: 720"\n',
}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@unittest.skipUnless(os.path.exists("/usr/bin/lockf") and shutil.which("jq"), "needs macOS lockf and jq")
class AndroidSmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.t = Path(self.tmp.name).resolve()
        for name, text in STUBS.items():
            write(t / "stubs" / name, text)
        write(t / ".local/bin/megai-task-resources", RESOURCES)
        write(t / ".local/share/tinydroid/adb", ADB)
        write(t / ".local/share/tinydroid/tinydroid-linux-x86_64/tinydroid", TINYDROID)
        write(t / "td/tinydroid", TINYDROID)
        (t / "status").write_text("VmRSS: 1 kB\n")
        (t / "app.apk").write_text("apk")
        (t / "repo").mkdir()
        subprocess.run(["git", "init", "-q", str(t / "repo")], check=True)
        self.env = dict(os.environ, HOME=str(t), T=str(t), TMPDIR=str(t),
                        PATH=f"{t}/stubs:{os.environ['PATH']}")

    def start(self):
        return subprocess.Popen(["bash", str(SCRIPT), str(self.t / "app.apk"), "a.b/.Main"], cwd=self.t / "repo",
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run_smoke(self):
        process = self.start()
        output = process.communicate(timeout=60)[0]
        return process.returncode, output

    def test_success_runs_without_jit(self):
        code, output = self.run_smoke()
        self.assertEqual(code, 0, output)
        self.assertIn("--no-jit", (self.t / "tinydroid-args").read_text())
        self.assertIn("Launch checked", output)
        self.assertNotIn("Tinydroid log", output)

    def test_dead_app_fails_and_shows_tinydroid_log(self):
        (self.t / "app-died").touch()
        code, output = self.run_smoke()
        self.assertNotEqual(code, 0, output)
        self.assertIn("crash: nativeThread fell", output)
        self.assertNotIn("E before:", output)
        self.assertNotIn("Launch checked", output)

    def test_timeout_shows_tinydroid_log(self):
        (self.t / "timed-out").touch()
        code, output = self.run_smoke()
        self.assertNotEqual(code, 0, output)
        self.assertIn("crash: nativeThread fell", output)

    def test_wrong_label_set_never_reaches_docker(self):
        (self.t / "labels").write_text('{"io.megai.repo":"r"}')
        code, output = self.run_smoke()
        self.assertEqual(code, 2, output)
        self.assertIn("resource labels", output)
        self.assertFalse((self.t / "events").exists())

    def test_concurrent_runs_queue(self):
        processes = [self.start(), self.start()]
        outputs = [process.communicate(timeout=60)[0] for process in processes]
        self.assertEqual([process.returncode for process in processes], [0, 0], outputs)
        self.assertEqual((self.t / "events").read_text().split(), ["start", "end", "start", "end"])

    def test_missing_tinydroid_is_named(self):
        (self.t / ".local/share/tinydroid/tinydroid-linux-x86_64/tinydroid").unlink()
        code, output = self.run_smoke()
        self.assertEqual(code, 2, output)
        self.assertIn("android-smoke: missing", output)
        self.assertFalse((self.t / "events").exists())


if __name__ == "__main__":
    unittest.main()
