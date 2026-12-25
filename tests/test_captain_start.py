"""One real Pi chat, no live board, provider, Workflows or push."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from contextlib import closing

import test_captain_chat as chat
import test_captain_dispatch as dispatch


class Probe(unittest.TestCase):
    def test_completion_required_for_every_module(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
        try:
            from captain_auto import PROBE
        finally:
            sys.path.pop(0)
        good = "import unittest\nclass Check(unittest.TestCase):\n def test_one(self): pass\n"
        for body, expected in [(good, 0), ("raise SystemExit(0)", 1), ("import os; os._exit(0)", 1)]:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                files = {"tests/first.py": body, "tests/second.py": good}
                payload = json.dumps(dict(files=files, tests=list(files)))
                result = subprocess.run([sys.executable, "-ISB", "-c", PROBE],
                                        input=payload, text=True, cwd=tmp, capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)


class Start(unittest.TestCase):
    rpc = chat.Chat.rpc

    def setUp(self):
        dispatch.Dispatch.setUp(self)
        chat.Chat.fake_pi(self)
        dispatch.Dispatch.install_factory(self, False)
        self.state = self.home / ".megai/captain"
        self.pi = self.home / "bin/pi"
        body = self.pi.read_text()
        self.pi.write_text(body[:body.index('if "sha" in data:')] + r'''
if "available" in data and "step" not in data:
    reply = {"tasks":[
        {"title":"One","check":"First number","dependsOn":[]},
        {"title":"Two","check":"Second number","dependsOn":[]},
        {"title":"Sum","check":"Sum is three","dependsOn":[1,2]}]}
    if (home/"bad").exists(): reply["tasks"][0]["dependsOn"] = [3]
elif "step" in data:
    n = data["step"]
    if n==3:
        assert len(data["completed"]) == 2
        reply = {"files":{"tests/test_captain_sum.py":"import unittest, sys\nsys.path.insert(0,'lib')\nfrom first import x\nfrom second import y\nclass Test(unittest.TestCase):\n    def test_sum(self): self.assertEqual(x+y,3)\n"}}
    else:
        if (home/"parallel").exists():
            import signal
            signal.alarm(5)
            assert len(list((home/".megai/captain").glob("slot-*.json"))) == 2
            # The two processes must overlap: neither can finish the rendezvous alone.
            if n == 1:
                with (home/"parallel").open("w") as pipe:
                    pipe.write("hello")
            else:
                assert (home/"parallel").read_text() == "hello"
        reply = {"files":{"lib/first.py":"x=1\n"} if n==1 else {"lib/second.py":"y=2\n"}}
        if (home/"big").exists():
            reply["files"][next(iter(reply["files"]))] += "#" + "я"*21000
        if (home/"cr").exists():
            reply["files"]["lib/first.py"] = "x=1\ry=2\n"
elif "repair" in data:
    reply = {"files":{"lib/second.py":"y=2 # fixed\n"}}
    if (home/"blocked").exists():
        with (home/"attempts").open("a") as out: out.write("!")
        reply = {"blocked":"out of scope"}
elif "sha" in data:
    reply = {"sha":data["sha"], "passed":not (home/"reject").exists(), "evidence":"sum reviewed"}
    (home/"reject").unlink(missing_ok=True)
else:
    raise AssertionError("unexpected call")
''' + body[body.index('print(json.dumps(dict(type="session"'):])
        # Stand in only for the ephemeral container; never run generated code here.
        fake = self.home / "bin/docker"
        fake.write_text('''#!/usr/bin/env python3
import json, sys, pathlib
h=pathlib.Path.home()
assert sys.argv[1:4]==["--context","kiri","run"]
assert all(k in sys.argv for k in ("--network=none","--read-only","--rm","--pull=never"))
assert not any(k in sys.argv for k in ("--volume","-v","--mount"))
payload=json.load(sys.stdin)
assert "lib/first.py" in payload["files"]
assert "scripts/megai_deliver.py" in payload["files"]
with (h/"checks").open("a") as f: print(payload["tests"],file=f)
if (h/"red").exists():
    (h/"red").unlink()
    sys.exit(1)
''')
        fake.chmod(0o700)
        self.capacity = self.home / ".local/bin/megai-task-resources"
        self.capacity.write_text("""#!/bin/sh
if [ "$1" = labels ]; then
  echo '{"io.megai.repo":"test","io.megai.task":"fixture","io.megai.disposable":"true"}'
else echo 2; fi
""")

    def cards(self):
        with closing(sqlite3.connect(self.board)) as db:
            return db.execute("SELECT title,status FROM tasks WHERE id>5 ORDER BY id").fetchall()

    def head(self):
        return subprocess.check_output(["git","rev-parse","dev"], cwd=self.home / "remote",
                                       env=self.env, text=True).strip()

    def test_start_executes_and_seals_once(self):
        before = self.head()
        os.mkfifo(self.home/"parallel")
        report = self.rpc("start sum", ["Yopish"])
        self.assertIn("sum reviewed", report)
        self.assertIn("test_sum", report)
        self.assertEqual(self.cards(), [(t,"doing") for t in ("One","Two","Sum")])
        self.assertEqual(self.head(), before)
        calls = (self.home/"calls").read_bytes()
        self.assertFalse(list(self.state.glob("slot-*.json")))
        self.assertIn("megai#6", self.rpc("status"))
        self.assertIn("review", self.rpc("start sum", ["Test va origin/dev’ga yuborish"]))
        self.assertNotEqual(self.head(), before)
        self.assertEqual(self.cards(), [(t,"review") for t in ("One","Two","Sum")])
        self.assertIn(self.head(), self.rpc("start sum"))
        self.assertEqual(calls, (self.home/"calls").read_bytes())
        self.assertFalse((self.home/"unexpected-t3").exists())

    def test_oversized_batch_never_persists(self):
        (self.home/"big").touch()
        self.assertIn("Bajarilmadi", self.rpc("start sum"))
        path, = self.state.glob("*-1.json")
        self.assertLessEqual(len(json.loads(path.read_text())["steps"]), 1)
        self.assertIn("megai#6", self.rpc("status"))

    def test_non_lf_never_staged(self):
        (self.home/"cr").touch()
        self.assertIn("Bajarilmadi", self.rpc("start sum"))
        path, = self.state.glob("*-1.json")
        self.assertFalse(json.loads(path.read_text())["steps"])

    def test_blocked_repair_stays_blocked(self):
        (self.home/"red").touch()
        (self.home/"blocked").touch()
        self.rpc("start sum")
        self.rpc("start sum")
        self.assertEqual((self.home/"attempts").read_text(), "!")

    def test_repair_then_review(self):
        (self.home/"red").touch()
        self.assertIn("# fixed", self.rpc("start sum", ["Yopish"]))
        self.assertEqual(len((self.home/"checks").read_text().splitlines()), 2)

    def test_repair_reviewer_rejection(self):
        (self.home/"reject").touch()
        self.assertIn("# fixed", self.rpc("start sum", ["Yopish"]))
        self.assertEqual(len((self.home/"checks").read_text().splitlines()), 2)

    def test_no_admission_or_invalid_dependencies(self):
        self.state.mkdir(parents=True, mode=0o700)
        (self.state/"STOP").touch()
        self.assertIn("emergency-stop", self.rpc("start sum"))
        self.assertFalse((self.home/"calls").exists())
        (self.state/"STOP").unlink()
        (self.home/"bad").touch()
        self.assertIn("Bajarilmadi", self.rpc("start sum"))
        self.assertEqual(self.cards(), [])

    def test_lease_loss_cannot_recreate_batch(self):
        self.rpc("start sum", ["Yopish"])
        (self.state / "leases.db").unlink()
        self.assertIn("Bajarilmadi", self.rpc("start sum"))
        self.assertEqual(len(self.cards()), 3)

    def test_change_one_card_blocks_group(self):
        before = self.head()
        self.rpc("start sum", ["Yopish"])
        with closing(sqlite3.connect(self.board)) as db, db:
            db.execute("UPDATE tasks SET human=1 WHERE id=8")
        self.assertIn("Bajarilmadi", self.rpc("6"))
        self.assertEqual(self.head(), before)
