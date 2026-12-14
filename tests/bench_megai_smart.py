"""Manual Mac trial. Uses current snapshots, never refreshes or runs a model."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / "scripts/megai_team.py"
CONTEXT = ROOT / "scripts/megai_context.py"
FILE = "scripts/megai_task_metrics.py"
NAMES = ("summarize", "build_report")


def check_fixture():
    at = "2026-12-15T00:00:00+00:00"
    cards = {}
    for key, need in [("app#1", "approval"), ("app#2", None)]:
        event = dict(at=at, status="review", need=need)
        cards[key] = dict(status="review", need=need, events=[event])
    data = dict(observed_at=at, projects=["app"], cards=cards,
                inbox=[dict(task="app#1", action="review"), dict(task="app#2", action="review"),
                       dict(task="app#1", action="approval")])
    with tempfile.TemporaryDirectory() as home:
        state = Path(home) / ".pi/agent/state/team"
        state.mkdir(parents=True)
        (state / "flow-v1.json").write_text(json.dumps(data))
        result = subprocess.check_output([sys.executable, "-IB", TEAM, "--inbox", "--counts", "--ready"],
                                         env=dict(os.environ, HOME=home), timeout=10)
    if json.loads(result) != dict(observed_at=at, counts={"app": {"approval": 1, "review": 2}},
                                  ready=["app#2"]):
        raise ValueError("blocked-review fixture mismatch")


def measure(*commands):
    start = time.monotonic()
    outputs = [subprocess.check_output([sys.executable, "-IB", *cmd], cwd=ROOT, timeout=165)
               for cmd in commands]
    return (time.monotonic() - start) * 1000, outputs


def benchmark(rounds, trace, baseline):
    if rounds < 1 or bool(trace) != bool(baseline):
        raise ValueError("positive rounds and either both --trace/--baseline or neither")
    inbox = [TEAM, "--inbox"]
    packet = [CONTEXT, FILE, *NAMES]
    first_ms, (initial,) = measure(packet)
    receipt = initial.splitlines()[0].split()[-1].decode()
    # Independently inspected source ranges at c30821c. Re-check if metrics moves.
    lines = (ROOT / FILE).read_bytes().splitlines(keepends=True)
    reference = [f"{FILE}:{a}-{b}\n".encode() + b"".join(lines[a-1:b])
                 for a, b in [(479, 566), (705, 737)]]
    if initial.split(b"\n", 1)[1] != b"".join(reference):
        raise ValueError("first packet does not match inspected source")
    check_fixture()
    jobs = {
        "two_processes": [[CONTEXT, FILE, name] for name in NAMES],
        "batch": [packet], "reuse": [[*packet, "--known", receipt]],
        "raw": [inbox], "separate": [[*inbox, flag] for flag in ("--counts", "--ready")],
        "combined": [[*inbox, "--counts", "--ready"]],
    }
    if trace:
        flags = ["--trace", trace, "--sessions", "--worker"]
        jobs.update(serial=[[baseline, *flags]], parallel=[[TEAM, *flags]])
    samples = defaultdict(list)
    sizes = {}
    for index in range(rounds):
        result = {}
        for label in (reversed(jobs) if index % 2 else jobs):
            ms, outputs = measure(*jobs[label])
            samples[label].append(ms)
            sizes[label] = sum(map(len, outputs))
            result[label] = outputs
        if trace and result["serial"] != result["parallel"]:
            raise ValueError("traces differ; use a stable task and snapshot")
        bodies = [s.split(b"\n", 1)[1] for s in result["two_processes"]]
        if (bodies != reference or result["batch"][0] != initial
                or result["reuse"] != [b"unchanged\n"]):
            raise ValueError("context mismatch")
        raw = json.loads(result["raw"][0])
        counts = defaultdict(Counter)
        blocked = set()
        reviews = []
        for item in raw["inbox"]:
            key, action = item["task"], item["action"]
            counts[key.split("#")[0]][action] += 1
            if action == "review":
                reviews.append(key)
            else:
                blocked.add(key)
        expected = dict(observed_at=raw["observed_at"], counts=counts,
                        ready=[key for key in reviews if key not in blocked])
        a, b = map(json.loads, result["separate"])
        if (json.loads(result["combined"][0]) != expected
                or a != {k: expected[k] for k in ("observed_at", "counts")}
                or b != {k: expected[k] for k in ("observed_at", "ready")}):
            raise ValueError("inbox mismatch or changed snapshot")
    return dict(rounds=rounds, first_ms=round(first_ms, 2), actions=len(raw["inbox"]), file_bytes=(ROOT / FILE).stat().st_size,
                bytes_last=sizes, median_ms={k: round(statistics.median(v), 2) for k, v in samples.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--baseline", type=Path, help="trusted previous megai_team.py (serial join)")
    parser.add_argument("--trace", help="send this key to the installed worker for comparison")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.rounds, args.trace, args.baseline), indent=2))
