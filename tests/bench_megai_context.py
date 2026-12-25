"""Paired manual startup/scan trial. Only use a trusted, executable baseline."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

CURRENT = Path(__file__).resolve().parents[1] / "scripts/megai_context.py"


def bench(baseline, rounds):
    commands = (baseline.resolve(strict=True), CURRENT)
    if rounds < 2 or rounds % 2:
        raise ValueError("use an even number of rounds >= 2")
    with tempfile.TemporaryDirectory() as root:
        tiny = "function foo() {}"
        Path(root, "tiny.js").write_text(tiny)
        line = "const test = 12345678;\n"
        Path(root, "sample.js").write_bytes(line.encode() * 900_000)
        cases = [
            (["--repair", "tiny.js"], f'<file name="tiny.js">\n{tiny}\n</file>\n'),
            (["--ranges", "sample.js:900000-900000"],
             json.dumps([dict(path="sample.js", start=900000, end=900000, text=line)],
                        separators=(",", ":")) + "\n"),
        ]
        for args, expected in cases:
            times = [[], []]
            for i in range(rounds + 1):  # untimed validation, then AB/BA
                for arm in ((0, 1) if i % 2 else (1, 0)):
                    start = time.monotonic_ns()
                    out = subprocess.check_output([commands[arm], *args], cwd=root, timeout=15)
                    ms = (time.monotonic_ns() - start) / 1e6
                    if out != expected.encode():
                        raise ValueError("packet mismatch")
                    if i:
                        times[arm].append(ms)
            print(json.dumps(dict(args=args, rounds=rounds,
                                  median_ms=[round(statistics.median(t), 2) for t in times],
                                  samples_ms=times)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--rounds", type=int, default=12)
    args = parser.parse_args()
    bench(args.baseline, args.rounds)
