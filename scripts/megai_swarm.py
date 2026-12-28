#!/usr/bin/env python3
"""Goal and swarm ledger for a T3 Code captain thread: approval, limits and measured spend.

The captain reserves a slot here before each delegate_task. Approval, agent status, models and
token use are read (read-only) from T3's own database, so the captain cannot report them itself.
Anything that cannot be read refuses the next wave.
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
from pathlib import Path

SHAPES = ("goal", "hillclimb", "sweep", "build")
SETTLED = {"completed", "failed", "interrupted", "cancelled"}
PER_AGENT = 150_000  # fresh tokens assumed for an unfinished agent until this swarm has its own average
STALL = 2  # measured waves without a new best before a hillclimb stops
LIMITS = ("tokens", "agents", "concurrent", "waves", "hours", "models")
TIME = "%Y-%m-%dT%H:%M:%S.%fZ"


class Refused(Exception):
    pass


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime(TIME)[:-4] + "Z"


def hours_since(stamp):
    then = datetime.datetime.strptime(stamp, TIME).replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - then).total_seconds() / 3600


class T3:
    def __init__(self):
        path = Path(os.environ.get("T3_STATE_DB") or Path.home() / ".t3/userdata/statev2.sqlite")
        if not path.is_file():
            raise Refused(f"T3 state not found at {path}; swarms run only on the T3 Code machine")
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)

    def rows(self, sql, *args):
        try:
            return self.db.execute(sql, args).fetchall()
        except sqlite3.Error as error:
            raise Refused(f"cannot read T3 state: {error}")

    def model(self, thread):
        row = self.rows("select json_extract(payload_json,'$.modelSelection.model') "
                        "from orchestration_v2_projection_threads where thread_id=?", thread)
        if not row:
            raise Refused(f"T3 has no thread {thread}")
        return row[0][0]

    def task(self, task):
        row = self.rows("select thread_id, child_thread_id, status, coalesce(started_at, updated_at) "
                        "from orchestration_v2_projection_subagents where subagent_id=?", task)
        return row[0] if row else None

    def crew(self, thread, since):
        return [r[0] for r in self.rows(
            "select subagent_id from orchestration_v2_projection_subagents "
            "where thread_id=? and coalesce(started_at, updated_at)>=?", thread, since)]

    def tokens(self, thread, since=""):
        """Fresh tokens: uncached input plus output of every finished turn of a thread."""
        usage = "coalesce(json_extract(payload_json,'$.turnTokenUsage.%s'),0)"
        return self.rows(
            f"select coalesce(sum({usage % 'inputTokens'} - {usage % 'cachedInputTokens'} + "
            f"{usage % 'outputTokens'}),0) from orchestration_v2_projection_provider_turns "
            "where thread_id=? and coalesce(started_at,'')>=?", thread, since)[0][0]

    def human_reply(self, thread, since, code):
        """A message a person typed after the proposal; agent, system and scheduled ones never count."""
        for at, text in self.rows(
                "select created_at, json_extract(payload_json,'$.text') from orchestration_v2_projection_messages "
                "where thread_id=? and role='user' and created_at>? "
                "and json_extract(payload_json,'$.createdBy')='user' "
                "and json_extract(payload_json,'$.scheduledTaskId') is null order by created_at desc", thread, since):
            if re.match(rf"\W*ok\s+{code}\b", text or "", re.IGNORECASE):
                return at, text.strip()
        return None


# ---------------------------------------------------------------- state

def home():
    path = Path(os.environ.get("MEGAI_SWARM_HOME") or Path.home() / ".local/state/megai-swarm")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


@contextlib.contextmanager
def locked():
    with open(home() / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def every():
    return [json.loads(p.read_text()) for p in sorted(home().glob("*.json"))]


def load(swarm):
    path = home() / f"{swarm}.json"
    if not re.fullmatch(r"sw-[0-9a-f]{8}", swarm) or not path.is_file():
        raise Refused(f"no swarm {swarm}")
    return json.loads(path.read_text())


def save(s):
    path = home() / f"{s['id']}.json"
    temp = path.with_suffix(".tmp")
    with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        json.dump(s, handle, indent=1)
    os.replace(temp, path)


# ---------------------------------------------------------------- spec

def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{name} must be non-empty text")
    return value.strip()


def check_limits(limits):
    if set(limits) - set(LIMITS):
        raise Refused(f"unknown limits: {', '.join(sorted(set(limits) - set(LIMITS)))}")
    for name in ("agents", "concurrent", "waves"):
        if type(limits.get(name)) is not int or limits[name] < 1:
            raise Refused(f"limits.{name} must be a whole number of at least 1")
    if type(limits.get("hours")) not in (int, float) or not limits["hours"] > 0:
        raise Refused("limits.hours must be above 0")
    if "tokens" not in limits or not (limits["tokens"] is None or type(limits["tokens"]) is int and limits["tokens"] > 0):
        raise Refused("limits.tokens must be a whole number, or null for no spend limit")
    limits.setdefault("models", [])
    if not isinstance(limits["models"], list) or not all(isinstance(m, str) for m in limits["models"]):
        raise Refused("limits.models must be a list of model ids")
    return limits


def check_spec(spec):
    if not isinstance(spec, dict) or set(spec) - {"title", "proof", "shape", "metric", "items", "parts", "limits"}:
        raise Refused("spec takes title, proof, shape, metric, items, parts and limits")
    shape = spec.setdefault("shape", "goal")
    if shape not in SHAPES:
        raise Refused(f"shape is one of {', '.join(SHAPES)}")
    spec["title"], spec["proof"] = text(spec.get("title"), "title"), text(spec.get("proof"), "proof")
    metric = spec.get("metric")
    if shape == "hillclimb" and not metric:
        raise Refused("a hillclimb needs a metric")
    if metric:
        text(metric.get("name"), "metric.name")
        if any(type(metric.get(k)) not in (int, float) for k in ("baseline", "target")) \
                or metric["baseline"] == metric["target"]:
            raise Refused("metric needs a measured baseline and a different target, both numbers")
    if shape == "sweep":
        items = spec.get("items")
        if not items or len({text(i, "item") for i in items}) != len(items):
            raise Refused("a sweep needs a list of unique items")
    if shape == "build":
        parts = spec.get("parts") or []
        if len(parts) < 2 or len({text(p.get("name"), "part.name") for p in parts}) != len(parts):
            raise Refused("a build needs at least two uniquely named parts")
        seen = []
        for part in parts:
            if not part.get("paths"):
                raise Refused(f"part {part['name']} owns no paths")
            for path in part["paths"]:
                clean = text(path, "path").strip("/") + "/"
                if "*" in clean or ".." in clean.split("/") or clean in ("./", "/"):
                    raise Refused(f"path {path} must be a plain file or folder inside the repository")
                for other, owner in seen:
                    if owner != part["name"] and (clean.startswith(other) or other.startswith(clean)):
                        raise Refused(f"parts {owner} and {part['name']} overlap at {path}")
                seen.append((clean, part["name"]))
    return spec, check_limits(spec.pop("limits", None) or {})


# ---------------------------------------------------------------- derived

def live(s):
    return [x for x in s["slots"] if x["verdict"] != "released"]


def state(slot, t3):
    if slot["verdict"]:
        return slot["verdict"]
    if not slot["task"]:
        return "reserved"
    task = t3.task(slot["task"])
    return task[2] if task else "unknown"


def busy(s, t3):
    return [x for x in live(s) if not x["verdict"] and state(x, t3) not in SETTLED]


def wave(s):
    return max((x["wave"] for x in live(s)), default=0)


def spend(s, t3):
    """(measured fresh tokens of the captain and its crew, assumed cost of one unfinished agent)."""
    crew, finished = 0, []
    for slot in s["slots"]:
        task = slot["task"] and t3.task(slot["task"])
        if task and task[1]:
            used = t3.tokens(task[1])
            crew += used
            if task[2] in SETTLED and used:
                finished.append(used)
    own = t3.tokens(s["thread"], s["approved_at"]) if s["approved_at"] else 0
    return crew + own, (sum(finished) // len(finished) if len(finished) > 1 else PER_AGENT)


def untracked(s, t3):
    """Agents the captain started after approval that no swarm of its thread recorded."""
    if not s["approved_at"]:
        return []
    known = {x["task"] for other in every() if other["thread"] == s["thread"] for x in other["slots"]}
    return [task for task in t3.crew(s["thread"], s["approved_at"]) if task not in known]


def allowed(s):
    return s["limits"]["models"] or [s["model"]]


def better(s, a, b):
    metric = s["spec"]["metric"]
    return a < b if metric["target"] < metric["baseline"] else a > b


def reached(s):
    metric = s["spec"]["metric"]
    return bool(s["measures"]) and not better(s, metric["target"], s["measures"][-1]["value"])


def stalled(s):
    best, flat = s["spec"]["metric"]["baseline"], 0
    for m in s["measures"]:
        if better(s, m["value"], best):
            best, flat = m["value"], 0
        elif m["revision"] == s["revision"]:
            flat += 1
    return flat >= STALL


def work(s):
    spec = s["spec"]
    return spec.get("items", []) if spec["shape"] == "sweep" else [p["name"] for p in spec.get("parts") or []] \
        if spec["shape"] == "build" else []


def accepted(s):
    return {x["label"] for x in s["slots"] if x["verdict"] == "accepted"}


def code(s):
    blob = json.dumps([s["id"], s["revision"], s["spec"], s["limits"]], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:4]


def millions(n):
    return "no limit" if n is None else f"{n / 1e6:.2f}M"


# ---------------------------------------------------------------- output

def card(s, t3):
    spec, limits = s["spec"], s["limits"]
    out = [f"### {'Swarm' if spec['shape'] != 'goal' else 'Goal'}: {spec['title']}  `{s['id']}`",
           f"**Shape:** {spec['shape']}", f"**Proof:** {spec['proof']}"]
    if spec.get("metric"):
        m = spec["metric"]
        out.append(f"**Metric:** {m['name']} {m['baseline']} → {m['target']}")
    if work(s):
        out.append(f"**Work ({len(work(s))}):** " + ", ".join(work(s)))
    used = {}
    if s["approved_at"]:
        used = {"tokens": millions(spend(s, t3)[0]), "agents": len(live(s)), "waves": wave(s),
                "hours": f"{hours_since(s['approved_at']):.1f}"}
    out += ["", "| Limit | Allowed | Used so far |", "| --- | --- | --- |"]
    for label, key, value in (("Spend (fresh tokens)", "tokens", millions(limits["tokens"])),
                              ("Agents in total", "agents", limits["agents"]),
                              ("Agents at once", "concurrent", limits["concurrent"]),
                              ("Waves", "waves", limits["waves"]), ("Hours", "hours", limits["hours"]),
                              ("Models", "models", ", ".join(map(str, allowed(s))))):
        out.append(f"| {label} | {value} | {used.get(key, '—')} |")
    out += ["", f"Nothing starts until you reply **`ok {code(s)}`**. To change a limit, just say so."]
    return "\n".join(out)


def report(s, t3):
    spent, _ = spend(s, t3)
    limits = s["limits"]
    elapsed = hours_since(s["approved_at"]) if s["approved_at"] else 0
    out = [f"{s['id']} [{s['status']}] {s['spec']['shape']}: {s['spec']['title']}",
           f"  proof: {s['spec']['proof']}",
           f"  spend {millions(spent)}/{millions(limits['tokens'])}, agents {len(live(s))}/{limits['agents']}, "
           f"running {len(busy(s, t3))}/{limits['concurrent']}, waves {wave(s)}/{limits['waves']}, "
           f"hours {elapsed:.1f}/{limits['hours']}, models {', '.join(map(str, allowed(s)))}"]
    if s["status"] == "proposed":
        out.append(f"  waiting for the reply `ok {code(s)}`")
    if s["spec"].get("metric"):
        m = s["spec"]["metric"]
        values = " → ".join(str(x["value"]) for x in s["measures"]) or "not measured yet"
        out.append(f"  {m['name']}: baseline {m['baseline']}, target {m['target']}, measured {values}")
    for slot in live(s):
        out.append(f"  slot {slot['n']} (wave {slot['wave']}) {slot['label']}: {state(slot, t3)}"
                   + (f" task={slot['task']}" if slot["task"] and not slot["verdict"] else "")
                   + (f" — {slot['note']}" if slot["note"] else ""))
    if work(s):
        out.append(f"  done {len(accepted(s))}/{len(work(s))}; open: "
                   + (", ".join(w for w in work(s) if w not in accepted(s)) or "none"))
    out += [f"  note: {n}" for n in s["notes"]]
    out += [f"  UNTRACKED agent (adopt it): {task}" for task in untracked(s, t3)]
    return "\n".join(out)


# ---------------------------------------------------------------- commands

def need(s, *statuses):
    if s["status"] not in statuses:
        hint = f" (waiting for the reply `ok {code(s)}`)" if s["status"] == "proposed" else ""
        raise Refused(f"{s['id']} is {s['status']}{hint}")


def slot_of(s, n):
    for slot in live(s):
        if slot["n"] == n:
            return slot
    raise Refused(f"no slot {n}")


def add_slot(s, label, number):
    slot = {"n": len(s["slots"]) + 1, "wave": number, "label": label, "task": None, "verdict": None, "note": ""}
    s["slots"].append(slot)
    return slot


def reserve(s, t3, labels, model):
    need(s, "active")
    limits, count = s["limits"], len(labels)
    open_slots = [x for x in live(s) if not x["verdict"]]
    review = [str(x["n"]) for x in open_slots if state(x, t3) in SETTLED]
    if review:
        raise Refused(f"Review first: slot {', '.join(review)} finished without accept or reject")
    lost = untracked(s, t3)
    if lost:
        raise Refused(f"Untracked agents: adopt or cancel them first: {', '.join(lost)}")
    running = len(busy(s, t3))
    model = model or s["model"]
    if hours_since(s["approved_at"]) >= limits["hours"]:
        raise Refused(f"Time limit reached: {limits['hours']} hours")
    if len(live(s)) + count > limits["agents"]:
        raise Refused(f"Agent limit reached: {len(live(s))} used + {count} > {limits['agents']}")
    if running + count > limits["concurrent"]:
        raise Refused(f"Machine limit reached: {running} running + {count} > {limits['concurrent']} at once")
    if wave(s) >= limits["waves"]:
        raise Refused(f"Wave limit reached: {limits['waves']}")
    if model not in allowed(s):
        raise Refused(f"Model limit reached: {model} is not in {', '.join(map(str, allowed(s)))}")
    if limits["tokens"] is not None:
        spent, each = spend(s, t3)
        if spent + (running + count) * each > limits["tokens"]:
            raise Refused(f"Spend limit reached: {millions(spent)} used + {running + count} unfinished agents x "
                          f"{millions(each)} > {millions(limits['tokens'])}")
    if work(s):
        taken = accepted(s) | {x["label"] for x in open_slots}
        bad = [x for x in labels if x not in work(s) or x in taken]
        if bad or len(set(labels)) != count:
            raise Refused(f"not open work: {', '.join(bad) or 'a label is repeated'}")
    if s["spec"]["shape"] == "hillclimb" and wave(s):
        if not any(m["wave"] == wave(s) for m in s["measures"]):
            raise Refused(f"measure the metric after wave {wave(s)} before starting another")
        if stalled(s):
            raise Refused(f"No progress: {STALL} measured waves without a new best; revise the plan or end")
    number = wave(s) + 1
    return [add_slot(s, label, number) for label in labels]


def register(s, t3, slot, task_id):
    """Bind a T3 task to a slot; returns why its model is not allowed, if it is not."""
    task = t3.task(task_id)
    if not task or task[0] != s["thread"]:
        raise Refused(f"T3 shows no task {task_id} started by this captain thread")
    if task[3] < s["approved_at"]:
        raise Refused("that task started before this swarm was approved")
    if any(x["task"] == task_id for other in every() for x in other["slots"]) \
            or any(x["task"] == task_id for x in s["slots"]):
        raise Refused("that task is already recorded")
    slot["task"] = task_id
    try:
        model = task[1] and t3.model(task[1])
    except Refused:  # a provider-native subagent has no T3 thread of its own
        model = None
    if model and model not in allowed(s):
        slot["note"] = f"model {model} is not allowed"
        return f"Model limit reached: task_cancel {task_id} now, then reject slot {slot['n']}"
    return None


def finish(s, t3, met, proof):
    need(s, "active", "paused", "proposed")
    if met:
        need(s, "active")
        if busy(s, t3):
            raise Refused("agents are still running")
        if any(not x["verdict"] for x in live(s)) or untracked(s, t3):
            raise Refused("every agent result needs accept or reject before the goal is met")
        if s["spec"].get("metric") and not reached(s):
            raise Refused("the last measured value has not reached the target")
        missing = [w for w in work(s) if w not in accepted(s)]
        if missing:
            raise Refused(f"not accepted yet: {', '.join(missing)}")
    s["status"] = "met" if met else "stopped"
    s["result"] = proof


def run(args, stdin):
    if args.command in ("status", "list"):
        swarms = [load(args.swarm)] if getattr(args, "swarm", None) else \
            [s for s in every() if args.all or s["status"] not in ("met", "stopped")]
        if not swarms:
            return "No open goals or swarms."
        t3 = T3()
        return "\n\n".join(report(s, t3) for s in swarms)
    t3 = T3()
    if args.command == "propose":
        spec, limits = check_spec(json.loads(stdin.read()))
        model = t3.model(args.thread)
        s = {"id": "sw-" + secrets.token_hex(4), "thread": args.thread, "model": model, "spec": spec,
             "limits": limits, "revision": 1, "status": "proposed", "pending_since": now(), "approved_at": None,
             "approvals": [], "slots": [], "measures": [], "notes": [], "result": None}
        save(s)
        return card(s, t3)
    s = load(args.swarm)
    out = None
    if args.command == "approve":
        need(s, "proposed")
        reply = t3.human_reply(s["thread"], s["pending_since"], code(s))
        if not reply:
            raise Refused(f"no message from the user saying `ok {code(s)}` after the proposal")
        s["approvals"].append({"code": code(s), "at": reply[0], "reply": reply[1]})
        s["approved_at"] = s["approved_at"] or reply[0]
        s["status"] = "active"
        out = f"{s['id']} approved. Reserve slots before every delegate_task."
    elif args.command == "revise":
        need(s, "proposed", "active", "paused")
        change = json.loads(stdin.read())
        s["limits"] = check_limits({**s["limits"], **change})
        s["revision"] += 1
        s["status"], s["pending_since"] = "proposed", now()
        out = card(s, t3)
    elif args.command == "reserve":
        slots = reserve(s, t3, args.label, args.model)
        out = "\n".join(f"slot {x['n']}: {x['label']}" for x in slots) + \
            "\nStart one delegate_task per slot (the child must not delegate), then attach its taskId."
    elif args.command in ("attach", "adopt"):
        if not s["approved_at"]:
            need(s, "active")
        need(s, "active", "paused", "proposed")  # a pending revision must not lose a running agent
        if args.command == "attach":
            slot = slot_of(s, args.slot)
            if slot["task"] or slot["verdict"]:
                raise Refused(f"slot {args.slot} is not waiting for a task")
        else:
            slot = add_slot(s, args.label, max(wave(s), 1))
        problem = register(s, t3, slot, args.task)
        if problem:
            save(s)
            raise Refused(problem)
        out = f"slot {slot['n']} attached"
    elif args.command == "release":
        slot = slot_of(s, args.slot)
        if slot["task"] or slot["verdict"]:
            raise Refused("only a slot whose agent never started can be released")
        slot["verdict"] = "released"
        out = f"slot {args.slot} released"
    elif args.command in ("accept", "reject"):
        slot = slot_of(s, args.slot)
        if slot["verdict"] or state(slot, t3) not in SETTLED:
            raise Refused(f"slot {args.slot} is {state(slot, t3)}; judge only a finished, unjudged agent")
        slot["verdict"], slot["note"] = args.command + "ed", args.note
        out = f"slot {args.slot} {slot['verdict']}"
    elif args.command == "measure":
        need(s, "active")
        if not s["spec"].get("metric"):
            raise Refused("this goal has no metric")
        s["measures"].append({"value": args.value, "at": now(), "wave": wave(s), "revision": s["revision"]})
        out = "Target reached." if reached(s) else "No progress; stop and rethink." if stalled(s) else "Recorded."
    elif args.command == "note":
        s["notes"].append(args.text)
        out = "noted"
    elif args.command == "pause":
        need(s, "active")
        s["status"] = "paused"
        out = "paused: running agents continue, nothing new starts"
    elif args.command == "resume":
        need(s, "paused")
        s["status"] = "active"
        out = "resumed"
    elif args.command == "end":
        running = [x["task"] for x in busy(s, t3) if x["task"]]
        finish(s, t3, args.met is not None, args.met or args.stopped)
        out = f"{s['id']} {s['status']}. " + report(s, t3)
        if running:
            out += f"\nStill running, task_cancel them: {', '.join(running)}"
    save(s)
    return out


def parser():
    p = argparse.ArgumentParser(prog="megai-swarm", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, help, swarm=True):
        cmd = sub.add_parser(name, help=help)
        if swarm:
            cmd.add_argument("swarm")
        return cmd

    add("propose", "new goal or swarm; JSON spec on stdin", False).add_argument("--thread", required=True)
    add("approve", "activate after the user replied `ok CODE`")
    add("revise", "change limits (partial JSON on stdin); needs a new approval")
    cmd = add("reserve", "one wave: a slot per label")
    cmd.add_argument("label", nargs="+")
    cmd.add_argument("--model")
    cmd = add("attach", "bind a started task to its slot")
    cmd.add_argument("slot", type=int)
    cmd.add_argument("task")
    cmd = add("adopt", "record an agent started without a slot")
    cmd.add_argument("task")
    cmd.add_argument("--label", default="adopted")
    add("release", "free a slot whose agent did not start").add_argument("slot", type=int)
    for name in ("accept", "reject"):
        cmd = add(name, f"{name} a finished agent's result after checking it")
        cmd.add_argument("slot", type=int)
        cmd.add_argument("--note", required=name == "reject", default="")
    add("measure", "record the metric").add_argument("value", type=float)
    add("note", "keep a plan note").add_argument("text")
    add("pause", "start nothing new")
    add("resume", "continue a paused goal")
    cmd = add("end", "close as met or stopped")
    outcome = cmd.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--met", metavar="EVIDENCE")
    outcome.add_argument("--stopped", metavar="REASON")
    for name in ("status", "list"):
        cmd = add(name, "goals, limits, spend and agents", False)
        cmd.add_argument("swarm", nargs="?")
        cmd.add_argument("--all", action="store_true", help="include ended ones")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        with locked():
            print(run(args, sys.stdin))
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 3
    except (OSError, ValueError, TypeError, AttributeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
