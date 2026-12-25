"""Local paired CLI benchmark. Requires the Mac's installed Brokan and a quiet board."""

from datetime import datetime
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter


ROUNDS = 20


def actions(report):
    needs, reviews = [], []
    for line in report.decode().splitlines():
        if line.startswith("→ "):
            key, action, *_ = line[2:].split(" · ")
            needs.append((key, action))
        elif line.startswith("Review: "):
            reviews.extend((key, "review") for key in line[8:].split(", "))
    return needs + reviews


def benchmark(home, baseline):
    state = home / ".pi/agent/state/team"
    state.mkdir(parents=True)
    # Keep both refreshes off the real snapshots and notification path.
    (state / "morning.txt").write_text(f"MEGAI · {datetime.now():%Y-%m-%d} ")
    (home / ".local/bin").mkdir(parents=True)
    for relative in (".local/bin/brokan", "brokan"):
        (home / relative).symlink_to(Path.home() / relative)
    env = dict(os.environ, HOME=str(home))
    current = Path(__file__).resolve().parents[1] / "scripts/megai_team.py"
    cases = {
        "old_refresh": (baseline, "--refresh"), "new_refresh": (current, "--refresh"),
        "old_live": (baseline, "--details"), "new_live": (current, "--details"),
        "new_cached": (current, "--inbox"),
    }
    durations = {name: [] for name in cases}
    expected = None
    for i in range(ROUNDS + 1):
        outputs = {}
        for name in (cases if i % 2 == 0 else reversed(cases)):
            start = perf_counter()
            outputs[name] = subprocess.check_output(
                [sys.executable, "-I", *cases[name]], env=env, timeout=45)
            elapsed = (perf_counter() - start) * 1000
            if i:
                durations[name].append(elapsed)
            if name == "old_refresh":
                shown = len(actions((state / "latest.txt").read_bytes()))
        if expected is None:
            expected = actions(outputs["old_live"])
        cached = [(row["task"], row["action"]) for row in json.loads(outputs["new_cached"])["inbox"]]
        if not expected or not (expected == actions(outputs["old_live"]) == actions(outputs["new_live"]) == cached):
            raise SystemExit("No actions, board changed or action mismatch; do not compare.")
    index = state / "flow-v1.json"
    flow = json.loads(index.read_bytes())
    print(json.dumps(dict(rounds=ROUNDS, projects=len(flow["projects"]), cards=len(flow["cards"]),
                          actions=len(expected), old_snapshot_actions=shown, index_bytes=index.stat().st_size,
                          ms={name: dict(median=round(median(times), 2),
                                         p95=round(sorted(times)[ceil(0.95 * ROUNDS) - 1], 2))
                              for name, times in durations.items()}), indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        benchmark(Path(directory), Path(sys.argv[1]).resolve(strict=True))
