#!/usr/bin/env python3
"""Local resource inspection, heavy-job slots and verified task cleanup."""
import argparse
import datetime
import errno
import fcntl
import hashlib
import json
import math
import os
import re
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path

PREFIX = "io.megai."
KINDS = ("container", "network", "volume", "image")
TASK = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
IDENTITY = re.compile(r"[0-9a-f]{64}")
ANONYMOUS_VOLUME = re.compile(r"[0-9a-f]{64}")
GRADLE_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)*")
GRADLE_DISTRIBUTION = re.compile(r"gradle-(\d+\.\d+(?:\.\d+)*)-(?:bin|all)\.zip")
GRADLE_DIST_DIR = re.compile(r"gradle-(\d+\.\d+(?:\.\d+)*)-(?:bin|all)")
STATE = Path.home() / ".local/state/megai-task-resources/registry.json"
MEMINFO = Path("/proc/meminfo")
SYS_BLOCK = Path("/sys/block")


class Refused(RuntimeError):
    pass


def run(argv, env=None, *, timeout=90):
    result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout, env=env,
                            check=False)
    if result.returncode:
        # Avoid echoing subprocess output (container metadata may contain secrets).
        raise Refused(f"Command failed ({result.returncode}): {' '.join(argv[:2])}")
    return result.stdout.strip()


def git(repo, *args):
    return run(["git", "-C", str(repo), *args])


def repo_common(repo):
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).resolve()


def repo_identity(repo):
    return hashlib.sha256(str(repo_common(repo)).encode()).hexdigest()


def labels(repo, task):
    if not TASK.fullmatch(task):
        raise Refused("Task must be a unique lowercase slug (1-80 characters)")
    return {PREFIX + "repo": repo_identity(repo), PREFIX + "task": task,
            PREFIX + "disposable": "true"}


def owned(metadata, expected):
    return isinstance(metadata, dict) and all(metadata.get(k) == v for k, v in expected.items())


def verify_delivery(repo, commit, remote):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise Refused("Use the full delivered commit SHA")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", remote):
        raise Refused("Invalid remote name")
    if not git(repo, "symbolic-ref", "--short", "HEAD").startswith("task/"):
        raise Refused("Run before removing the task worktree, on its task/ branch")
    if git(repo, "status", "--porcelain", "--untracked-files=normal"):
        raise Refused("Task worktree has uncommitted changes")
    if git(repo, "rev-parse", "HEAD") != commit:
        raise Refused("Commit must equal the task worktree HEAD")
    # Explicit refspec prevents trusting a stale remote-tracking ref or custom fetch config.
    git(repo, "fetch", "--no-tags", remote, f"refs/heads/dev:refs/remotes/{remote}/dev")
    git(repo, "merge-base", "--is-ancestor", commit, f"refs/remotes/{remote}/dev")


class Docker:
    def __init__(self, context):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", context):
            raise Refused("Invalid Docker context")
        self.context = context
        self.env = {k: v for k, v in os.environ.items()
                    if k not in {"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}}
        contexts = json.loads(run(["docker", "context", "inspect", context], self.env))
        endpoint = contexts[0]["Endpoints"]["docker"]["Host"]
        if not endpoint.startswith("unix:///"):
            raise Refused("Cleanup supports explicit local Unix-socket contexts only")
        # Pin the endpoint, not the mutable context name, for this invocation.
        self.base = ["docker", "--host", endpoint]
        self.kiri_store = (Path.home() / "Library/Application Support/kiri"
                           if endpoint == "unix://" + str(Path.home() / ".kiri/run/docker.sock") else None)
        self.call("version", "--format", "{{.Server.Version}}")

    def call(self, *args):
        return run([*self.base, *args], self.env)

    def inspect(self, kind, identity):
        data = json.loads(self.call(kind, "inspect", identity))
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise Refused("Unexpected inspect response")
        item = data[0]
        if item.get("Config") is not None and not isinstance(item["Config"], dict):
            raise Refused("Unexpected resource config")
        if kind == "image" and self.kiri_store and "Labels" not in (item.get("Config") or {}):
            # Kiri omits image labels from both Docker list and inspect responses.
            # Read only the content-addressed config, verify its digest, never
            # infer ownership from a tag and never modify Kiri's internal store.
            item.setdefault("Config", {})["Labels"] = kiri_image_labels(self.kiri_store, canonical(kind, item))
        return item

    def candidates(self, kind, expected):
        args = [kind, "ls", "--quiet"]
        if kind in ("container", "image"):
            args += ["--all", "--no-trunc"]
        if kind != "image" or not self.kiri_store:
            for key, value in expected.items():
                args += ["--filter", f"label={key}={value}"]
        return sorted(set(self.call(*args).split()))

    def everything(self, kind):
        """All identities of a kind; label checks stay client-side."""
        args = [kind, "ls", "--quiet"]
        if kind in ("container", "image"):
            args += ["--all", "--no-trunc"]
        return sorted(set(self.call(*args).split()))


def kiri_image_labels(store, identity):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
        raise Refused("Invalid Kiri config digest")
    path = store / "blobs/sha256" / identity[7:]
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise Refused("Kiri image config is not a regular file")
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != identity[7:]:
        raise Refused("Kiri config size/digest validation failed")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("config"), dict):
        raise Refused("Invalid Kiri image config")
    return data["config"].get("Labels")


def metadata(kind, item):
    if kind in ("container", "image"):
        return (item.get("Config") or {}).get("Labels")
    return item.get("Labels")


def canonical(kind, item):
    key = "Name" if kind == "volume" else "Id"
    value = item.get(key)
    pattern = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}" if kind == "volume" else r"(?:sha256:)?[0-9a-f]{64}"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise Refused("Invalid resource identity")
    return value


UTC = datetime.timezone.utc  # noqa: UP017 - the installed helper runs on system python3 3.9
FRACTION = re.compile(r"^(.*\.\d{6})\d*(.*)$")


def timestamp(value):
    """Parse Docker's RFC3339 stamp under Python 3.9+ (no `Z`, nanosecond support)."""
    text = str(value).strip()
    if text[-1:] in {"Z", "z"}:
        text = text[:-1] + "+00:00"
    trimmed = FRACTION.match(text)
    if trimmed:
        text = trimmed.group(1) + trimmed.group(2)
    stamp = datetime.datetime.fromisoformat(text)
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def age_hours(value):
    """Docker's RFC3339 creation stamp as an age; unknown or future means too recent."""
    try:
        stamp = timestamp(value)
    except (TypeError, ValueError):
        return 0.0

    age = (datetime.datetime.now(UTC) - stamp).total_seconds() / 3600
    return age if age > 0 else 0.0


def elapsed_hours(text):
    days = 0
    if "-" in text:
        head, text = text.split("-", 1)
        days = int(head)
    parts = [int(p) for p in text.split(":")]
    if len(parts) == 2:
        parts = [0, *parts]
    hours, minutes, seconds = parts
    return days * 24 + hours + minutes / 60 + seconds / 3600


def drop(docker, kind, identity, eligible, apply, emit=print):
    """Remove one resource, re-verifying eligibility and never forcing."""
    if not apply:
        emit(json.dumps({"action": "preview", "kind": kind, "id": identity}))
        return False
    item = docker.inspect(kind, identity)
    if canonical(kind, item) != identity or not eligible(item):
        raise Refused("Resource eligibility changed; refusing removal")
    if kind == "container":
        if (item.get("State") or {}).get("Running"):
            docker.call("container", "stop", "--time", "10", identity)
        # No force, no -v: anonymous volumes are not implicitly disposable.
        docker.call("container", "rm", identity)
    elif kind == "network":
        if item.get("Containers"):
            raise Refused("Network still has attached containers; refusing removal")
        docker.call("network", "rm", identity)
    else:
        # Engine rejects in-use volumes/images; never force deletion or prune.
        docker.call(kind, "rm", identity)
    emit(json.dumps({"action": "remove", "kind": kind, "id": identity}))
    return True


def cleanup(docker, expected, apply=False, emit=print):
    plan = []
    # Inspect ALL candidates before any mutation. Filters alone are not trusted.
    for kind in KINDS:
        for candidate in docker.candidates(kind, expected):
            item = docker.inspect(kind, candidate)
            if owned(metadata(kind, item), expected):
                plan.append((kind, canonical(kind, item)))
    for kind, identity in plan:
        drop(docker, kind, identity,
             lambda item, kind=kind: owned(metadata(kind, item), expected), apply, emit)
    return plan


# --- repository/state registry -------------------------------------------------

def load_registry(path=STATE):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    repos = data.get("repos") if isinstance(data, dict) else None
    if not isinstance(repos, dict):
        return {}
    return {k: v for k, v in repos.items()
            if isinstance(k, str) and IDENTITY.fullmatch(k) and isinstance(v, str) and v.startswith("/")}


def remember(repo, task, path=STATE):
    """Map a repo identity hash back to its common dir so later sweeps can verify it."""
    identity = repo_identity(repo)
    repos = load_registry(path)
    repos[identity] = str(repo_common(repo))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"version": 1, "repos": repos}, sort_keys=True))
    temp.chmod(0o600)
    os.replace(temp, path)
    return identity


def resolve_repo(identity, hints=(), path=STATE):
    """Only return a path that still hashes to this identity."""
    candidates = [Path(p) for p in hints]
    known = load_registry(path).get(identity)
    if known:
        candidates.append(Path(known))
    for candidate in candidates:
        try:
            if repo_identity(candidate) == identity:
                return candidate
        except (Refused, OSError, subprocess.TimeoutExpired):
            continue
    return None


def task_inactive(repo, task):
    """True only when no task branch and no worktree for it remain."""
    branch = f"refs/heads/task/{task}"
    verify = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", branch],
                            text=True, capture_output=True, timeout=60, check=False)
    if verify.returncode == 0:
        return False
    if verify.returncode != 1:
        raise Refused("Cannot inspect task branch state")
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.strip() == f"branch {branch}":
            return False
    return True


# --- sweep: orphaned labelled resources, anonymous volumes, temp clusters ------

def volume_references(docker):
    names = set()
    for identity in docker.everything("container"):
        item = docker.inspect("container", identity)
        for mount in item.get("Mounts") or []:
            if isinstance(mount, dict) and mount.get("Type") == "volume" and isinstance(mount.get("Name"), str):
                names.add(mount["Name"])
    return names


def sweep(docker, hints=(), anonymous=False, apply=False, min_age_hours=24.0, emit=print):
    """Remove labelled groups whose repo is verifiable and whose task is finished."""
    groups = {}
    for kind in KINDS:
        for identity in docker.everything(kind):
            item = docker.inspect(kind, identity)
            meta = metadata(kind, item)
            if not isinstance(meta, dict) or meta.get(PREFIX + "disposable") != "true":
                continue
            repo_id, task = meta.get(PREFIX + "repo"), meta.get(PREFIX + "task")
            if not isinstance(repo_id, str) or not IDENTITY.fullmatch(repo_id) \
                    or not isinstance(task, str) or not TASK.fullmatch(task):
                emit(json.dumps({"action": "skip", "kind": kind, "id": canonical(kind, item),
                                 "reason": "invalid-labels"}))
                continue
            when = item.get("Created", item.get("CreatedAt"))
            groups.setdefault((repo_id, task), []).append((kind, canonical(kind, item), when))

    for (repo_id, task) in sorted(groups):
        entries = groups[(repo_id, task)]
        order = {kind: index for index, kind in enumerate(KINDS)}
        entries.sort(key=lambda entry: (order[entry[0]], entry[1]))
        reject = None
        repo = resolve_repo(repo_id, hints)
        if repo is None:
            reject = "repo-unresolved"
        else:
            try:
                if labels(repo, task)[PREFIX + "repo"] != repo_id:
                    reject = "repo-mismatch"
                elif not task_inactive(repo, task):
                    reject = "task-branch-active"
                elif min(age_hours(when) for _, _, when in entries) < min_age_hours:
                    reject = "too-recent"
            except (Refused, OSError, subprocess.TimeoutExpired) as exc:
                reject = f"unverifiable: {exc}"
        if reject:
            for kind, identity, _ in entries:
                emit(json.dumps({"action": "skip", "kind": kind, "id": identity, "task": task,
                                 "repo": repo_id, "reason": reject}))
            continue
        for kind, identity, _ in entries:
            drop(docker, kind, identity,
                 lambda item, kind=kind, repo_id=repo_id, task=task: owned(
                     metadata(kind, item), {PREFIX + "repo": repo_id, PREFIX + "task": task,
                                            PREFIX + "disposable": "true"}),
                 apply, emit)

    if anonymous:
        referenced = volume_references(docker)
        for identity in docker.everything("volume"):
            item = docker.inspect("volume", identity)
            name = canonical("volume", item)
            if not ANONYMOUS_VOLUME.fullmatch(name) or name in referenced:
                continue
            if any(str(key).startswith(PREFIX) for key in (item.get("Labels") or {})):
                continue
            if age_hours(item.get("CreatedAt")) < min_age_hours:
                continue
            drop(docker, "volume", name,
                 lambda item, name=name: (
                     canonical("volume", item) == name
                     and not any(str(k).startswith(PREFIX) for k in (item.get("Labels") or {}))
                     and name not in volume_references(docker)),
                 apply, emit)


def temp_roots():
    roots = {Path("/tmp").resolve()}
    if Path("/private/tmp").exists():
        roots.add(Path("/private/tmp").resolve())
    temp = os.environ.get("TMPDIR")
    if temp:
        try:
            roots.add(Path(temp).resolve())
        except OSError:
            pass
    return {root for root in roots if root.is_dir()}


def temp_clusters(roots, min_age_hours=24.0):
    """Orphaned (parent gone) PostgreSQL servers whose data dir sits in temp."""
    found = []
    for line in run(["ps", "-axo", "pid=,ppid=,etime=,command="]).splitlines():
        fields = line.split(None, 3)
        if len(fields) != 4:
            continue
        pid, ppid, elapsed, command = fields
        if not re.search(r"(?:^|/)postgres ", command) or " -D " not in command:
            continue
        match = re.search(r" -D (\S+)", command)
        if not match:
            continue
        try:
            data = Path(match.group(1)).resolve(strict=True)
        except OSError:
            continue
        if data.name in ("", ".", "..") or not any(
                data != root and data.is_relative_to(root) for root in roots):
            continue
        if ppid != "1":
            continue
        try:
            hours = elapsed_hours(elapsed)
        except (TypeError, ValueError):
            continue
        if hours < min_age_hours:
            continue
        found.append({"pid": int(pid), "data": str(data), "hours": round(hours, 2)})
    return found


def sweep_temp(roots, min_age_hours=24.0, apply=False, emit=print):
    clusters = temp_clusters(roots, min_age_hours)
    for cluster in clusters:
        if not apply:
            emit(json.dumps({"action": "preview", "kind": "temp-cluster", "pid": cluster["pid"],
                             "data": cluster["data"], "hours": cluster["hours"]}))
            continue
        current = [c for c in temp_clusters(roots, min_age_hours) if c["pid"] == cluster["pid"]]
        if not current:
            emit(json.dumps({"action": "skip", "kind": "temp-cluster", "pid": cluster["pid"],
                             "reason": "changed"}))
            continue
        os.kill(cluster["pid"], signal.SIGTERM)
        for _ in range(20):
            time.sleep(0.5)
            if subprocess.run(["ps", "-p", str(cluster["pid"])], capture_output=True,
                              check=False).returncode != 0:
                break
        else:
            emit(json.dumps({"action": "skip", "kind": "temp-cluster", "pid": cluster["pid"],
                             "reason": "still-running"}))
            continue
        data = Path(cluster["data"])
        if (not data.is_symlink() and data.exists()
                and any(data != root and data.is_relative_to(root) for root in roots)):
            shutil.rmtree(data)
        emit(json.dumps({"action": "remove", "kind": "temp-cluster", "pid": cluster["pid"],
                         "data": cluster["data"]}))
    return clusters


# --- memory pressure and idle dev servers -------------------------------------

DEV_SERVER = re.compile(
    r"craco/scripts/start\.js|/craco start\b|react-scripts/scripts/start\.js"
    r"|/next/dist/bin/next dev\b|node_modules/\.bin/(?:next|vite|webpack|serve)\b"
    r"|\bwebpack serve\b|\bvite (?:--|dev|serve)\b"
)
EMULATOR = re.compile(r"(?:^|/)emulator .*-avd |qemu-system-\w+ ")
HEAP = re.compile(r"-Xmx(\d+)([kKmMgG])\b")
MEMORY_UNIT = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}
MEMORY_SIZE = re.compile(r"([\d.]+)([KMG])")


def processes():
    """pid/ppid/elapsed/ RSS table for process-level checks."""
    rows = []
    for line in run(["ps", "-axo", "pid=,ppid=,etime=,rss=,command="]).splitlines():
        fields = line.split(None, 4)
        if len(fields) != 5:
            continue
        pid, ppid, elapsed, rss, command = fields
        try:
            rows.append({"pid": int(pid), "ppid": int(ppid), "etime": elapsed,
                         "rss": int(rss) * 1024, "command": command})
        except ValueError:
            continue
    return rows


def system_value(name):
    try:
        return run(["sysctl", "-n", name]).strip()
    except Refused:
        return ""


def parse_size(text):
    match = MEMORY_SIZE.search(str(text))
    if not match:
        return 0
    return int(float(match.group(1)) * MEMORY_UNIT[match.group(2)])


def swap_usage():
    return {**dict.fromkeys(("total_bytes", "used_bytes", "free_bytes"), 0),
            **parse_swap_usage(system_value("vm.swapusage"))}


def parse_swap_usage(text):
    values = {}
    for key, size in re.findall(r"(\w+)\s*=\s*([\d.]+[KMG])", text):
        if key.lower() in {"total", "used", "free"}:
            values[key.lower() + "_bytes"] = parse_size(size)
    return values


# What Activity Monitor calls used memory. File cache is left out: macOS drops it on demand.
USED_PAGES = ("Anonymous pages", "Pages wired down", "Pages occupied by compressor")


def parse_vm_stat(text, *, default_page=4096):
    values, page = {}, default_page
    lines = text.splitlines()
    if default_page is None:
        page = os.sysconf("SC_PAGE_SIZE")
        if not lines or lines.pop(0).strip() != f"Mach Virtual Memory Statistics: (page size of {page} bytes)":
            return {}
    for line in lines:
        if "page size of" in line:
            if default_page is None:
                return {}
            match = re.search(r"page size of (\d+)", line)
            if match:
                page = int(match.group(1))
            continue
        key, _, rest = line.partition(":")
        number = re.fullmatch(r"\s*(\d+)\.?\s*", rest)
        if default_page is None and key.strip() in USED_PAGES:
            if not number or key.strip() in values:
                return {}
        if key.strip() and number and page:
            values[key.strip()] = int(number[1]) * page
    return values


def memory_platform():
    return "linux" if sys.platform.startswith("linux") else "darwin"


def meminfo():
    """/proc/meminfo in bytes; values are reported in kB."""
    values = {}
    for line in MEMINFO.read_text().splitlines():
        key, _, rest = line.partition(":")
        digits = re.findall(r"\d+", rest)
        if key.strip() and digits:
            values[key.strip()] = int(digits[0]) * (1024 if "kB" in rest else 1)
    return values


def zram_usage(*, require_data=False):
    """Linux analogue of the macOS compressor: data held in zram devices."""
    stored = occupied = 0
    devices = (p for p in SYS_BLOCK.iterdir() if p.name.startswith("zram")) if require_data else SYS_BLOCK.glob("zram*")
    for device in sorted(devices):
        stat_file = device / "mm_stat"
        if not require_data and not stat_file.is_file():
            continue
        fields = stat_file.read_text().split()
        if len(fields) >= 3 and all(field.isdigit() for field in fields[:3]):
            stored += int(fields[0])
            occupied += int(fields[2])
        elif require_data:
            raise Refused(f"Incomplete Linux zram data: {stat_file}")
    return stored, occupied


def linux_memory(*, require_data=False):
    info = meminfo()
    if require_data and not {"MemTotal", "SwapTotal", "SwapFree"} <= info.keys():
        raise Refused("Incomplete Linux memory data")
    stored, occupied = zram_usage(require_data=require_data)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    return {
        "total_bytes": info.get("MemTotal", 0),
        "available_bytes": info.get("MemAvailable", 0),
        "swap": {"total_bytes": swap_total, "used_bytes": max(swap_total - swap_free, 0),
                 "free_bytes": swap_free},
        "compressor_bytes": stored + info.get("Zswapped", 0),
        "compressor_occupied_bytes": occupied + info.get("Zswap", 0),
        "wired_bytes": info.get("Unevictable", 0),
    }


def mac_budget(total, stats, level):
    # Counting file cache as used (total - free) refused every job on a Mac with 77% of its
    # memory available. The kernel's pressure level still guards the real shortage.
    gib = MEMORY_UNIT["G"]
    limit = min(60 * gib, total * 15 // 16)
    parts = [stats.get(name, -1) for name in USED_PAGES]
    if total <= 0 or min(parts) < 0 or sum(parts) > total:
        return {"capacity": 0, "reason": "incomplete-memory-data"}
    used = sum(parts)
    room = limit - used
    capacity = 0
    if room > 0 and level in (1, 2):
        # Allow one near the limit, then budget 3 GiB per concurrent job.
        capacity = 1 if level == 2 else min(heavy_slot_count(), max(1, room // (3 * gib)))
    return {"capacity": capacity, "used_bytes": used, "limit_bytes": limit,
            "headroom_bytes": max(0, room), "pressure_level": level}


def mac_capacity(deadline):
    def probe(*args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Refused("Memory preflight timed out")
        return run(list(args), timeout=remaining)

    try:
        total, level = probe("/usr/sbin/sysctl", "-n", "hw.memsize",
                             "kern.memorystatus_vm_pressure_level").split()
        stats = parse_vm_stat(probe("/usr/bin/vm_stat"), default_page=None)
        return mac_budget(int(total), stats, int(level))["capacity"]
    except (Refused, OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def darwin_memory():
    stats = parse_vm_stat(run(["/usr/bin/vm_stat"]), default_page=None)
    total = int(system_value("hw.memsize") or 0)
    level = int(system_value("kern.memorystatus_vm_pressure_level") or 0)
    return {
        "admission": mac_budget(total, stats, level),
        "total_bytes": total,
        "swap": swap_usage(),
        "compressor_bytes": stats.get("Pages stored in compressor", 0),
        "compressor_occupied_bytes": stats.get("Pages occupied by compressor", 0),
        "wired_bytes": stats.get("Pages wired down", 0),
    }


def heavy_processes(rows):
    """Processes whose footprint is worth reporting before heavy work."""
    heavy = []
    for row in rows:
        if EMULATOR.search(row["command"]):
            kind = "emulator"
        elif DEV_SERVER.search(row["command"]):
            kind = "dev-server"
        elif HEAP.search(row["command"]):
            kind = "jvm"
        elif "Virtualization.VirtualMachine" in row["command"]:
            kind = "docker-vm"
        else:
            continue
        heavy.append({"pid": row["pid"], "kind": kind, "rss": row["rss"],
                      "command": row["command"][:200]})
    return sorted(heavy, key=lambda item: -item["rss"])


def heap_bytes(command):
    match = HEAP.search(command)
    return int(int(match.group(1)) * MEMORY_UNIT[match.group(2).upper()]) if match else 0


def footprint_table(limit=32):
    """Best-effort per-process footprint: RSS alone hides compressed pages."""
    if memory_platform() != "darwin":
        return {}
    try:
        text = run(["top", "-l", "2", "-stats", "pid,mem,cmprs,command", "-o", "mem",
                    "-n", str(limit)])
    except (Refused, subprocess.TimeoutExpired):
        return {}
    found = {}
    for line in text.splitlines():
        fields = line.split(None, 3)
        if len(fields) != 4 or not fields[0].isdigit():
            continue
        found[int(fields[0])] = parse_size(fields[1])
    return found


def memory_report(top=10):
    """Read-only memory breakdown; no process is signalled."""
    rows = processes()
    system = linux_memory() if memory_platform() == "linux" else darwin_memory()
    footprint = footprint_table(max(top, 24))

    def describe(row):
        return {"pid": row["pid"], "ppid": row["ppid"],
                "hours": round(_hours(row["etime"]), 2), "rss": row["rss"],
                "footprint": footprint.get(row["pid"]),
                "command": row["command"][:200]}

    report = {
        "action": "inspect",
        "kind": "memory",
        "platform": memory_platform(),
        **system,
        "process_count": len(rows),
        "process_rss_bytes": sum(row["rss"] for row in rows),
        "footprint_available": bool(footprint),
        "top": [describe(row) for row in sorted(rows, key=lambda item: -item["rss"])[:top]],
        "heavy": [{**item, "footprint": footprint.get(item["pid"])}
                  for item in heavy_processes(rows)],
        "idle_servers": stale_servers(0.0, rows),
        "warnings": [],
    }
    for item in report["heavy"]:
        if item["kind"] == "emulator" and (item["footprint"] or 0) >= 4 * MEMORY_UNIT["G"]:
            report["warnings"].append({"reason": "heavy-emulator", "pid": item["pid"],
                                       "footprint_bytes": item["footprint"]})
    if report["swap"]["used_bytes"] and report["swap"]["used_bytes"] * 2 >= report["swap"]["total_bytes"]:
        report["warnings"].append({"reason": "swap-pressure", "used_bytes": report["swap"]["used_bytes"],
                                   "total_bytes": report["swap"]["total_bytes"]})
    if "admission" in report:
        if not report["admission"]["capacity"]:
            report["warnings"].append({"reason": "mac-admission-paused"})
    elif report["total_bytes"] and report["compressor_bytes"] * 5 >= report["total_bytes"]:
        report["warnings"].append({"reason": "compressor-pressure", "bytes": report["compressor_bytes"]})
    for row in rows:
        if heap_bytes(row["command"]) >= 6 * MEMORY_UNIT["G"]:
            report["warnings"].append({"reason": "oversized-jvm-heap", "pid": row["pid"],
                                       "heap_bytes": heap_bytes(row["command"])})
    return report


def _hours(etime):
    try:
        return elapsed_hours(etime)
    except (TypeError, ValueError):
        return 0.0


def server_clients(pid):
    try:
        rows = run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:ESTABLISHED"])
    except Refused:
        return 0
    return len([line for line in rows.splitlines()[1:] if line.strip()])


def stale_servers(min_age_hours=8.0, rows=None):
    """Dev servers older than the gate with no established client."""
    found = []
    for row in processes() if rows is None else rows:
        if not DEV_SERVER.search(row["command"]):
            continue
        hours = _hours(row["etime"])
        if hours < min_age_hours or server_clients(row["pid"]):
            continue
        found.append({"pid": row["pid"], "ppid": row["ppid"], "hours": round(hours, 2),
                      "rss": row["rss"], "command": row["command"][:200]})
    return found


def descendants(rows, pid):
    children = {}
    for row in rows:
        children.setdefault(row["ppid"], []).append(row["pid"])
    found, stack = [], [pid]
    while stack:
        for child in children.get(stack.pop(), []):
            found.append(child)
            stack.append(child)
    return found


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_servers(min_age_hours=8.0, apply=False, emit=print):
    """Stop only long-idle dev servers (never emulators, never JVMs)."""
    servers = stale_servers(min_age_hours)
    stopped = set()
    for server in servers:
        if server["pid"] in stopped:
            continue
        if not apply:
            emit(json.dumps({"action": "preview", "kind": "dev-server", "pid": server["pid"],
                             "hours": server["hours"], "rss": server["rss"],
                             "command": server["command"]}))
            continue
        rows = processes()
        current = [s for s in stale_servers(min_age_hours, rows) if s["pid"] == server["pid"]]
        if not current:
            emit(json.dumps({"action": "skip", "kind": "dev-server", "pid": server["pid"],
                             "reason": "changed"}))
            continue
        targets = [server["pid"], *descendants(rows, server["pid"])]
        stopped.update(targets)
        for pid in targets:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for _ in range(20):
            if not any(alive(pid) for pid in targets):
                break
            time.sleep(0.5)
        else:
            emit(json.dumps({"action": "skip", "kind": "dev-server", "pid": server["pid"],
                             "reason": "still-running"}))
            continue
        emit(json.dumps({"action": "remove", "kind": "dev-server", "pid": server["pid"],
                         "stopped": targets}))
    return servers


# --- caches: unused Gradle version caches -------------------------------------

SKIP_DIRS = {".git", "node_modules", "vendor", "Library", ".gradle", "DerivedData", ".next", "build"}


def used_gradle_versions(root, depth=6):
    versions = set()
    base = Path(root)
    for current, dirs, files in os.walk(base):
        here = Path(current)
        if len(here.relative_to(base).parts) >= depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        if "gradle-wrapper.properties" in files:
            try:
                text = (here / "gradle-wrapper.properties").read_text(errors="replace")
            except OSError:
                continue
            for match in GRADLE_DISTRIBUTION.finditer(text):
                versions.add(match.group(1))
    return versions


def gradle_cache_plan(cache_root, projects_root):
    cache_root = Path(cache_root)
    versions = {p.name: p for p in cache_root.iterdir()
                if p.is_dir() and GRADLE_VERSION.fullmatch(p.name)} if cache_root.is_dir() else {}
    used = used_gradle_versions(projects_root)
    stale = {name: path for name, path in versions.items() if name not in used}
    return used, sorted(stale.items())


def wrapper_dists(wrapper_root, used):
    """Downloaded distributions no scanned wrapper asks for."""
    root = Path(wrapper_root)
    if not root.is_dir():
        return []
    stale = []
    for entry in root.iterdir():
        match = GRADLE_DIST_DIR.fullmatch(entry.name)
        if entry.is_dir() and match and match.group(1) not in used:
            stale.append((entry.name, entry))
    return sorted(stale)


def directory_size(path):
    result = subprocess.run(["du", "-sk", str(path)], text=True, capture_output=True,
                            timeout=900, check=False)
    try:
        return int(result.stdout.split()[0]) * 1024
    except (IndexError, ValueError):
        return 0


def sweep_caches(cache_root, projects_root, apply=False, emit=print):
    used, stale = gradle_cache_plan(cache_root, projects_root)
    dist_root = Path(cache_root).parent / "wrapper/dists"
    emit(json.dumps({"action": "inspect", "kind": "gradle", "used": sorted(used),
                     "retained": ["modules-2", "jars-9", "journal-1"]}))
    total = 0
    for name, path in stale:
        size = directory_size(path)
        if not apply:
            emit(json.dumps({"action": "preview", "kind": "gradle-cache", "version": name,
                             "bytes": size}))
            continue
        if Path(path) != Path(cache_root) / name or not GRADLE_VERSION.fullmatch(name):
            raise Refused("Gradle cache path changed; refusing removal")
        if name in used_gradle_versions(projects_root):
            emit(json.dumps({"action": "skip", "kind": "gradle-cache", "version": name,
                             "reason": "now-used"}))
            continue
        shutil.rmtree(path)
        total += size
        emit(json.dumps({"action": "remove", "kind": "gradle-cache", "version": name,
                         "bytes": size}))
    for name, path in wrapper_dists(dist_root, used):
        size = directory_size(path)
        if not apply:
            emit(json.dumps({"action": "preview", "kind": "gradle-dist", "dist": name,
                             "bytes": size}))
            continue
        if Path(path).parent != dist_root or not GRADLE_DIST_DIR.fullmatch(name):
            raise Refused("Gradle distribution path changed; refusing removal")
        if name.split("-")[1] in used_gradle_versions(projects_root):
            emit(json.dumps({"action": "skip", "kind": "gradle-dist", "dist": name,
                             "reason": "now-used"}))
            continue
        shutil.rmtree(path)
        total += size
        emit(json.dumps({"action": "remove", "kind": "gradle-dist", "dist": name,
                         "bytes": size}))
    return stale, total



def u16(buf, offset):
    return int.from_bytes(buf[offset:offset + 2], "little")


def u32(buf, offset):
    return int.from_bytes(buf[offset:offset + 4], "little")


EXT4_MAGIC = 0xEF53
EXT4_VALID_FS = 0x0001
EXT4_BLOCK_UNINIT = 0x0002
EXT4_64BIT = 0x80
EXT4_RECOVER = 0x4
PUNCHHOLE = 99  # F_PUNCHHOLE fcntl command; argument is struct fpunchhole


def _has_super(group):
    """Groups that carry a superblock backup and the GDT copies beside it."""
    if group <= 1:
        return True
    for base in (3, 5, 7):
        power = base
        while power < group:
            power *= base
        if power == group:
            return True
    return False


def _group_spans(group, start, desc, gdt_blocks, itable_blocks):
    """Blocks an uninitialised group still owns: sb copy, GDT, bitmaps, inode table."""
    spans = []
    if _has_super(group):
        spans.append((start, start + 1 + gdt_blocks))
    for offset, length in ((0, 1), (4, 1), (8, itable_blocks)):
        block = u32(desc, offset)
        if len(desc) >= 64:
            block |= u32(desc, offset + 0x20) << 32
        spans.append((block, block + length))
    return sorted(spans)


def _free_ranges(start, end, spans):
    """Complement of the metadata spans inside one group."""
    runs, cursor = [], start
    for span_start, span_end in spans:
        if span_end <= cursor or span_start >= end:
            continue
        if span_start > cursor:
            runs.append((cursor, span_start))
        cursor = max(cursor, span_end)
    if cursor < end:
        runs.append((cursor, end))
    return runs


def ext4_layout(path):
    """Parse an ext4 image read-only and return its block/free-block layout."""
    path = Path(path)
    with path.open("rb") as handle:
        handle.seek(1024)
        sb = handle.read(1024)
        if len(sb) < 1024 or u16(sb, 56) != EXT4_MAGIC:
            raise Refused(f"{path} is not an ext4 image")
        state = u16(sb, 0x3A)
        log_block = u32(sb, 24)
        if log_block > 6:
            raise Refused("Unsupported ext4 block size")
        block_size = 1024 << log_block
        blocks = u32(sb, 4) | (u32(sb, 0x150) << 32)
        free = u32(sb, 12) | (u32(sb, 0x158) << 32)
        first_data = u32(sb, 20)
        per_group = u32(sb, 32)
        if not block_size or not per_group or per_group & (per_group - 1):
            raise Refused("Inconsistent ext4 geometry")
        if first_data >= blocks or blocks * block_size > path.stat().st_size:
            raise Refused("Inconsistent ext4 geometry")
        desc_size = u16(sb, 0xFE) if u32(sb, 0x60) & EXT4_64BIT else 32
        if desc_size < 32:
            raise Refused("Unsupported ext4 descriptor size")
        groups = -(-(blocks - first_data) // per_group)
        if groups > 32768:
            raise Refused("Unsupported ext4 group count")
        handle.seek((2 if block_size == 1024 else 1) * block_size)
        descs = handle.read(groups * desc_size)
        if len(descs) != groups * desc_size:
            raise Refused("Truncated ext4 group descriptors")
        gdt_blocks = -(-(groups * desc_size) // block_size) + u16(sb, 0xCE)
        inodes_per_group = u32(sb, 0x28)
        inode_size = u16(sb, 0x58) or 128
        itable_blocks = -(-(inodes_per_group * inode_size) // block_size)
        runs, counted, uninit_groups = [], 0, 0

        def add_run(begin, finish):
            nonlocal counted
            counted += finish - begin
            if runs and runs[-1][1] == begin:
                runs[-1] = (runs[-1][0], finish)
            else:
                runs.append((begin, finish))

        for group in range(groups):
            desc = descs[group * desc_size:(group + 1) * desc_size]
            start = first_data + group * per_group
            end = min(start + per_group, blocks)
            if u16(desc, 0x12) & EXT4_BLOCK_UNINIT:
                # The bitmap is not on disk: every block except the group's own
                # metadata is free. Cross-check the descriptor's free count first
                # and refuse when the arithmetic disagrees.
                uninit_groups += 1
                spans = _group_spans(group, start, desc, gdt_blocks, itable_blocks)
                found = _free_ranges(start, end, spans)
                if sum(finish - begin for begin, finish in found) != u16(desc, 0x0C):
                    raise Refused(f"Uninitialised ext4 group {group} disagrees with "
                                  "its free-block count")
                for begin, finish in found:
                    add_run(begin, finish)
                continue
            bitmap_block = u32(desc, 0)
            if desc_size >= 64:
                bitmap_block |= u32(desc, 0x20) << 32
            handle.seek(bitmap_block * block_size)
            width = (end - start + 7) // 8
            bitmap = handle.read(width)
            if len(bitmap) != width:
                raise Refused("Truncated ext4 block bitmap")
            for index in range(end - start):
                if bitmap[index >> 3] >> (index & 7) & 1:
                    continue
                add_run(start + index, start + index + 1)
    return {"block_size": block_size, "blocks": blocks, "free_blocks": free,
            "counted_blocks": counted, "state": state, "runs": runs,
            "free_bytes": free * block_size, "uninit_groups": uninit_groups,
            "recover": bool(u32(sb, 0x60) & EXT4_RECOVER)}


def kiri_vm_running(rows=None):
    """True while Kiri's VM (and therefore every Docker consumer) is live."""
    for row in rows if rows is not None else processes():
        if "Virtualization.VirtualMachine" in row["command"]:
            return True
    return False


def punch_hole(fd, offset, length):
    """Mark bytes dead in APFS without changing the file's length (struct fpunchhole)."""
    fcntl.fcntl(fd, PUNCHHOLE, struct.pack("=IIqq", 0, 0, offset, length))


def compact_kiri(image, apply=False, emit=print, punch=punch_hole, running=kiri_vm_running,
                 min_reclaim=1 << 29):
    """Return the image's free ext4 blocks to APFS; Kiri never TRIMs its disk."""
    image = Path(image)
    if not image.is_file():
        raise Refused("Kiri VM image is missing")
    before = image.stat()
    layout = ext4_layout(image)
    plan = {"action": "inspect", "kind": "kiri-image", "image": str(image),
            "guest_used_bytes": (layout["blocks"] - layout["free_blocks"])
            * layout["block_size"],
            "guest_free_bytes": layout["free_bytes"],
            "reclaimable_bytes": layout["free_bytes"],
            "uninit_groups": layout["uninit_groups"],
            "host_allocated_bytes": before.st_blocks * 512}
    if layout["recover"]:
        plan.update(action="skip", reason="journal-recovery-pending")
        emit(json.dumps(plan, sort_keys=True))
        return plan
    if layout["counted_blocks"] != layout["free_blocks"]:
        raise Refused(f"ext4 free-block mismatch ({layout['counted_blocks']} "
                      f"!= {layout['free_blocks']}); refusing to compact")
    if layout["state"] & EXT4_VALID_FS != EXT4_VALID_FS:
        plan.update(action="skip", reason="filesystem-not-clean")
        emit(json.dumps(plan, sort_keys=True))
        return plan
    if layout["free_bytes"] < min_reclaim:
        plan.update(action="skip", reason="nothing-to-reclaim")
        emit(json.dumps(plan, sort_keys=True))
        return plan
    if not apply:
        emit(json.dumps(plan, sort_keys=True))
        return plan
    if running():
        raise Refused("Kiri VM is running; run 'kiri stop' first, then compact")
    after_read = image.stat()
    if (after_read.st_size, after_read.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        raise Refused("Kiri image changed while reading; retry")
    punched, failed = 0, 0
    fd = os.open(image, os.O_RDWR)
    try:
        for start, end in layout["runs"]:
            try:
                punch(fd, start * layout["block_size"], (end - start) * layout["block_size"])
                punched += (end - start) * layout["block_size"]
            except OSError:
                failed += 1
        os.fsync(fd)
    finally:
        os.close(fd)
    emit(json.dumps({"action": "compact", "kind": "kiri-image", "punched_bytes": punched,
                     "failed_runs": failed,
                     "host_allocated_before": before.st_blocks * 512,
                     "host_allocated_after": image.stat().st_blocks * 512}, sort_keys=True))
    return plan


def xcodebuild_running(rows=None):
    """True when any process on this machine is an xcodebuild (tests patch this seam)."""
    return any(row["command"].split(" ")[0].rsplit("/", 1)[-1].startswith("xcodebuild")
               for row in (rows if rows is not None else processes()))


def xcode_derived_data(home, rows=None):
    root = Path(home) / "Library/Developer/Xcode/DerivedData"
    if xcodebuild_running(rows):
        raise Refused("xcodebuild is running; refusing to drop DerivedData")
    return root if root.is_dir() else None


def builder_caches(home):
    home = Path(home)
    return [("go-build", home / "Library/Caches/go-build"),
            ("yarn", home / "Library/Caches/Yarn"),
            ("t3code-updater", home / "Library/Caches/t3code-updater")]


def reclaim_temp(roots, min_age_hours=24.0, apply=False, emit=print):
    clusters = temp_clusters(roots, min_age_hours)
    total = sum(directory_size(cluster["data"]) for cluster in clusters)
    sweep_temp(roots, min_age_hours, apply, emit)
    emit(json.dumps({"action": "temp-clusters", "count": len(clusters), "bytes": total},
                    sort_keys=True))
    return len(clusters), total


def reclaim(apply=False, emit=print, home=None, xcode=False, builders=False, temp=False,
            kiri_image=None, min_age_hours=24.0, roots=None, var_root=None):
    """Drop only named rebuildable artifacts; nothing else is ever touched."""
    home = Path(home or Path.home())
    total = 0
    if xcode:
        root = xcode_derived_data(home)
        if root is None:
            emit(json.dumps({"action": "skip", "kind": "xcode-derived-data",
                             "reason": "missing"}))
        else:
            size = directory_size(root)
            if apply:
                shutil.rmtree(root)
                total += size
                emit(json.dumps({"action": "remove", "kind": "xcode-derived-data",
                                 "bytes": size}, sort_keys=True))
            else:
                emit(json.dumps({"action": "preview", "kind": "xcode-derived-data",
                                 "path": str(root), "bytes": size}, sort_keys=True))
    if builders:
        for label, path in builder_caches(home):
            if not path.is_dir():
                continue
            size = directory_size(path)
            if apply:
                shutil.rmtree(path)
                total += size
                emit(json.dumps({"action": "remove", "kind": "builder-cache",
                                 "cache": label, "bytes": size}, sort_keys=True))
            else:
                emit(json.dumps({"action": "preview", "kind": "builder-cache",
                                 "cache": label, "path": str(path), "bytes": size},
                                sort_keys=True))
    if temp:
        total += reclaim_temp(roots or temp_roots(), min_age_hours, apply, emit)[1]
    if kiri_image:
        compact_kiri(kiri_image, apply, emit)
    return total


def default_kiri_image(home=None):
    home = Path(home or Path.home())
    for name in ("Kiri", "kiri"):
        candidate = home / "Library/Application Support" / name / "vm/data.img"
        if candidate.is_file():
            return candidate
    return home / "Library/Application Support/Kiri/vm/data.img"


def disk_report(home=None, kiri_image=None, var_root=None):
    home = Path(home or Path.home())
    usage = shutil.disk_usage("/System/Volumes/Data")
    report = {"volume": {"total_bytes": usage.total, "used_bytes": usage.used,
                         "free_bytes": usage.free,
                         "free_fraction": round(usage.free / usage.total, 4)},
              "categories": {}}
    paths = {"library": home / "Library", "library-caches": home / "Library/Caches",
             "library-developer": home / "Library/Developer",
             "library-android": home / "Library/Android", "gradle": home / ".gradle",
             "var": Path(var_root or "/private/var")}
    for name, path in paths.items():
        if path.is_dir():
            report["categories"][name] = directory_size(path)
    cache_bytes = sum(directory_size(path) for _, path in builder_caches(home) if path.is_dir())
    report["rebuildable_caches_bytes"] = cache_bytes
    if kiri_image and Path(kiri_image).is_file():
        image = Path(kiri_image)
        layout = ext4_layout(image)
        report["kiri"] = {"host_allocated_bytes": image.stat().st_blocks * 512,
                          "logical_bytes": image.stat().st_size,
                          "guest_used_bytes": (layout["blocks"] - layout["free_blocks"])
                          * layout["block_size"],
                          "guest_free_bytes": layout["free_bytes"],
                          "reclaimable_bytes": layout["free_bytes"],
                          "journal_recovery": layout["recover"],
                          "filesystem_clean": bool(layout["state"] & EXT4_VALID_FS)}
        report["categories"]["kiri"] = report["kiri"]["host_allocated_bytes"]
    return report


def try_heavy_lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Refused(f"Not a regular, single-link heavy-job lock: {path}")
        # Darwin lockf(1) uses BSD flock via O_EXLOCK, not POSIX record locks.
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise
        else:
            return fd
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def heavy_slot_count():
    try:
        return max(1, min(6, int(os.environ.get("MEGAI_HEAVY_SLOTS", "3"))))
    except ValueError:
        return 3


def mac_lease(lock_dir, count, deadline):
    # Serialize selection, not execution. Count higher occupied slots too: a gap
    # after an earlier job exits must not defeat a reduced memory budget.
    gate = try_heavy_lock(lock_dir / ".mac-heavy-admission.lock")
    if gate is None:
        return None, set(), False
    free, busy = {}, set()
    try:
        cap = mac_capacity(deadline)
        if not cap:
            return None, busy, True
        for slot in range(1, 7):
            suffix = "" if slot == 1 else f".{slot}"
            fd = try_heavy_lock(lock_dir / f".mac-heavy-test{suffix}.lock")
            if fd is None:
                busy.add(slot)
            else:
                free[slot] = fd
        if len(busy) >= min(count, cap):
            return None, busy, cap < count
        slot = min(free)
        return (slot, free.pop(slot)), busy, False
    finally:
        for fd in free.values():
            os.close(fd)
        os.close(gate)


def extra_slots_allowed(deadline):
    try:
        if deadline <= time.monotonic():
            return False
        memory = linux_memory(require_data=True)
        total, compressor = memory["total_bytes"], memory["compressor_bytes"]
        swap = memory["swap"]
        return (total > 0 and compressor * 5 < total * 4
                and swap["used_bytes"] * 5 <= swap["total_bytes"] * 4)
    except (Refused, OSError, ValueError, OverflowError, KeyError, subprocess.TimeoutExpired):
        return False


def signal_job(pgid, signum):
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Denied cancellation is not permission to admit another job. The
        # kernel still reports an existing group; wait for it to disappear.
        return True
    return True


SLOT_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def slot_notice(message):
    # Readiness alone is not a bound: another writer can fill the pipe
    # between the poll and write. Bound the reporter without changing flags
    # on the descriptor shared with the shell and foreground command.
    try:
        fd = sys.stderr.fileno()
        if select.select([], [fd], [], 0)[1]:
            subprocess.run(["/usr/bin/printf", "%s\n", message], stdin=subprocess.DEVNULL,
                           stdout=fd, stderr=subprocess.DEVNULL, timeout=0.05, check=False)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def watch_slot_job(command, previous_mask):
    child = None
    cancelled = None

    def forward(signum, _frame):
        nonlocal cancelled
        cancelled = cancelled or signum
        if child is not None:
            signal_job(child.pid, signum)

    for sig in SLOT_SIGNALS:
        signal.signal(sig, forward)
    signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
    if cancelled is not None:
        return 128 + cancelled
    child = subprocess.Popen(command, start_new_session=True)
    if cancelled is not None:
        signal_job(child.pid, cancelled)
    # The guardian owns the lease independently. Do not kill a foreground
    # runner when its launcher disappears: the runner may still be waiting on
    # workers in other sessions, including workers already reparented to PID 1.
    # Killing the runner would destroy that supervision and release too early.
    status = child.wait()
    while signal_job(child.pid, 0):
        time.sleep(0.05)
    return status if status >= 0 else 128 - status


def run_in_heavy_slot(command, timeout):
    count = heavy_slot_count()
    lock_dir = Path.home() / ".pi/agent"
    lock_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    guardian = None
    interrupted = None

    def forward(signum, _frame):
        nonlocal interrupted
        interrupted = interrupted or signum
        if guardian is not None:
            try:
                os.kill(guardian, signum)
            except ProcessLookupError:
                pass

    handlers = {sig: signal.signal(sig, forward) for sig in SLOT_SIGNALS}
    try:
        busy, restricted = set(), False
        while interrupted is None:
            if timeout and time.monotonic() >= deadline:
                break
            for slot in range(1, count + 1):
                if interrupted is not None:
                    return 128 + interrupted
                if timeout and time.monotonic() >= deadline:
                    break
                if memory_platform() == "darwin":
                    until = time.monotonic() + 1
                    lease, busy, restricted = mac_lease(lock_dir, count, min(until, deadline) if timeout else until)
                    if lease is None:
                        break
                    slot, fd = lease
                elif slot == 2:
                    probe_deadline = time.monotonic() + 0.25
                    if timeout:
                        probe_deadline = min(probe_deadline, deadline)
                    restricted = not extra_slots_allowed(probe_deadline)
                    if restricted:
                        busy.intersection_update({1})
                        break
                    if timeout and time.monotonic() >= deadline:
                        break
                if memory_platform() != "darwin":
                    suffix = "" if slot == 1 else f".{slot}"
                    fd = try_heavy_lock(lock_dir / f".mac-heavy-test{suffix}.lock")
                    if fd is None:
                        busy.add(slot)
                        continue
                busy.discard(slot)
                try:
                    if interrupted is not None:
                        return 128 + interrupted
                    if timeout and time.monotonic() >= deadline:
                        break
                    # Block signals until the guardian has its handlers and the
                    # launcher knows which PID to forward to.
                    mask = signal.pthread_sigmask(signal.SIG_BLOCK, SLOT_SIGNALS)
                    try:
                        if interrupted is not None:
                            return 128 + interrupted
                        if timeout and time.monotonic() >= deadline:
                            break
                        guardian = os.fork()
                        if guardian == 0:
                            try:
                                os.setsid()
                                slot_notice(f"megai-task-resources: slot {slot}/{count}")
                                status = watch_slot_job(command, mask)
                            except (OSError, ValueError) as exc:
                                slot_notice(f"Refused: {exc}")
                                status = 2
                            os._exit(status)
                    finally:
                        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
                    _, status = os.waitpid(guardian, 0)
                    guardian = None
                    result = os.waitstatus_to_exitcode(status)
                    return result if result >= 0 else 128 - result
                finally:
                    os.close(fd)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(2 if restricted and memory_platform() == "darwin" else 0.25, remaining))
        if interrupted is not None:
            return 128 + interrupted
        note = "; memory preflight restricted admission" if restricted else ""
        busy_slots = ", ".join(map(str, sorted(busy))) or "none"
        slot_notice(f"megai-task-resources: timed out; busy slots: {busy_slots}{note}")
        return 75
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def slot_cli(argv):
    parser = argparse.ArgumentParser(prog="megai-task-resources slot", usage="%(prog)s [-t SECONDS] -- CMD [ARGS...]")
    parser.add_argument("-t", type=float, default=3600, metavar="SECONDS", help="maximum wait (default: 3600)")
    boundary = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:boundary])
    command = argv[boundary + 1:]
    if not command:
        parser.error("expected -- CMD [ARGS...]")
    if not math.isfinite(args.t) or args.t < 0:
        parser.error("-t must be finite and nonnegative")
    try:
        return run_in_heavy_slot(command, args.t)
    except (Refused, OSError, ValueError) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["capacity"]:
        print(mac_capacity(time.monotonic() + 1) if memory_platform() == "darwin" else heavy_slot_count())
        return 0
    if argv[:1] == ["slot"]:
        return slot_cli(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.epilog = "For heavy-job slots: %(prog)s slot --help"
    parser.add_argument("action", choices=("labels", "cleanup", "sweep", "caches", "mem",
                                          "disk"))
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--repo-dir", type=Path, action="append", default=[])
    parser.add_argument("--projects-root", type=Path, default=Path.home() / "PROJECTS")
    parser.add_argument("--gradle-cache", type=Path, default=Path.home() / ".gradle/caches")
    parser.add_argument("--task")
    parser.add_argument("--context", default="kiri")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--commit")
    parser.add_argument("--min-age-hours", type=float, default=24.0)
    parser.add_argument("--anonymous-volumes", action="store_true")
    parser.add_argument("--temp-clusters", action="store_true")
    parser.add_argument("--idle-servers", action="store_true")
    parser.add_argument("--min-idle-hours", type=float, default=8.0)
    parser.add_argument("--xcode", action="store_true")
    parser.add_argument("--builders", action="store_true")
    parser.add_argument("--kiri", action="store_true")
    parser.add_argument("--kiri-image", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--var-root", type=Path)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.min_age_hours < 0 or not args.min_age_hours < 10 ** 6:
            raise Refused("Invalid age gate")
        if args.min_idle_hours < 0 or not args.min_idle_hours < 10 ** 6:
            raise Refused("Invalid idle gate")
        if args.action in ("labels", "cleanup"):
            if not args.task:
                raise Refused("--task is required")
            expected = labels(args.repo, args.task)
            if args.action == "labels":
                if args.apply:
                    raise Refused("--apply is only valid for cleanup")
                try:
                    remember(args.repo, args.task)
                except OSError as exc:
                    # Recording is a convenience for later sweeps, never a gate.
                    print(f"warning: cannot record repo identity: {exc}", file=sys.stderr)
                print(json.dumps(expected, sort_keys=True))
            else:
                verify_delivery(args.repo, args.commit or "", args.remote)
                cleanup(Docker(args.context), expected, args.apply)
        elif args.action == "sweep":
            sweep(Docker(args.context), args.repo_dir, args.anonymous_volumes, args.apply,
                  args.min_age_hours)
            if args.temp_clusters:
                sweep_temp(temp_roots(), args.min_age_hours, args.apply)
            if args.idle_servers:
                sweep_servers(args.min_idle_hours, args.apply)
        elif args.action == "mem":
            if args.apply:
                raise Refused("--apply is only valid for cleanup, sweep and caches")
            if not 1 <= args.top <= 100:
                raise Refused("Invalid --top")
            print(json.dumps(memory_report(args.top), sort_keys=True))
        elif args.action == "disk":
            image = args.kiri_image or (default_kiri_image() if args.kiri else None)
            if image is not None and not Path(image).is_file():
                raise Refused("Kiri VM image is missing")
            print(json.dumps(disk_report(args.home, image, args.var_root), sort_keys=True))
            if args.xcode or args.builders or args.temp_clusters or image is not None:
                reclaim(args.apply, home=args.home, xcode=args.xcode, builders=args.builders,
                        temp=args.temp_clusters, kiri_image=image,
                        min_age_hours=args.min_age_hours, roots=None, var_root=args.var_root)
        else:
            if args.apply and not args.gradle_cache.is_dir():
                raise Refused("Gradle cache directory is missing")
            sweep_caches(args.gradle_cache, args.projects_root, args.apply)
        return 0
    except (Refused, OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
