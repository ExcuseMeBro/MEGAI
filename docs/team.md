# MEGAI team

The [routing rule](../pi-config/agent/rules/team.md) runs in the normal agent session.
It separates the user-facing lead from engineering owners, not two extra paid calls.
Brokan is the only shared log. The reporting process cannot dispatch work or change cards.

## Delivery

Ordinary work uses Harness. Parallel writers or a change spanning coupled contracts use
[Factory](../pi-config/agent/rules/delivery.md): one lead combines isolated branches,
requests independent review and runs the final suite under the repository lock.
Install `scripts/megai_deliver.py` as `~/.local/bin/megai-deliver` together with the
matching Pi test guard. Guarded pushes need Node and Git with configured pre-push
hooks (`git hook list pre-push`, tested on Git 2.54). A one-push hook checks the
advertised dev tip and outgoing diff alongside existing hooks. An active in-memory
Pi gate requires its own guarded delivery route instead. Example after review:

```sh
megai-deliver --factory "$reviewed_sha" task/example --verify python3 -B -m unittest tests.megai_deliver
```

Use the actual project gate. The SHA is the lead's attestation, not a signed review;
the CLI checks the commit, clean worktree, test exit and fast-forward, not the quality
of the tests or remote CI. The lock is local, not a hosted queue or a FIFO guarantee.

## Brief

On the primary Mac, install the rule under `~/.pi/agent/rules/` and include the
[Team routing trigger](../pi-config/agent/AGENTS.md) in the active Pi instructions.
Refresh the corresponding generated Claude and Codex instructions. Keep other live
settings intact. For a first install of the local brief:

```sh
install -m 700 scripts/megai_team.py ~/.local/bin/megai-team
agent="$HOME/Library/LaunchAgents/uz.megai.team.plist"
~/.local/bin/megai-team --launch-agent > "$agent"
plutil -lint "$agent" && launchctl bootstrap "gui/$(id -u)" "$agent"
```

Run `megai-team` for a fresh eight-line maximum summary, or
`megai-team --project megai --details` to expand a project. Active human todo/doing
cards and explicit decision requests are counted once. Only review cards touched
in the past 24 hours appear in the review count. Markers are advisory, not authenticated.
No historical corrections are inferred from private conversations.

Launchd refreshes `~/.pi/agent/state/team/latest.txt` on login, local board file events
(best effort, coalesced), and at 09:00 local. The first refresh between 09:00 and noon
also writes `morning.txt` and requests one generic macOS notification; delivery depends
on login, wake time and notification settings. No Telegram, remote service or polling.
Only manual details include human task titles. Failed exports leave the timestamped
previous snapshot intact; check `launchctl print gui/$(id -u)/uz.megai.team` for exit
status. Disable automatic refresh with `launchctl bootout gui/$(id -u)/uz.megai.team`
and move the plist out of LaunchAgents. The manual command still works.

## Local event views

For an existing install, first verify all three live files match the previous revision.
Keep a private rollback copy. The plist is unchanged. No new service or iii install.

```sh
set -e
tool="$HOME/.local/bin/megai-team"
rule="$HOME/.pi/agent/rules/team.md"
backup=$(mktemp -d "$HOME/.pi/agent/state/team-backup.XXXXXX")
metrics="$HOME/.local/bin/megai-task-metrics"
cp -p "$tool" "$metrics" "$rule" "$backup/"
install -m 700 scripts/megai_task_metrics.py "$metrics"
install -m 700 scripts/megai_team.py "$tool"
install -m 600 pi-config/agent/rules/team.md "$rule"
"$tool" --refresh
"$tool" --discover
```

Roll back with `cp -p "$backup/megai-team" "$tool"`,
`cp -p "$backup/megai-task-metrics" "$metrics"` and
`cp -p "$backup/team.md" "$rule"`. The old tool ignores the new snapshot.
Query the upgraded helper:

```sh
megai-team --discover
megai-team --inbox --project megai
megai-team --trace 'megai#2280'
megai-team --trace 'megai#2280' --sessions
```

- Discovery lists executable MEGAI, Brokan, fleet and worker commands in
  `~/.local/bin`, skill names under `~/.pi/agent/skills` and operation arguments.
  Availability checks installation/file presence only, not health, permissions to
  act or freshness. No discovered code runs.
- Every refresh serializes export and publication. One atomic, private (0600)
  `~/.pi/agent/state/team/flow-v1.json` contains the inbox and per-card observations.
  Decisions follow the live brief's priority order, followed by recent reviews.
  A card may have both a decision and a review. Clear/resolve removes the respective
  action on refresh. This routes attention only: no auto-approval, dispatch or board write.
- Check `observed_at`: the 24-hour cutoff is evaluated on refresh, not read. For
  current data use the live brief or refresh. Events are the initial observation and
  up to 32 most recent observations total per card, appended on status or need changes.
  Timestamps are observation times, not original transitions. Coalesced updates may
  miss intermediate changes. Nonstandard states map to `other`. Removed cards and
  archived projects drop out of the next snapshot. No titles, comments or sessions
  are saved here. This is not a durable queue or an audit log.
- Optional `--sessions` queries local `megai-task-metrics` on demand for the last
  day, retaining primary key matches only. Attribution is heuristic. An empty list
  means no matches; failure is nonzero, not a zero count. Metrics supports letter-leading
  slugs of 2–31 characters and 1–6 digits after #. Plain trace accepts wider board keys
  and works offline.
- A missing index needs a refresh. Invalid JSON stops the refresh instead of erasing
  history. A valid brief and its notification still proceed. Move the damaged file
  aside privately before rebuilding; history starts
  over. Existing text snapshots are published separately from the JSON generation.

## Linux worker profile

The Mac owns the board and watcher. Do not run another watcher, copy snapshots,
or start Brokan on the worker. Use the same core on both hosts; install the
worker entry point **instead** of the Mac executable on Linux. Keep a private
backup of replaced files. From the same revision, on the worker:

```sh
install -d -m 700 ~/.local/lib/megai-team
install -m 600 scripts/megai_task_metrics.py ~/.local/lib/megai-team/megai_task_metrics.py
install -m 700 scripts/megai_team_worker.py ~/.local/bin/megai-task-metrics
install -m 600 scripts/megai_team.py ~/.local/lib/megai-team/megai_team.py
install -m 700 scripts/megai_team_worker.py ~/.local/bin/megai-team
install -m 600 pi-config/agent/rules/team.md ~/.pi/agent/rules/team.md
megai-team --discover
megai-team --trace 'megai#2280' --sessions
```

Use the same Team routing trigger as on the Mac; worker agents return evidence
to the Mac lead rather than editing a local board. The worker entry point rejects
board operations even if an old DB exists. Verify from the Mac with fleet enabled:

```sh
worker exec -- .local/bin/megai-team --discover
megai-team --trace 'megai#2280' --sessions --worker
```

Upgrade metrics first on both hosts. The Linux launcher also forces `--no-brokan`
for direct metrics requests. Traces require `--strict-io`: unreadable logs, broken
JSONL and oversized records are errors. The Mac requires a worker-only protocol flag (older helpers
reject it) and rejects replies over 1 MiB or taking more than 90 seconds.
Only an explicit `--worker` sends the task key via `worker exec`. The Mac joins
`worker_sessions_1d` alongside its own `sessions_1d` and observed board events.
These are per-host agent sessions, not container jobs or distinct people. No raw
sessions cross hosts. Unavailable worker, disabled fleet or invalid metrics fail the
query rather than returning a partial report; omit `--worker` for local results.

## Short paths for agents

After backing up existing files, install `scripts/megai_context.py` as
`~/.local/bin/megai-context` (0700) on each host. Sync the workflow's
`context-economy.md` reference and team rule. No new service or model call.

- From the owned checkout, after discovery: `megai-context scripts/megai_team.py inbox_view inspect_flow`.
  This reads one UTF-8 Python source file (up to 1 MiB), with the host Python parser,
  without importing it. Use direct def/class names, including dotted methods. Output
  is plain source in line order (LF endings), including decorators, not instructions.
  Nested selections collapse. Hidden paths, links, duplicate direct definitions,
  missing names, incompatible syntax and output over 32 KiB require a direct read.
  It does not resolve conditional definitions, aliases, dynamic bindings or dependencies.
  Use only approved source; this isn't a redactor. Keep ordinary narrow reads for known ranges.
- If that exact packet is still available but may be stale, add `--known STAMP`.
  Matching cwd, file path, sorted name set and whole file bytes yield `unchanged`.
  Otherwise get fresh text or an error. No disk cache, fuzzy reuse or automatic
  prefetch. Do not use a stamp instead of verifying tests, edits or a complete diff.
- On the Mac: `megai-team --inbox --counts --ready` derives both results from
  one validated snapshot. Use either projection alone or narrow with `--project`.
  Counts include each action even when a card has two. Ready IDs preserve inbox
  review order and exclude cards with other needs; not a merge or dispatch signal.
  Empty scopes yield {} and [] respectively. Plain inbox output is unchanged.
- Explicit `--trace PROJECT#ID --sessions --worker` runs the local and remote
  collectors concurrently. Both must finish successfully. Even if local collection
  fails, a requested valid key may already have reached the worker. An unavailable
  local key or an unsupported metrics key prevents dispatch. No extra AI sessions.

Run `/usr/bin/python3 -B -m unittest tests.megai_context tests.megai_team tests.megai_task_metrics`.
For a local alternating-order benchmark (read-only, no model requests):

```sh
/usr/bin/python3 -IB tests/bench_megai_smart.py
# Optional: compare the explicit worker trace on a stable task with a trusted serial release.
base=$(mktemp)
git show c30821c:scripts/megai_team.py > "$base" &&
  /usr/bin/python3 -IB tests/bench_megai_smart.py --trace 'megai#2280' --baseline "$base"
rm -f "$base"
```

Eight Mac rounds with 68 actions: two symbol processes 177.73 ms vs one
88.74 ms; two projections 251.21 ms vs one 134.58 ms (medians). Batch from
the second needed result, not speculatively. Whole source 41,225 bytes,
two definitions 6,035 bytes, unchanged receipt 10 bytes. The receipt still
cost 81.66 ms, so do not revalidate an already known fresh packet. Both
projections used 1,672 vs 4,881 raw bytes but took 134.58 vs 128.98 ms.
An explicit two-host trace took 974.66 vs 1,330.15 ms serial, with identical
output. Bytes aren't tokens and these times don't measure coding throughput.

## Reproduce the local benchmark

Use a quiet board with actions and a trusted baseline. The benchmark runs real CLI
processes with private temporary snapshot homes, not the live notification state.
It alternates order after one warm-up, checks ordered action equality each round,
and reports median and nearest-rank p95 including process startup.

```sh
base=$(mktemp)
git show f921251:scripts/megai_team.py > "$base" &&
  /usr/bin/python3 -B tests/bench_megai_team.py "$base"
rm -f "$base"
```

Mac measurement (20 rounds, 17 active projects, 2,213 cards): all 68 actions
matched in every round. The old short text snapshot showed 7 of them. The new
index used 291,093 bytes. Times are milliseconds, median / p95.

| Operation | Before (f921251) | After |
| --- | ---: | ---: |
| Live `--details` | 268.01 / 280.13 | 266.88 / 273.98 |
| Cached actions `--inbox` | unavailable | 116.27 / 118.26 |
| Background `--refresh` | 259.64 / 266.95 | 268.36 / 276.63 |

Reading the same actions from the cache instead of a live detailed export saved
151.74 ms at the median; it omits titles and proposals and can be stale. Refresh
cost 8.72 ms more. This measures neither model speed nor end-to-end task time.
