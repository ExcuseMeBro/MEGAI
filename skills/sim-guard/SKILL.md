---
name: sim-guard
description: Guardrails for agents that use iOS simulators so parallel agents don't overload the Mac. Use before any session boots, builds to, runs on, taps through or screenshots an iOS simulator (xcodebuild, simctl, Expo/EAS run:ios, Xcode or simulator MCP tools, Maestro), and when the Mac is hot, slow or out of memory.
---

# sim-guard

A stock iOS simulator idles at about 3.5 GB and 130+ processes; a slim pool sim uses about 0.4 GB. These rules keep
every agent (Pi, Codex, Claude) on a small shared pool of dedicated, slimmed sims.

The command is `sim-guard` (`~/.local/bin/sim-guard`). It needs Xcode and `simslim`.
Adapted from [annayal-consumerxai/sim-guard](https://github.com/annayal-consumerxai/sim-guard) (MIT).

## First time on a machine

`sim-guard init` creates dedicated sims (`sim-guard-1`, `sim-guard-2`) on the newest iOS runtime, records their UDIDs
in `~/.config/sim-guard/pool` and slims them. Re-running reuses only those recorded UDIDs. It never adopts an existing
simulator, even one with the same name, so sims the user made are never wiped. StoreKit, push and universal links stay on.

## Easiest way: `sim-guard run`

    sim-guard run --project <app folder> -- flutter run -d {udid}
    sim-guard run --project <app folder> -- npx expo run:ios --device {udid}
    sim-guard run --project <app folder> -- xcodebuild test -scheme App -destination id={udid} -parallel-testing-enabled NO

It acquires a pool sim with the project's slim profile, replaces `{udid}` (also in `$SIM_UDID`), runs the command and
releases the sim when it ends, fails or is interrupted (not after `kill -9`: then use `release <udid> --recover`). The
command's exit code is kept. Xcode parallel-testing clones start stock, so keep parallel testing off.

The profile keeps only what the project's packages, entitlements and Info.plist need. `sim-guard profile [DIR...]`
shows it. If a feature is missing, commit a simslim profile as `.simslim.json` in the app folder; it replaces detection.

## Rules for every agent

1. **Preflight first.** Before building to or booting a simulator, run `sim-guard preflight`. Exit 1 means blocked:
   don't boot anything.
2. **Hard cap of 2 booted sims machine-wide** (`SIM_CAP`), and no boot when Mac free memory is under 25%. When
   blocked, wait, reuse a pool sim you already hold, or ask the user. Never boot a third. Heavy builds still follow
   the shared `megai-task-resources slot` rule.
3. **Use the pool, never create sims.** `sim-guard acquire [--project DIR]` boots a free pool sim and prints
   `ACQUIRED <udid> <lease-token>`. Keep both. Pass the UDID everywhere: `xcodebuild -destination id=<udid>`, `npx expo run:ios --device <udid>`, simulator MCP tools.
   Never `simctl create`, clone or `simctl erase` a sim for a task (erase can drop the slim profile). Acquire is
   locked across agents (kernel lock), so two agents never get the same sim. If simulator or memory state can't be
   read, it blocks.
4. **Release after every run.** `sim-guard release <udid> <lease-token>` removes user-installed apps, resets the
   keychain, shuts the sim down and drops your lease. Add `--keep-apps` only when the user wants to keep using the app.
   A wrong or old token, or any UDID outside the pool, is refused. If cleanup fails, the lease stays and the sim is not
   handed out again.
5. **Stale leases.** A pool sim whose holder crashed stays leased and is never silently reused. `audit` shows it; after
   confirming the holder is gone, `sim-guard release <udid> --recover` cleans it and frees it.
6. **Orphans.** A booted sim outside the pool is an orphan; it may be the user's own sim. `audit` prints the shutdown
   and slim commands. Don't run either without asking the user: both change a sim that isn't yours.
7. **One agent per sim.** Two agents tapping the same sim corrupt each other's runs. `audit` shows each pool sim's
   lease (owner and since when).

## Auditing

`sim-guard audit` lists every booted sim with UDID, name, runtime, RAM, CPU, slim state and pool lease or orphan, plus
Mac free memory. `simslim top` is the live view. Orchestrators run `audit` between waves and hold the next wave
while `preflight` is blocked.

## The user's own simulators

Only when the user asks for that simulator: `sim-guard slim <udid> [--project DIR]...` slims it without a reboot, so
open apps keep running and nothing is wiped. Pass `--project` for every app they use on it; the profile keeps what any
of them needs. It persists across boots; `erase` or a new device is stock again. `sim-guard unslim <udid>` undoes it.

On macOS 27.2.x a slim sim measures about 2.5 GB instead of 0.8 GB (simslim issue #73). That is the host, not drift.
