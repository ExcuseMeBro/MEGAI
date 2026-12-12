# MEGAI team

The [routing rule](../pi-config/agent/rules/team.md) runs in the normal agent session.
It separates the user-facing lead from engineering owners, not two extra paid calls.
Brokan is the only shared log. The reporting process cannot dispatch work or change cards.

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
