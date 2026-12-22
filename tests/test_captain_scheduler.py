import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import captain_scheduler as s


class Scheduler(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b, self.l = Path(tmp.name) / "board", Path(tmp.name) / "leases"
        self.sql("""
            CREATE TABLE meta(key TEXT,value TEXT);
            INSERT INTO meta VALUES('schema_version','16');
            CREATE TABLE projects(id INTEGER,slug TEXT,archived INTEGER);
            INSERT INTO projects VALUES(1,'megai',0);
            CREATE TABLE tasks(id INTEGER PRIMARY KEY,project_id INTEGER DEFAULT 1,
              title TEXT DEFAULT 'Task',description TEXT DEFAULT '',tags TEXT DEFAULT '',
              priority TEXT DEFAULT 'low',human INTEGER DEFAULT 0,status TEXT DEFAULT 'todo',
              position REAL DEFAULT 1,updated_at TEXT DEFAULT '');
            INSERT INTO tasks(id) VALUES(1),(2),(3);
            UPDATE tasks SET priority='urgent' WHERE id=2;
            CREATE TABLE comments(task_id INTEGER, author TEXT, body TEXT);
            CREATE TABLE automatic_time_entries(task_id INTEGER,started_at INTEGER,last_seen_at INTEGER);
        """)

    def sql(self, script, path=None):
        with closing(sqlite3.connect(path or self.b)) as db:
            db.executescript(script)

    def candidate(self, i=1, deps=()):
        card = f"megai#{i}"
        return dict(card=card, fingerprint=s.snapshot(self.b, card)["fingerprint"],
                    dependencies=list(deps), host="mac")

    def take(self, owner, *cards):
        return s.claim(self.b, self.l, list(cards), owner, "mac", 10)

    def test_group_excludes_competing_claim_until_released(self):
        task = dict(title="step", check="ok", dependsOn=[])
        plan = dict(goal="sum", tasks=[task, task])
        s.group(self.b, self.l, "a"*32 + "-1", plan, 30, create=True)
        self.sql("UPDATE tasks SET status='todo' WHERE id=5")
        self.assertIsNone(self.take("other", self.candidate(5)))
        s.hold_run(self.b, self.l, "a"*32, {})
        self.assertTrue(self.take("other", self.candidate(5)))

    def test_race(self):
        c, gate = self.candidate(), Barrier(10)
        def race(i):
            gate.wait()
            return self.take(str(i), c)
        with ThreadPoolExecutor(10) as pool:
            winners = list(filter(None, pool.map(race, range(10))))
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["card"], "megai#1")  # urgent #2 unapproved
        self.assertEqual(self.take(winners[0]["owner"], c), winners[0])

    def test_eligibility(self):
        old = self.candidate()
        self.sql("UPDATE tasks SET description='changed' WHERE id=1")
        self.assertIsNone(self.take("a", old))
        self.sql("UPDATE tasks SET human=1 WHERE id=1; UPDATE tasks SET tags='x,blocked' WHERE id=2")
        self.assertIsNone(self.take("a", self.candidate(), self.candidate(2)))
        self.assertIsNone(self.take("a", dict(self.candidate(3), host="worker")))
        self.sql("UPDATE tasks SET human=0,tags=''")
        c = self.candidate(2, ["megai#3"])
        self.assertIsNone(self.take("a", c))
        self.sql("UPDATE tasks SET status='review' WHERE id=3")
        self.assertEqual(self.take("a", self.candidate(), c)["card"], "megai#2")

    def test_fence(self):
        c = self.candidate()
        with patch.object(s.time, "time", return_value=100) as now:
            a = self.take("a", c)
            now.return_value = 109
            self.assertEqual(s.heartbeat(self.b, self.l, a, 10)["token"], a["token"])
            now.return_value = 119
            self.assertIsNone(self.take("b", c))
            self.assertRaises(RuntimeError, s.heartbeat, self.b, self.l, a, 10)
            self.assertRaises(RuntimeError, s.finish, self.b, self.l, a, "review")
            b = self.take("a", c)
            self.assertTrue(b["recovery"])
            self.assertNotEqual(a["token"], b["token"])
            self.assertRaises(RuntimeError, s.finish, self.b, self.l, a, "review")
            self.assertRaises(RuntimeError, s.finish, self.b, self.l, b, "todo")
            s.finish(self.b, self.l, b, "review")
            self.assertIsNone(self.take("a", self.candidate(2)))

    def test_rollback(self):
        c = self.candidate()
        self.take("setup")
        self.sql("""CREATE TRIGGER fail BEFORE INSERT ON leases
                    BEGIN SELECT RAISE(ABORT,'injected'); END;""", self.l)
        self.assertRaises(sqlite3.IntegrityError, self.take, "a", c)
        self.assertEqual(s.snapshot(self.b, c["card"])["status"], "todo")
        self.sql("DROP TRIGGER fail", self.l)
        self.assertIsNotNone(self.take("a", c))


if __name__ == "__main__":
    unittest.main()
