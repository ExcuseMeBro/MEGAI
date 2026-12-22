---
name: pi-workflow
description: Git dev delivery and Brokan handoff for project changes. Skip for questions and non-Git runtime edits.
---

# Project work

Use the shared AGENTS.md flow once. Do not duplicate tracking, verification or reviews here.

- Named task or project binding: follow `~/.pi/agent/rules/brokan.md`. Otherwise deliver without a task.
  Never sync with Plane. For broad discovery only, see [context-economy.md](context-economy.md).
- Before Git work, follow `~/.pi/agent/rules/delivery.md` for the isolated task worktree,
  dev sync, conflict handling, push, ancestry check and cleanup. Never discard uncommitted work.
- Verify the final candidate against project requirements. Keep required guards and frozen
  contracts; use the security and review triggers in AGENTS.md, not change complexity.
- After verified delivery, clean up task resources before removing the worktree.
  Record SHA, push and cleanup in the same task if present; hand off as `review`, never `done`.
  Main promotion and publishing need explicit approval and verified inclusion of delivered SHAs.

## Gotchas

Real agent mistakes only. When you make or see one this skill should have prevented, add one line here with its
source task (no source, no line), and delete a line once the skill or tool rules it out.

- Run `megai-task-resources cleanup` (preview, then `--apply`) BEFORE `git worktree remove`: after the worktree is gone it refuses and cannot check anything (spm#747).
- Cleanup works only for `task/*` branches; on a release or other branch it refuses. Report it, do not work around it (adam#1219).
- `Refused: Command failed (N): docker --host` only means one docker command failed: look at what is already removed before retrying (1mart#1346: the container was gone, the message looked like a refusal).
