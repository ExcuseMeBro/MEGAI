import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import captain_resources as res


class ResourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stop = Path(tmp.name) / "stop"
        env = patch.dict(os.environ, {
            "MEGAI_CAPTAIN_STOP": "", "MEGAI_CAPTAIN_STOP_FILE": str(self.stop),
            "FLEET_MAC_UP_TO": "1.0"}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for name, value in (("_provider_ready", True), ("_fleet_mode", "auto")):
            p = patch.object(res, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def mac(self, **kw):
        facts = {"base": 3, "cpus": 16, "load": 2.0, "active": 0, **kw}
        with patch.object(res, "_mac_facts", return_value=facts):
            return res.snapshot("mac")

    def worker(self, **kw):
        facts = {"cpus": 20, "load": 2.0, "total": 31 * res.GiB,
                 "available": 16 * res.GiB, "active": 0, **kw}
        with patch.object(res, "_worker_facts", return_value=facts):
            return res.snapshot("worker")

    def test_load_and_usage_reduce_concurrency(self):
        self.assertEqual(self.mac(load=4.0)["capacity"], 3)
        busy = self.mac(load=15.5)
        self.assertEqual((busy["capacity"], busy["slots"]), (1, 1))
        full = self.mac(load=16.0)
        self.assertEqual((full["capacity"], full["reason"]), (0, "mac-high-cpu-load"))
        self.assertEqual(self.mac(active=2)["capacity"], 1)
        self.assertEqual((self.worker()["capacity"], self.worker()["slots"]), (5, 5))
        self.assertEqual(self.worker(load=19.5)["capacity"], 1)
        slow = self.worker(active=5)
        self.assertEqual((slow["capacity"], slow["reason"]), (0, "worker-busy"))
        self.assertEqual(self.worker(available=2 * res.GiB)["capacity"], 0)

    def test_unknown_goes_zero_and_recovers(self):
        with patch.object(res, "_mac_facts", return_value=None):
            snap = res.snapshot("mac")
        self.assertEqual((snap["capacity"], snap["reason"]), (0, "mac-unknown"))
        self.assertEqual(self.mac()["capacity"], 3)
        with patch.object(res, "_worker_facts", return_value=None):
            snap = res.snapshot("worker")
        self.assertEqual((snap["capacity"], snap["reason"]), (0, "worker-unknown"))
        self.assertGreater(self.worker()["capacity"], 0)
        self.assertEqual(res.snapshot("other")["capacity"], 0)

    def test_provider_fleet_and_emergency_stop(self):
        with patch.object(res, "_provider_ready", return_value=False):
            self.assertEqual(res.snapshot("mac")["reason"], "provider-unavailable")
        with patch.object(res, "_fleet_mode", return_value="mac"):
            self.assertEqual(res.snapshot("worker")["reason"], "fleet-mac")
        self.stop.write_text("stop")
        self.assertEqual(res.snapshot("mac")["reason"], "emergency-stop")
        self.stop.unlink()
        with patch.dict(os.environ, {"MEGAI_CAPTAIN_STOP": "1"}):
            self.assertEqual(self.worker()["reason"], "emergency-stop")
        self.assertEqual(self.mac()["capacity"], 3)

    def test_deadlines_follow_size_history_and_progress(self):
        base = res.window("code", 0, [])
        self.assertEqual(base, {"min": 120, "max": 600})
        self.assertGreater(res.window("code", 8000, [])["max"], base["max"])
        history = res.window("code", 0, [900, 1000])
        self.assertGreaterEqual(history["min"], 500)
        self.assertGreaterEqual(history["max"], 1250)
        progress = res.window("code", 0, [], elapsed=300, idle=0)
        stalled = res.window("code", 0, [], elapsed=300, idle=300)
        self.assertGreater(progress["max"], base["max"])
        self.assertLess(stalled["max"], base["max"])
        self.assertLessEqual(stalled["min"], stalled["max"])
        bounded = res.window("code", 10 ** 9, [10 ** 9], elapsed=10 ** 9, idle=0)
        self.assertTrue(15 <= bounded["min"] <= bounded["max"] <= 14400)
        self.assertGreater(res.window("unknown", -5, [-1], elapsed=-1, idle=-1)["max"], 0)

    def test_mismatched_worker_and_expired_reservations(self):
        state = self.stop.parent
        with patch.dict(os.environ, {"WORKER_HOST": "other"}), patch.object(
                res, "_worker_facts", side_effect=AssertionError):
            self.assertEqual(res.snapshot("worker")["reason"], "worker-identity-mismatch")
        checkpoint = state / "active.json"
        with patch.object(res, "snapshot", side_effect=lambda host, **kw: {"capacity": 1}):
            for expiry, remaining in [(1, 1), (10**12, 0)]:
                checkpoint.write_text('{"phase":"writer","job":{"host":"mac"},"lease":{"expires":'
                                      + str(expiry) + '}}')
                self.assertEqual(res.admission(state, "mac", "", 1)["capacity"], remaining)

    def test_worker_default_and_exact_checkout(self):
        home = self.stop.parent.resolve()
        project = home / "PROJECTS/MEGAI"
        project.mkdir(parents=True)
        isolated = dict(HOME=str(home), PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")
        def git(*args, cwd=project):
            return subprocess.check_output(["git", *args], cwd=cwd, env=isolated, text=True).strip()
        git("init", "-q")
        git("-c", "user.name=fixture", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "base", "--allow-empty")
        base = git("rev-parse", "HEAD")
        for path, settings in [
            (".pi/agent/settings.json", dict(defaultProvider="fixture", defaultModel="remote-model")),
            (".t3/userdata/settings.json", dict(providerInstances=dict(pi=dict(enabled=True, driver="pi")))),
        ]:
            file = home / path
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(settings))

        def executable(name, script):
            file = home / name
            file.write_text("#!/bin/sh\n" + script + "\n")
            file.chmod(0o700)

        link = "496fd30b-3cd1-4dfc-901a-b29965174bad"
        executable("t3", """echo '[{"label":"bro","status":"reachable","environmentId":"%s"}]'""" % link)
        executable("worker", """shift 2
out=$("$@") || { code=$?; echo "$out"; exit "$code"; }
if [ "$out" = "$HOME/PROJECTS/MEGAI" ]; then echo /home/bro/PROJECTS/MEGAI; fi""")
        executable("pi", """case " $* " in *" --provider fixture "*) ;; *) exit 2;; esac
case " $* " in *" --model remote-model "*) ;; *" --model "*) exit 2;; esac
printf '{"status":"%s"}' "$READY" """)
        env = dict(HOME=str(home), PATH=str(home) + ":" + os.environ["PATH"], READY="ready")
        with patch.dict(os.environ, env, clear=True), patch.object(res, "WORKER_BIN", home / "worker"), \
                patch.object(res, "_worker_facts", return_value=dict(cpus=8, load=1, total=16*res.GiB,
                                                                    available=8*res.GiB, active=0)):
            job = res.admission(home, "worker", base, 1)
            self.assertGreater(job["capacity"], 0, job)
            self.assertEqual((job["environment"], job["project"]), (link, "/home/bro/PROJECTS/MEGAI"))
            with self.subTest("Mac Pi is checked independently for review"), \
                    patch.object(res, "_provider_ready", return_value=False):
                self.assertGreater(res.admission(home, "worker", base, 1)["capacity"], 0)
            remote = home / "remote"
            git("clone", "--quiet", str(project), str(remote))
            (remote / "different").touch()
            git("add", "different", cwd=remote)
            git("-c", "user.name=fixture", "-c", "user.email=test@example.invalid",
                "commit", "-qm", "second", cwd=remote)
            other = git("rev-parse", "HEAD", cwd=remote)
            git("remote", "add", "origin", str(remote))
            git("config", "remote.origin.promisor", "true")
            git("config", "remote.origin.uploadpack", "touch contacted; git upload-pack")
            with self.subTest("no lazy fetch"):
                self.assertEqual(res.admission(home, "worker", other, 1)["capacity"], 0)
                self.assertFalse((project / "contacted").exists())
                self.assertNotIn(other, git("cat-file", "--batch-all-objects", "--batch-check"))
            git("remote", "remove", "origin")
            git("fetch", "--quiet", str(remote), other)
            git("replace", base, other)
            with self.subTest("no replacement"):
                self.assertEqual(res.admission(home, "worker", base, 1)["capacity"], 0)
            git("replace", "-d", base)
            wrong = res.admission(home, "worker", "f"*40, 1)
            self.assertEqual((wrong["capacity"], wrong["reason"]), (0, "worker-base-unavailable"))
            os.environ["READY"] = "unavailable"
            self.assertEqual(res.admission(home, "worker", base, 1)["capacity"], 0)
            os.environ["READY"] = "ready"
            (home / ".pi/agent/settings.json").write_text(json.dumps(dict(
                defaultProvider="fixture", defaultModel="remote-model", enabledModels=["other"])))
            self.assertEqual(res.admission(home, "worker", base, 1)["capacity"], 0)
            for config in [{}, {"defaultModel": None}, {"defaultModel": " "}]:
                with self.subTest(config=config):
                    (home / ".pi/agent/settings.json").write_text(json.dumps(
                        dict(defaultProvider="fixture", **config)))
                    self.assertEqual(res.admission(home, "worker", base, 1)["capacity"], 0)
            (home / ".pi/agent/settings.json").write_text(json.dumps(dict(
                defaultProvider="fixture", defaultModel="remote-model")))
            project.rename(home / "moved")
            with self.subTest("plan needs Pi only, not a Git checkout"):
                result = subprocess.run(["python3", "-I", "-c", res._WORKER_CHECK, "", "direct"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(json.loads(result.stdout)[1:], ["fixture", "remote-model"])
            missing = res.admission(home, "worker", base, 1)
            self.assertEqual((missing["capacity"], missing["reason"]), (0, "worker-checkout-missing"))

    def test_backoff_is_bounded(self):
        seq = [res.backoff(i) for i in range(1, 9)]
        self.assertEqual(seq[:6], [10, 20, 40, 80, 160, 300])
        self.assertEqual(seq, sorted(seq))
        self.assertEqual(seq[-1], 300)
        self.assertEqual(res.backoff(0), 10)
        self.assertEqual(res.backoff(-3), 10)
        self.assertEqual(res.backoff(10 ** 6), 300)


if __name__ == "__main__":
    unittest.main()
