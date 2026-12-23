# Fleet: Mac + Linux

Portable settings, **not** a user-data backup or an installer. This branch includes the
[Pi, Claude and Codex snapshot](../pi-config/README.md). Nothing in this directory is
loaded by that installer. Review each file before placing it on a trusted host; back up
existing files. Never replace an OpenBot database, credentials or permission settings.

## Both computers

- Use Python 3.9+ at /usr/bin/python3, Git, current Node, OpenBot desktop and T3 Code
  with the Pi provider. Sign in separately. Link environments through T3 if desired.
  Do not copy pairing tokens, account data, host keys or message history.
- Copy `Factory/AGENTS.md` into `~/Factory/` and `bin/factory` to `~/.local/bin/` (executable).
  Register that folder once as a local **Factory** project in T3 on each host. Use
  Pi / openai-codex/gpt-6.3-astra / medium for portable starts. Retain the user's access
  settings. On Linux use the active t3code.service CLI when T3 runtime versions exist.
- `factory status` tests local T3 and reports the desktop process, not sign-in.
  `factory check` also runs the 12 historical review-core tests from commit
  `992ad0140fe6a52e26f05b2d9ffcafe58527526e` in a full MEGAI clone at
  `~/PROJECTS/MEGAI` (Mac) or `~/Projects/MEGAI` (Linux). Node paths are Homebrew
  on Apple Silicon and the mise shim on Linux.
- For a requested portable task, inspect `factory list` before sending the brief on
  stdin to `factory run <request-id> --brief` (waits, 2 KiB brief) or `factory start
  <request-id>`; read the outcome with `factory result <request-id> [--status-only]`.
  `factory audit` prints local Ursa usage counters only. Claims are local, not distributed locks.
  Only a failed spawn releases a claim. Never replay a possibly accepted request. Only a reviewed, clean Git commit can
  move between hosts. Use the standard origin fetch mapping; custom destinations
  can prevent saves. See [checkpoint rules](Factory/AGENTS.md) for save/show/resume.
  The phone connects to the awake, online host. There is no automatic failover.

## OpenBot desktop

Use the matching host's OpenBot directory. JSON files are **reference manifests**,
not native imports. In OpenBot, match profiles by name and set the listed provider,
model and effort only if available. Copy each role's AGENTS.md into its corresponding
local workspace, not into a directory named after the display name. Copy Shared files
to ~/OpenBot/Shared/. Project-01 through Project-16 are anonymous roles. Bind only
authorized boards and repository paths in a private copy of owners.md. No binding,
no work. Apply channel members, lead, isolation and instructions in channel settings.
Follow layout.json for ordered folders and pins (# means channel). Archived channels,
personal profile descriptions, local identifiers, routines and grants are excluded.

## Optional host integration

- Mac: the plist belongs in ~/Library/LaunchAgents/ for Aqua login with the listed
  apps installed. Linux: the user unit belongs in ~/.config/systemd/user/; point
  ~/.local/share/openbot/openbot at the verified desktop executable. It starts with
  a graphical session, not on a headless boot. Enable login items only by choice.
- Mac: use the matching [fleet and worker pair](../pi-config/extras/bin/).
  Configure a verified SSH alias `factory-worker` with strict host key checking in
  your private SSH config. Set `WORKER_HOST=factory-worker` for ordinary worker jobs.
  macos/fleet/mode records the user-selected mode, not an instruction to switch it.
  The two diagnostic scripts explicitly use that alias, not the older worker default.
- Copy the commands in macos/bin to ~/.local/bin/ and Ursa's scripts/factory-check into the Mac Ursa
  workspace (keep executable). Put the expected Linux short hostname on one line in
  ~/.config/megai-factory/worker-name. For factory-status set FACTORY_WORKER_ENV to
  the linked T3 environment ID. The remote check requires Kiri for status and Linux
  with Node, tar, timeout and sha256sum for the pinned test.
- Only if the user has enabled **Ursa → Permissions → Local scripts**, set
  FACTORY_URSA_ID to the local agent ID and run factory-e2e once. It sends a real
  OpenBot task with a one-time request ID. Never run concurrent checks for the same workspace. No consent
  changes, direct fallback or automatic retry.

Offline checks from the repo root: `python3 -B fleet-config/tests/factory.py`,
`python3 -B fleet-config/tests/config.py`,
`bash fleet-config/tests/checkpoint.sh` and `bash fleet-config/tests/worker.sh` (full
clone on Mac). None sends a task to a live agent.
