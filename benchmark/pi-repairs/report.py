"""Recompute evidence offline from the ordered run log and the pinned stdlib."""
import csv
import hashlib
import inspect
from pathlib import Path
from statistics import median

from cases import CASES, fixture
from verify import check


def report():
    with Path(__file__).with_name("records.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 40 or len(set(c[0] for c in CASES)) != 20:
        raise ValueError("need 20 complete pairs")
    totals = {"read": [], "attach": []}
    for i, case in enumerate(CASES):
        name = case[0]
        ref, broken, _ = fixture(i)
        clean = inspect.getsource(ref).encode()
        red, passed = check(i, clean)
        if len(broken.encode()) > 2048:
            raise ValueError("outside repair scope")
        order = ("read", "attach") if i % 2 == 0 else ("attach", "read")
        for arm, row in zip(order, rows[2*i:2*i+2]):
            calls = row["tools"].split("+")
            tokens = sum(int(row[k]) for k in ("input", "output", "cacheRead", "cacheWrite"))
            if (row["kind"] != arm or row["case"] != name
                    or int(row["totalTokens"]) != tokens or tokens <= 0
                    or row["sha256"] != hashlib.sha256(clean).hexdigest()
                    or (int(row["red"]), int(row["passed"])) != (red, passed)
                    or calls.count("edit") != 1 or set(calls) - {"read", "edit"}
                    or (arm == "read") != ("read" in calls)
                    or not 2 + (arm == "read") <= int(row["turns"]) <= len(calls) + 1  # batched reads
                    or min(int(row["ms"]), int(row["verify_ms"])) <= 0):
                raise ValueError("inconsistent evidence: " + name)
            totals[arm].append(int(row["ms"]) + int(row["verify_ms"]))
    tokens = {}
    for arm, times in totals.items():
        sums = {key: sum(int(r[key]) for r in rows if r["kind"] == arm)
                for key in ("turns", "input", "output", "cacheRead", "cacheWrite", "totalTokens",
                            "ms", "verify_ms", "red", "passed")}
        tokens[arm] = sums["totalTokens"]
        print(arm, sums, "elapsed_ms", sum(times), "median_ms", median(times))
    a, b = totals.values()
    wins = [y < x for x, y in zip(a, b)]
    print("wins", sum(wins), "AB", sum(wins[::2]), "BA", sum(wins[1::2]))
    if sum(wins) < 15 or median(b) >= median(a) or tokens["attach"] > tokens["read"]:
        raise ValueError("no adoption")


if __name__ == "__main__":
    report()
