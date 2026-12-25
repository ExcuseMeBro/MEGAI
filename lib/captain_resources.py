"""Read-only Captain capacity and duration policy. No state, daemons or config writes."""
import json
import os
import re
import stat
import time
import subprocess
from pathlib import Path

GiB = 1024 ** 3
MIN_WINDOW, MAX_WINDOW = 15, 4 * 3600
RESOURCE_BIN = Path.home() / ".local/bin/megai-task-resources"
WORKER_BIN = Path.home() / ".local/bin/worker"
_KINDS = {
    "plan": (30, 120), "review": (60, 300), "docs": (45, 240),
    "code": (120, 600), "test": (90, 600), "tests": (90, 600),
    "build": (60, 600), "check": (30, 180), "default": (60, 360),
}


def _run(cmd, timeout=8):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                              timeout=timeout, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None


def _nonneg(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _zero(host, reason, **extra):
    return {"capacity": 0, "host": host, "reason": reason, **extra}


def _json_file(path, limit=1_000_000):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stopped():
    if os.environ.get("MEGAI_CAPTAIN_STOP", "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    path = Path(os.environ.get("MEGAI_CAPTAIN_STOP_FILE",
                               Path.home() / ".config/megai/captain.stop"))
    return os.path.lexists(path)


def _fleet_mode():
    path = Path(os.environ.get("FLEET_MODE_FILE", Path.home() / ".config/fleet/mode"))
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16:
            return "mac"
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return "mac"
    text = text[:-1] if text.endswith("\n") else text
    return text if text in {"mac", "mac+worker", "auto"} else "mac"


def _provider_ready(*, direct=False):
    agent = Path(os.environ.get("PI_CODING_AGENT_DIR", Path.home() / ".pi/agent"))
    settings = _json_file(agent / "settings.json")
    if not isinstance(settings, dict):
        return False
    provider, model = settings.get("defaultProvider"), settings.get("defaultModel")
    if not isinstance(provider, str) or not provider.strip():
        return False
    if model is not None and not isinstance(model, str):
        return False
    provider = provider.strip()
    model = model.strip() if isinstance(model, str) and model.strip() else None
    enabled = settings.get("enabledModels")
    if isinstance(enabled, list) and enabled and model:
        if f"{provider}/{model}" not in enabled and model not in enabled:
            return False
    if direct:
        if not model:
            return False
    else:
        t3 = _json_file(Path(os.environ.get("T3CODE_HOME", Path.home() / ".t3"))
                        / "userdata/settings.json")
        if not isinstance(t3, dict):
            return False
        instance = t3.get("providerInstances", {}).get("pi", {})
        if instance.get("driver") != "pi" or instance.get("enabled") is not True:
            return False
    cmd = ["pi", "auth", "check", "--provider", provider, "--no-refresh"]
    if model:
        cmd += ["--model", model]
    cmd.append("--json")
    result = _run(cmd, timeout=8)
    if result is None or result.returncode != 0:
        return False
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return False
    return isinstance(payload, dict) and payload.get("status") == "ready"


def _size(text):
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGTP]?)(?:i?B?)", text.strip())
    if not match:
        return None
    power = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}[match.group(2)]
    return int(float(match.group(1)) * (1024 ** power))


def _mac_active():
    result = _run(["ps", "-axo", "pid=,ppid=,command="], timeout=4)
    if result is None or result.returncode != 0:
        return None
    rows = {}
    for line in result.stdout.splitlines():
        fields = line.split(None, 2)
        if len(fields) != 3 or not fields[0].isdigit() or not fields[1].isdigit():
            continue
        parts = fields[2].split()
        hit = any(i + 1 < len(parts)
                  and os.path.basename(parts[i]) == "megai-task-resources"
                  and parts[i + 1] == "slot" for i in (0, 1))
        if hit:
            rows[int(fields[0])] = int(fields[1])
    return sum(1 for parent in rows.values() if parent not in rows)


def _mac_facts():
    try:
        load = float(os.getloadavg()[0])
    except (OSError, ValueError):
        return None
    cpus = os.cpu_count() or 0
    if cpus <= 0 or load < 0:
        return None
    result = _run([str(RESOURCE_BIN), "capacity"], timeout=5)
    if result is None or result.returncode != 0:
        return None
    capacity = result.stdout.strip()
    if not re.fullmatch(r"[0-6]", capacity):
        return None
    active = _mac_active()
    if active is None:
        return None
    return {"base": int(capacity), "cpus": cpus, "load": load, "active": active}


def _worker_facts():
    result = _run([str(WORKER_BIN), "status"], timeout=8)
    if result is None or result.returncode != 0:
        return None
    text = result.stdout
    if not re.search(r"(?m)^fleet:[ \t]*(?:mac\+worker|mac|auto)[ \t]*$", text):
        return None
    head = re.search(r"(?m)^host:\s*\S+\s+cpus:\s*([1-9][0-9]{0,3})\s+load:\s*"
                     r"([0-9]+(?:\.[0-9]+)?)\b", text)
    mem = re.search(r"(?m)^Mem:[ \t]+(\S+)[ \t]+(\S+)[ \t]+(\S+)[ \t]+(\S+)"
                    r"[ \t]+(\S+)[ \t]+(\S+)[ \t]*$", text)
    jobs = re.search(r"(?ms)^jobs:[ \t]*\n(.*?)^job dirs:[ \t]*[0-9]+[ \t]*$", text)
    if not (head and mem and jobs):
        return None
    rows = [line.strip() for line in jobs.group(1).splitlines() if line.strip()]
    if any(row.startswith("(") for row in rows):
        return None
    total, available = _size(mem.group(1)), _size(mem.group(6))
    if total is None or available is None or total <= 0 or not 0 <= available <= total:
        return None
    cpus, load = int(head.group(1)), float(head.group(2))
    if load < 0:
        return None
    return {"cpus": cpus, "load": load, "total": total,
            "available": available, "active": len(rows)}


def snapshot(host, *, direct=False):
    if host not in ("mac", "worker"):
        return _zero(host, "invalid-host")
    if _stopped():
        return _zero(host, "emergency-stop")
    try:
        # Worker Pi is probed on its own host in admission(), Mac Pi at review.
        ready = host == "worker" or _provider_ready(direct=direct)
    except Exception:
        ready = False
    if not ready:
        return _zero(host, "provider-unavailable")
    try:
        mode = _fleet_mode()
    except Exception:
        mode = None
    if mode not in ("mac", "mac+worker", "auto"):
        return _zero(host, "unknown-fleet-mode")
    try:
        if host == "worker":
            if os.environ.get("WORKER_HOST") not in (None, "", "bro@100.88.5.10"):
                return _zero(host, "worker-identity-mismatch")
            if mode == "mac":
                return _zero(host, "fleet-mac", fleet=mode)
            facts = _worker_facts()
        else:
            facts = _mac_facts()
    except Exception:
        facts = None
    if not isinstance(facts, dict):
        return _zero(host, f"{host}-unknown", fleet=mode)
    try:
        cpus, load, active = int(facts["cpus"]), float(facts["load"]), int(facts["active"])
    except (KeyError, TypeError, ValueError):
        return _zero(host, f"{host}-unknown", fleet=mode)
    if cpus <= 0 or load < 0 or active < 0:
        return _zero(host, f"{host}-unknown", fleet=mode)
    ratio = load / cpus
    if host == "worker":
        try:
            total, available = int(facts["total"]), int(facts["available"])
        except (KeyError, TypeError, ValueError):
            return _zero(host, "worker-unknown", fleet=mode)
        if total <= 0 or not 0 <= available <= total:
            return _zero(host, "worker-unknown", fleet=mode)
        if ratio >= 1.0:
            return _zero(host, "worker-high-cpu-load", fleet=mode, load_ratio=round(ratio, 3))
        slots = min(6, max(0, int((cpus - load) * 2)), available // (3 * GiB))
        if slots <= 0:
            return _zero(host, "worker-memory-budget-zero", fleet=mode, available=available)
        free = max(0, slots - active)
        return {"capacity": free, "host": host, "reason": "ok" if free else "worker-busy",
                "fleet": mode, "slots": slots, "active": active,
                "load_ratio": round(ratio, 3), "mem_available": available}
    try:
        base = int(facts["base"])
    except (KeyError, TypeError, ValueError):
        return _zero(host, "mac-unknown", fleet=mode)
    if not 0 <= base <= 6:
        return _zero(host, "mac-unknown", fleet=mode)
    if base == 0:
        return _zero(host, "mac-memory-budget-zero", fleet=mode)
    try:
        threshold = float(os.environ.get("FLEET_MAC_UP_TO", "1.0"))
        if not 0 < threshold <= 4:
            threshold = 1.0
    except ValueError:
        threshold = 1.0
    if ratio >= threshold:
        return _zero(host, "mac-high-cpu-load", fleet=mode, load_ratio=round(ratio, 3))
    slots = min(base, max(0, int((cpus * threshold - load) * 2)))
    if slots <= 0:
        return _zero(host, "mac-cpu-budget-zero", fleet=mode, load_ratio=round(ratio, 3))
    free = max(0, slots - active)
    return {"capacity": free, "host": host, "reason": "ok" if free else "mac-busy",
            "fleet": mode, "slots": slots, "active": active,
            "load_ratio": round(ratio, 3), "base_capacity": base}


def window(kind, size, history, elapsed=0, idle=0):
    lo, hi = _KINDS.get(str(kind).strip().lower(), _KINDS["default"])
    scale = 1 + min(_nonneg(size), 8000) / 8000
    lo = max(MIN_WINDOW, round(lo * scale))
    hi = max(lo, round(hi * scale))
    samples = sorted([s for s in (history if isinstance(history, list) else [])
                      if isinstance(s, int) and not isinstance(s, bool)
                      and 0 < s <= MAX_WINDOW][-10:])
    if samples:
        lo = max(lo, min(round(samples[len(samples) // 2] / 2), hi))
        hi = max(hi, min(MAX_WINDOW, round(samples[-1] * 1.25)))
    elapsed = _nonneg(elapsed)
    idle = min(_nonneg(idle), elapsed)
    if elapsed:
        factor = 1.25 - idle / elapsed
        hi = round(hi * factor)
        if factor < 1:
            lo = round(lo * max(0.5, factor))
    hi = max(MIN_WINDOW, min(MAX_WINDOW, int(hi)))
    lo = max(MIN_WINDOW, min(hi, int(lo)))
    return {"min": lo, "max": hi}


def checkpoints(state):
    for path in sorted(state.glob("*.json"), key=lambda f: f.stat().st_mtime):
        data = _json_file(path)
        if not isinstance(data, dict):
            raise RuntimeError("unreadable checkpoint")
        yield data


def estimate(state, item, elapsed=0, idle=0, review=False):
    text = item["title"] + " " + item["description"] + " " + item["task"]["check"]
    kind = "review" if review else ("docs" if "docs" in text.lower() else
                                    "test" if "test" in item["title"].lower() else "code")
    history = [int(s["duration"]) for s in checkpoints(state)
               if "duration" in s and s["job"]["window"]["kind"] == kind]
    return dict(window(kind, len(text), history, elapsed, idle), kind=kind)


# Only return the checked project and, for Direct, the default model identifiers.
_WORKER_CHECK = """
import json, os, subprocess, sys
from pathlib import Path

home = Path.home()
project = home / "PROJECTS/MEGAI"
if sys.argv[1:] != ["", "direct"]:
    if not project.is_dir() or project.resolve() != project:
        print("worker-checkout-missing")
        sys.exit(1)
    def git(*args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.run(["git", "--no-lazy-fetch", *args], env=env, cwd=project,
                              capture_output=True, text=True)
    def lookup():
        return git("rev-parse", "--show-toplevel", sys.argv[1] + "^{commit}")
    base = lookup()
    if base.returncode and sys.argv[2:] == ["direct"]:
        origin = git("remote", "get-url", "origin").stdout.strip().lower().removesuffix(".git")
        if origin in ("https://github.com/excusemebro/megai", "git@github.com:excusemebro/megai"):
            # Update only the worker's remote-tracking ref. Never switch or change its working tree.
            git("fetch", "--no-tags", "--no-recurse-submodules", "origin", "refs/heads/dev:refs/remotes/origin/dev")
            base = lookup()
    refs = git("for-each-ref", "--count=1", "--format=%(refname)", "refs/replace/")
    if (base.returncode or base.stdout.splitlines() != [str(project), sys.argv[1]]
            or refs.returncode or refs.stdout):
        print("worker-base-unavailable")
        sys.exit(1)
agent = Path(os.environ.get("PI_CODING_AGENT_DIR", home / ".pi/agent"))
t3 = Path(os.environ.get("T3CODE_HOME", home / ".t3"))
direct = sys.argv[2:] == ["direct"]
instance = None if direct else json.loads((t3 / "userdata/settings.json").read_text())["providerInstances"]["pi"]
settings = json.loads((agent / "settings.json").read_text())
provider, model = settings["defaultProvider"], settings.get("defaultModel")
if not direct and (instance.get("driver") != "pi" or instance.get("enabled") is not True):
    sys.exit(1)
if not all(isinstance(v, str) and v.strip() for v in (provider, model)):
    sys.exit(1)
provider, model = provider.strip(), model.strip()
enabled = settings.get("enabledModels")
if enabled and (not isinstance(enabled, list) or
                (model not in enabled and f"{provider}/{model}" not in enabled)):
    sys.exit(1)
cmd = ["pi", "auth", "check", "--no-refresh", "--json", "--provider", provider, "--model", model]
result = subprocess.run(cmd, timeout=8, capture_output=True, text=True)
if result.returncode or json.loads(result.stdout).get("status") != "ready":
    sys.exit(1)
print(json.dumps([str(project), provider, model]) if direct else project)
"""


def _worker_project(base, *, direct=False):
    # Admission needs a pre-provisioned checkout; it never uploads source or credentials.
    if not (direct and base == "") and not re.fullmatch("[0-9a-f]{40}", base):
        return None
    if not direct:
        links = _run(["t3", "environment", "list", "--json"])
        if not links or links.returncode:
            return None
        matches = [e for e in json.loads(links.stdout) if e["label"] == "bro" and e["status"] == "reachable"
                   and e["environmentId"] == "496fd30b-3cd1-4dfc-901a-b29965174bad"]
        if len(matches) != 1:
            return None
    args = [str(WORKER_BIN), "exec", "--", "python3", "-I", "-c", _WORKER_CHECK, base]
    if direct:
        args.append("direct")
    result = _run(args, timeout=15)
    if not result:
        return None
    if result.stdout.strip() in ("worker-checkout-missing", "worker-base-unavailable"):
        return _zero("worker", result.stdout.strip())
    if direct:
        if result.returncode:
            return None
        project, provider, model = json.loads(result.stdout)
        if project == "/home/bro/PROJECTS/MEGAI" and all(
                isinstance(v, str) and v.strip() for v in (provider, model)):
            return dict(project=project, remotePi=[provider, model])
        return None
    if result.returncode or result.stdout.strip() != "/home/bro/PROJECTS/MEGAI":
        return None
    return dict(environment=matches[0]["environmentId"], project=result.stdout.strip())


def admission(state, host, base, attempt, *, direct=False):
    info = snapshot(host, direct=direct)
    if (state / "STOP").exists():
        info = _zero(host, "emergency-stop")
    if info["capacity"]:
        used = sum(1 for s in checkpoints(state) if s["phase"] in ("writer", "review", "planning")
                   and s["lease"]["expires"] > time.time()
                   and (s["job"]["host"] if s["phase"] == "writer" else s.get("host", "mac")) == host)
        info["capacity"] = max(0, info["capacity"] - used)
        info["reserved"] = used
        if not info["capacity"]:
            info["reason"] = "captain-busy"
        elif host == "worker":
            try:
                project = _worker_project(base, direct=direct)
            except (KeyError, TypeError, ValueError):
                project = None
            if not project:
                info = _zero(host, "worker-project-or-pi-unavailable")
            else:
                info.update(project)
        else:
            info.update(project=str(Path.home() / "PROJECTS/MEGAI"))
    if not info["capacity"] and info["reason"] != "emergency-stop":
        info["delay"] = backoff(attempt)
    return info


def backoff(attempt):
    attempt = max(1, min(10, _nonneg(attempt)))
    return min(300, 10 * 2 ** (attempt - 1))
