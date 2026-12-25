"""Mac-local Brokan scheduler. One stable, unique owner per workflow run."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path

_PRIORITY = ("urgent", "high", "medium", "low", "none")
_MODES = ("delete", "truncate", "persist")


def _id(card):
    if not isinstance(card, str) or not re.fullmatch(r"megai#[1-9][0-9]{0,18}", card):
        raise ValueError("invalid MEGAI card")
    n = int(card[6:])
    if n > 2**63 - 1:
        raise ValueError("invalid task id")
    return n


def _ttl(ttl):
    if type(ttl) is not int or ttl <= 0:
        raise ValueError("positive integer TTL required")


@contextmanager
def _db(board, ledger=None):
    board = Path(board).resolve(strict=True)
    uri = ":memory:"
    if ledger is not None:
        ledger = Path(ledger).absolute()
        if ledger.resolve() == board:
            raise ValueError("ledger must be separate")
        try:
            os.close(os.open(ledger, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
        s = ledger.lstat()
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or s.st_mode & 0o077 or s.st_nlink != 1 or ledger.samefile(board)):
            raise ValueError("unsafe ledger")
        uri = ledger.as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        mode = "ro" if ledger is None else "rw"
        db.execute("ATTACH DATABASE ? AS b", (board.as_uri() + "?mode=" + mode,))
        for name in (("b",) if ledger is None else ("main", "b")):
            if db.execute(f"PRAGMA {name}.journal_mode").fetchone()[0] not in _MODES:
                raise RuntimeError("rollback journal required")
            db.execute(f"PRAGMA {name}.synchronous=FULL")
        db.execute("BEGIN" if ledger is None else "BEGIN IMMEDIATE")
        version = db.execute("SELECT value FROM b.meta WHERE key='schema_version'").fetchone()
        if not version or version[0] != "16":
            raise RuntimeError("unsupported Brokan schema")
        if ledger is not None:
            db.execute("""CREATE TABLE IF NOT EXISTS main.leases(
                owner TEXT PRIMARY KEY, card TEXT UNIQUE, approval TEXT NOT NULL,
                current TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL,
                recovery INTEGER NOT NULL)""")
        yield db


def _task(db, card):
    row = db.execute("""SELECT t.* FROM b.tasks t JOIN b.projects p ON p.id=t.project_id
        WHERE t.id=? AND p.slug='megai' AND p.archived=0""", (_id(card),)).fetchone()
    if row is None:
        return None
    task = dict(row)
    path = db.execute("SELECT file FROM pragma_database_list WHERE name='b'").fetchone()[0]
    raw = json.dumps([path, task], sort_keys=True, allow_nan=False).encode()
    task.update(card=card, fingerprint=hashlib.sha256(raw).hexdigest())
    return task


def snapshot(board: Path, card: str) -> dict:
    with _db(board) as db:
        task = _task(db, card)
        if task is None:
            raise ValueError("missing or inactive card")
        return task


def _clear(task):
    return (task is not None and task["human"] == 0 and task["priority"] in _PRIORITY
            and not {"blocked", "blocker"}.intersection(
                tag.strip().casefold() for tag in task["tags"].split(",")))


def _ready(db, candidate):
    for card in candidate["dependencies"]:
        dep = _task(db, card)
        if not dep or dep["status"] not in ("review", "done") or not _clear(dep):
            return False
    return True


def _move(db, card, old, new):
    top = db.execute("SELECT max(position) FROM b.tasks WHERE status=?", (new,)).fetchone()[0]
    pos = 1 if top is None else top // 1 + 1
    changed = db.execute("""UPDATE b.tasks SET status=?, position=?,
        updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')
        WHERE id=? AND status=? AND human=0""", (new, pos, _id(card), old))
    if changed.rowcount != 1:
        raise RuntimeError("card changed")
    if new == "doing":
        db.execute("""INSERT INTO b.automatic_time_entries(task_id,started_at,last_seen_at)
            VALUES (?,unixepoch(),unixepoch())""", (_id(card),))


def _lease(row):
    return dict(card=row["card"], owner=row["owner"], token=row["token"],
                expires=row["expires"], recovery=bool(row["recovery"]))


def group(board, ledger, owner, plan, ttl, *, create=False):
    """Create and reserve all steps atomically. A lost reply can only reopen this group."""
    _ttl(ttl)
    with _db(board, ledger) as db:
        row = db.execute("SELECT * FROM main.leases WHERE owner=?", (owner,)).fetchone()
        if row is None:
            if not create:
                raise RuntimeError("missing group reservation")
            project, = db.execute("SELECT id FROM b.projects WHERE slug='megai' AND archived=0")
            members = {}
            for task in plan["tasks"]:
                deps = ", ".join(list(members)[i-1] for i in task["dependsOn"])
                body = f'{plan["goal"]}\nPASS: {task["check"]}\nBog‘liq: {deps or "—"}'
                cur = db.execute("""INSERT INTO b.tasks(project_id,title,description,status,position,tags)
                    VALUES(?,?,?,'todo',0,'captain,auto')""", (project[0], task["title"], body))
                card = f"megai#{cur.lastrowid}"
                _move(db, card, "todo", "doing")
                _note(db, card, f"Pi default · {owner} · birgalikda tekshirish va bitta dev tasdig‘i")
                members[card] = _task(db, card)["fingerprint"]
            approval = dict(group=members, dependencies=[], plan=plan)
            first = next(iter(members))
            db.execute("INSERT INTO main.leases VALUES (?,?,?,?,?,?,0)",
                       (owner, first, json.dumps(approval), members[first], secrets.token_hex(24),
                        time.time() + ttl))
            row = db.execute("SELECT * FROM main.leases WHERE owner=?", (owner,)).fetchone()
        _check(db, row)
        approval = json.loads(row["approval"])
        if approval.get("plan") != plan:
            raise RuntimeError("group scope changed")
        members = list(approval["group"])
        return members, _renew(db, row, ttl)


def _renew(db, row, ttl):
    if row["expires"] <= time.time():
        db.execute("UPDATE main.leases SET token=?, expires=?, recovery=1 WHERE owner=?",
                   (secrets.token_hex(24), time.time() + ttl, row["owner"]))
        row = db.execute("SELECT * FROM main.leases WHERE owner=?", (row["owner"],)).fetchone()
    return _lease(row)


def _check(db, row):
    for card, fingerprint in json.loads(row["approval"]).get("group", {}).items():
        member = _task(db, card)
        if not _clear(member) or member["status"] != "doing" or member["fingerprint"] != fingerprint:
            raise RuntimeError("group changed")
    task = _task(db, row["card"])
    if (not _clear(task) or task["status"] != "doing"
            or task["fingerprint"] != row["current"]
            or not _ready(db, json.loads(row["approval"]))):
        raise RuntimeError("reservation changed")


def claim(board: Path, ledger: Path, candidates: list[dict], owner: str,
          host: str, ttl: int):
    _ttl(ttl)
    if not isinstance(owner, str) or not owner.strip() or host not in ("mac", "worker"):
        raise ValueError("invalid owner or host")
    approved = {}
    for c in candidates:
        if (not isinstance(c, dict) or set(c) != {"card", "fingerprint", "dependencies", "host"}
                or c["host"] not in ("mac", "worker") or type(c["dependencies"]) is not list
                or not isinstance(c["fingerprint"], str)
                or not re.fullmatch("[0-9a-f]{64}", c["fingerprint"])):
            raise ValueError("invalid approval")
        _id(c["card"])
        for dep in c["dependencies"]:
            _id(dep)
        if c["card"] in approved:
            raise ValueError("duplicate approval")
        approved[c["card"]] = c
    with _db(board, ledger) as db:
        def owned():
            return db.execute("SELECT * FROM main.leases WHERE owner=?", (owner,)).fetchone()

        row = owned()
        if row:
            c = approved.get(row["card"])
            if not c or c["host"] != host or json.loads(row["approval"]) != c:
                return None
            _check(db, row)
            return _renew(db, row, ttl)
        eligible = []
        for card, c in approved.items():
            if c["host"] != host:
                continue
            t = _task(db, card)
            if (not _clear(t) or t["status"] != "todo" or t["fingerprint"] != c["fingerprint"]
                    or not _ready(db, c)
                    # BEGIN IMMEDIATE serializes claims. Every live group member is
                    # reserved, even if a board edit has returned it to todo.
                    or db.execute("""SELECT 1 FROM main.leases AS l
                       WHERE l.card IS NOT NULL AND (l.card=? OR EXISTS (
                           SELECT 1 FROM json_each(l.approval, '$.group') WHERE key=?))""",
                                  (card, card)).fetchone()):
                continue
            eligible.append((_PRIORITY.index(t["priority"]), t["position"], t["id"], card))
        if not eligible:
            return None
        card = min(eligible)[-1]
        _move(db, card, "todo", "doing")
        _note(db, card, "Pi default · " + owner + " · " + host + " · isolated proposal")
        db.execute("INSERT INTO main.leases VALUES (?,?,?,?,?,?,0)",
                   (owner, card, json.dumps(approved[card]), _task(db, card)["fingerprint"],
                    secrets.token_hex(24), time.time() + ttl))
        return _lease(owned())


def _live(db, lease):
    row = db.execute("""SELECT * FROM main.leases WHERE owner=? AND card=? AND token=?""",
                     (lease["owner"], lease["card"], lease["token"])).fetchone()
    if not row or row["expires"] <= time.time():
        raise RuntimeError("stale or expired lease")
    _check(db, row)
    return row


def heartbeat(board, ledger, lease, ttl):
    _ttl(ttl)
    with _db(board, ledger) as db:
        row = _live(db, lease)
        expires = time.time() + ttl
        db.execute("UPDATE main.leases SET expires=? WHERE owner=?", (expires, row["owner"]))
        return dict(_lease(row), expires=expires)


def _note(db, card, message):
    db.execute("INSERT INTO b.comments(task_id,author,body) VALUES (?, 'Captain', ?)",
               (_id(card), message))


def hold_run(board, ledger, run, phases):
    """Revoke even a claim committed just before a crash writing its first checkpoint."""
    if not re.fullmatch("[a-f0-9]{32}", run):
        raise ValueError("invalid run")
    if not ledger.exists():
        return
    with _db(board, ledger) as db:
        rows = db.execute("""SELECT owner, card, approval FROM main.leases
            WHERE owner GLOB ? AND card IS NOT NULL""", (run + "-[0-9]*",)).fetchall()
        for owner, card, approval in rows:
            db.execute("UPDATE main.leases SET card=NULL WHERE owner=?", (owner,))
            for member in json.loads(approval).get("group", [card]):
                if _task(db, member):
                    phase = phases.get(owner, "claim")
                    _note(db, member, "Captain stopped at " + phase + " · " + owner
                          + ". Inspect checkpoint before returning to todo.")


def finish(board, ledger, lease, status, note=None):
    if status not in ("review", "todo"):
        raise ValueError("invalid finish status")
    with _db(board, ledger) as db:
        retired = db.execute("SELECT token FROM main.leases WHERE owner=? AND card IS NULL",
                             (lease["owner"],)).fetchone()
        if retired and retired[0] == lease["token"]:
            return
        row = _live(db, lease)
        if status == "todo" and row["recovery"]:
            raise RuntimeError("recovered work requires reconciliation")
        for card in json.loads(row["approval"]).get("group", [row["card"]]):
            _move(db, card, "doing", status)
            if note:
                _note(db, card, note)
        # Retire this owner permanently so a delayed claim replay cannot start new work.
        db.execute("UPDATE main.leases SET card=NULL WHERE owner=?", (row["owner"],))
