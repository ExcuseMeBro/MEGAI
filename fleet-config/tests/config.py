"""Check the portable manifests and Mac diagnostic boundaries without a live account."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "macos"
for host, totals in (("macos", (30, 17, 7, 68, 3)), ("linux", (1, 1, 1, 1, 0))):
    directory = ROOT / host / "OpenBot"
    profiles, channels, layout = [
        json.loads((directory / (name + ".json")).read_text())
        for name in ("profiles", "channels", "layout")
    ]
    groups, pins = layout["groups"], layout["pins"]
    assert (len(profiles), len(channels), len(groups),
            sum(len(c["members"]) for c in channels.values()), len(pins)) == totals
    assert set(pins) <= profiles.keys() and len(pins) == len(set(pins))
    items = [item for group in groups.values() for item in group]
    assert sorted(items) == sorted([*profiles, *("#" + name for name in channels)])
    assert {p.parent.name for p in directory.glob("Agents/*/AGENTS.md")} == profiles.keys()
    for name, p in profiles.items():
        assert set(p) == {"model", "provider", "reasoningEffort"} and all(p.values())
        doc = (directory / "Agents" / name / "AGENTS.md").read_text()
        assert doc.startswith("# " + name)
    for name, channel in channels.items():
        members = channel["members"]
        assert channel["isolated"] is True and channel["instructions"]
        assert len(members) == len(set(members)) and set(members) <= profiles.keys()
        assert channel["lead"] == (name if name.startswith("Project-") else "Ursa")
        assert channel["lead"] in members
    print("PASS", host, totals)

with patch.dict(os.environ, FACTORY_WORKER_ENV="test-peer"):
    status = runpy.run_path(str(MAC / "bin/factory-status"))["main"]
peer = b'[{"environmentId":"test-peer","status":"reachable"}]'
for links, mode, kiri, app, expect in [
        (peer, b"auto", b"27", b"1", 0), (peer, b"mac+worker", None, b"1", 1),
        (b"[]", b"auto", b"27", b"1", 1), (b"invalid", b"auto", b"27", b"1", 1),
        (peer, b"mac", None, b"1", 0), (peer, b"auto", b"27", None, 1),
        (peer, b"other", None, b"1", 1), (peer.replace(b"reachable", b"expired"), b"auto", b"27", b"1", 1)]:
    calls = []

    def probe(*args):
        name = Path(args[0]).name
        calls.append(name)
        return dict(pgrep=app, t3=links, fleet=mode, worker=kiri)[name]

    with patch.dict(status.__globals__, probe=probe), contextlib.redirect_stdout(io.StringIO()) as buf:
        assert status() == expect
    assert ("worker" in calls) == (mode in (b"auto", b"mac+worker"))
    assert "test-peer" not in buf.getvalue()
print("PASS 8 status cases")

rollout = (MAC / "OpenBot/Shared/agent-rollout.md").read_text()
assert not any(level in row for row in rollout.splitlines() if row.startswith("|")
               for level in ("CRAWL", "WALK", "RUN"))
print("PASS no operational grants")

agent = "agent-" + str(uuid.uuid4())
with patch.dict(os.environ, FACTORY_URSA_ID=agent):
    dispatch = runpy.run_path(str(MAC / "bin/factory-e2e"))["main"]
line = "PASS worker MEGAI 992ad0140fe6a52e26f05b2d9ffcafe58527526e review-core 12/12 run=" + str(uuid.uuid4())
request = uuid.uuid4()
line += " request=" + request.hex
reply = dict(agent={"id": agent}, deliveryId="test", answer=line, status="completed")
mismatch = line.replace(request.hex, uuid.uuid4().hex)
for changes, previous, code, expected in [
        ({"answer": mismatch}, "", 0, 1),
        ({}, "", 0, 0), ({}, line, 0, 1), ({"agent": {"id": "other"}}, "", 0, 1),
        ({"answer": "not " + line}, "", 0, 1), ({"status": "queued"}, "", 0, 1),
        ({"deliveryId": ""}, "", 0, 1), ({}, "", 5, 5)]:
    job = subprocess.CompletedProcess([], code, stdout=json.dumps({**reply, **changes}))
    current = mismatch if changes.get("answer") == mismatch else line
    with patch("uuid.uuid4", return_value=request), \
            patch.dict(dispatch.__globals__, receipt=iter([previous, current]).__next__), \
            patch("subprocess.run", return_value=job) as run, contextlib.redirect_stdout(io.StringIO()):
        assert dispatch() == expected
        run.assert_called_once()
        assert request.hex in run.call_args.kwargs["input"]
print("PASS 8 dispatch cases")
