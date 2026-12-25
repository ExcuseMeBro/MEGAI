# Broker tasks (Brokan)

Read before the first status change of a session and before formal acceptance.

- Reuse the task the user selected for refinements; check the project for duplicates before
  creating one. One Brokan task identity across repositories; never git-init a coordination
  folder.
- Set `doing` before edits. The description carries scope, a short plan and observable
  pass/fail acceptance lines; show the task id.
- Preserve unrelated fields. Comment at meaningful boundaries only (start, blocker,
  delivery), not per tool. Never blindly retry an uncertain write: read first.
- Plane stays absent; old Plane IDs are read-only history. Frozen schema-4 acceptance
  contracts only on explicit request.
- Git delivery is verified locally AND remotely before `review`; runtime-only work needs
  the actual configuration verified and stays in `review` until the user decides.
- `done` requires approved main promotion and every delivered commit in remote main; the
  user sets `done`.
- A pending gate (busy slot, failed preflight, blocked host) is recorded exactly and the
  task does not move to `review`.
- The delivery note lists each criterion as `PASS <criterion> — <evidence>` (command and
  result, full SHA, log path), then `NOT CHECKED: <what and why>` or `NOT CHECKED: none`,
  and `KEY ASSUMPTIONS:` when any exist.
