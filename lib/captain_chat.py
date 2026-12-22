"""Pi /captain adapter. T3 is the only source of run state and approvals."""
import hashlib
import json
import re
import subprocess
import sys

PLAN, DISPATCH = "megai-captain", "megai-dispatch"
ACTIVE = {"running", "waiting", "paused"}
HELP = """/captain start <maqsad> [| mezon | mezon ...]
/captain status [ID]
/captain pause|resume|save|stop [ID]
/captain dispatch ID mac|worker T1=megai#1 T2=megai#2 ...
Start faqat reja tuzadi. Pause va resume savol chiqqanda ishlaydi.
/captain details ID KOD [sahifa]
/captain approve ID KOD — kartalar bo‘yicha ijro
/captain deliver ID KOD — Mac’da test va o‘tsa origin/dev’ga push
Tasdiq uchun /captain status bergan aniq buyruqni yuboring."""


def t3(*args):
    p = subprocess.run(["t3", "workflow", *args], capture_output=True, text=True, timeout=25)
    if p.returncode:
        raise ValueError("T3 so‘rovni bajarmadi. Ulanish va joriy holatni /captain status bilan tekshiring.")
    if "--json" in args:
        return json.loads(p.stdout)


def summary(run):
    return {key: run[key] for key in ("runId", "workflow", "title", "status")}


def inspect(rid):
    if not re.fullmatch("[0-9a-f]{32}", rid):
        raise ValueError("To‘liq 32 belgili run ID kerak.")
    run = t3("show", rid, "--json")["run"]
    if run["runId"] != rid or run["workflow"] not in (PLAN, DISPATCH):
        raise ValueError("Bu Captain ishi emas.")
    return run


def gate(run, question):
    """Only an exact live dispatch question can supply a confirmation."""
    if (run["workflow"] != DISPATCH or run["version"] != 1 or run["status"] != "waiting"
            or not question or question["runId"] != run["runId"] or question["kind"] != "dispatch"):
        return None
    req, name = question["request"], question["name"]
    if re.fullmatch(r"approve-[1-9][0-9]*", name):
        action = "approve"
    elif re.fullmatch(r"task-[1-9][0-9]*-factory-[1-9][0-9]*", name):
        action = "deliver"
    else:
        return None
    if req["kind"] != "dispatch" or req["choices"] != [action, "pause", "cancel"]:
        return None
    data = req["data"]
    if data["host"] not in ("mac", "worker") or data["provider"] != "pi/default":
        return None
    if action == "approve":
        cards = {item["task"]["id"]: item["approval"]["card"] for item in data["items"]}
        if not cards or len(cards) != len(data["items"]):
            return None
        info = dict(cards=cards, planId=data["plan"], goal=data["goal"])
    else:
        sha, verdict = data["sha"], data["verdict"]
        if (not re.fullmatch("[a-f0-9]{40}", sha) or verdict["sha"] != sha
                or verdict["passed"] is not True or not verdict["evidence"].strip() or not data["diff"]):
            return None
        info = dict(card=data["card"], sha=sha, base=data["base"], target="origin/dev",
                    evidence=verdict["evidence"])
    # A binding, not a password: T3 access remains the trust boundary. Include
    # the complete snapshot and ask name so pause/resume invalidates old text.
    body = json.dumps([run["runId"], name, question["askedAt"], req], sort_keys=True)
    code = hashlib.sha256(body.encode()).hexdigest()[:16]
    key = f'{run["runId"]} {code}'
    return dict(info, host=data["host"], confirm=f"/captain {action} {key}",
                details=f"/captain details {key}")


def decision(verb, args):
    if len(args) != 2 and not (verb == "details" and len(args) == 3):
        raise ValueError(HELP)
    rid, code, *page = args
    run = inspect(rid)
    q = current(rid)
    info = gate(run, q)
    if not info or info["details"] != f"/captain details {rid} {code}":
        raise ValueError("Tasdiq mos emas yoki eskirgan. /captain status orqali tekshiring.")
    if verb == "details":
        data = q["request"]["data"]
        content = data["diff"] if "sha" in info else json.dumps(
            {k: data[k] for k in ("goal", "acceptance", "items")}, ensure_ascii=False, indent=2)
        pages = (len(content) + 3999) // 4000
        if page and (not re.fullmatch("[1-9][0-9]{0,3}", page[0]) or int(page[0]) > pages):
            raise ValueError(f"Sahifa: 1–{pages}")
        n = int(page[0]) if page else 1
        return dict(runId=rid, page=n, pages=pages, pageText=content[(n-1)*4000:n*4000],
                    nextPage=f'{info["details"]} {n+1}' if n < pages else None)
    if info["confirm"] != f"/captain {verb} {rid} {code}":
        raise ValueError("Amal mos emas. /captain status orqali tekshiring.")
    # Target the exact wait, never a channel or a future task. Retries share a signal ID.
    t3("signal", json.dumps(dict(choice=verb)), "--run", rid, "--wait", q["name"],
       "--id", f"captain-{rid}-{code}")
    return dict(runId=rid, sent=verb, checkpoint=q["name"], **{k: info[k] for k in ("card", "sha") if k in info})


def current(rid):
    questions = [q for q in t3("questions", "--json") if q["runId"] == rid]
    return questions[0] if len(questions) == 1 else None


def report(run, question=None):
    out = summary(run)
    if question:
        request = question["request"]
        out.update(question=request["title"], choices=request["choices"])
        if "resume" in request["choices"]:
            out["hold"] = True
        if run["workflow"] == PLAN and "save" in request["choices"]:
            out["plan"] = request["data"]
        out.update(gate(run, question) or {})
    if run["status"] == "completed":
        out["plan" if run["workflow"] == PLAN else "delivered"] = run["result"]
    return out


def begin(workflow, payload):
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    key = "chat-" + hashlib.sha256(body.encode()).hexdigest()
    run = t3("start", workflow, "--key", key, "--input", body, "--json")["run"]
    return summary(run)


def goal_input(text):
    goal, *criteria = (s.strip() for s in text.split("|"))
    if not criteria:
        criteria = ["Har bir vazifa maqsadga bog‘langan va natijasi tekshiriladi."]
    if len(criteria) > 20 or any(not s or len(s.encode("utf-16-le")) > 2 * limit
                                 for s, limit in [(goal, 1000), *((c, 500) for c in criteria)]):
        raise ValueError("Maqsad 1–1000 belgi, har bir mezon 1–500 belgi (ko‘pi bilan 20 ta).")
    return dict(goal=goal, acceptance=criteria)


def plan(text):
    return begin(PLAN, goal_input(text))


def dispatch(args):
    if len(args) < 3 or args[1] not in ("mac", "worker"):
        raise ValueError(HELP)
    rid, host, *pairs = args
    cards = {}
    for pair in pairs:
        match = re.fullmatch(r"(T[1-9][0-9]?)=(megai#[1-9][0-9]{0,18})", pair)
        if (not match or int(match[2][6:]) > 2**63 - 1
                or match[1] in cards or match[2] in cards.values()):
            raise ValueError("Har bir vazifaga alohida karta kerak: T1=megai#123")
        cards[match[1]] = match[2]
    run = inspect(rid)
    if (run["workflow"] != PLAN or run["version"] != 3 or run["status"] != "completed"
            or set(cards) != {task["id"] for task in run["result"]["tasks"]}):
        raise ValueError("Saqlangan v3 reja va barcha vazifalarga mos kartalar kerak.")
    return begin(DISPATCH, dict(plan=rid, cards=cards, host=host))


def command(line):
    if len(line) > 12000 or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", line):
        raise ValueError("Bitta qisqa qator kiriting.")
    verb, _, tail = line.strip().partition(" ")
    args = tail.split()
    if verb in ("", "help"):
        return HELP
    if verb == "start":
        return plan(tail)
    if verb == "dispatch":
        return dispatch(args)
    if verb in ("approve", "deliver", "details"):
        return decision(verb, args)
    if verb not in ("status", "pause", "resume", "save", "stop") or len(args) > 1:
        raise ValueError(HELP)
    if args:
        rid = args[0]
    else:
        page = t3("list", "--limit", "500", "--json")
        runs = [r for r in page if r["workflow"] in (PLAN, DISPATCH)]
        active = [r for r in runs if r["status"] in ACTIVE]
        if len(active) != 1 or len(page) == 500:
            if verb != "status":
                raise ValueError("Yagona faol ish topilmadi. /captain status orqali aniq ID tanlang.")
            return dict(active=list(map(summary, active)), recent=list(map(summary, runs[:5])),
                        truncated=len(page) == 500)
        rid = active[0]["runId"]
    run = inspect(rid)
    if verb == "stop":
        if run["status"] not in ACTIVE:
            raise ValueError("Ish allaqachon yakunlangan.")
        t3("cancel", rid)
        return report(inspect(rid))
    question = current(rid)
    if verb == "status":
        return report(run, question)
    if (not question or verb not in question["request"]["choices"]
            or (verb == "save" and run["workflow"] != PLAN)):
        raise ValueError("Hozir bunday tanlov yo‘q. /captain status orqali savolni tekshiring.")
    t3("signal", json.dumps(dict(choice=verb)), "--run", rid, "--wait", question["name"])
    return dict(runId=rid, sent=verb, checkpoint=question["name"])


def render(result):
    if isinstance(result, str):
        return result
    text = json.dumps(result, ensure_ascii=False)
    if len(text.encode()) <= 40000:
        return text
    if "runId" in result:
        short = summary(result)
    else:
        short = {key: [summary(r) for r in result[key][:3]] for key in ("active", "recent")}
    return json.dumps(dict(short, truncated=True, full="T3 → Workflows"), ensure_ascii=False)


if __name__ == "__main__":
    try:
        print(render(command(sys.stdin.read(12002).removesuffix("\n"))))
    except ValueError as error:
        sys.exit(str(error))
    except (OSError, subprocess.TimeoutExpired, KeyError, TypeError):
        sys.exit("T3 javobi olinmadi. Qayta yuborishdan oldin /captain status orqali tekshiring.")
