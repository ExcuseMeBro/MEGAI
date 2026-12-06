# Brokan task handling

Read before creating, reusing or updating a Brokan task (the first status change of a
session) and before formal acceptance.

- Reuse the selected task for refinements; check the project for duplicates before
  creating one. Reuse one Brokan task identity across repositories; never git-init a
  coordination folder.
- Set `doing` before edits; put scope, short plan and acceptance criteria (observable
  pass/fail lines) in the description; show the task id.
- Preserve unrelated fields. Comment at meaningful boundaries only (start, blocker,
  delivery), not per tool. Never blindly retry an uncertain Brokan write: read first.
- Plane's MCP server stays absent; old Plane IDs/contracts are read-only history. New
  formal acceptance uses a frozen Brokan schema-4 contract.
- Git delivery is verified locally AND remotely before `review`. Runtime-only work needs
  actual configuration verification and stays in `review` until the user decides.
- Git Done requires approved main promotion and every delivered commit in remote main in
  every affected repository; `done` is set by the user.
- A pending gate (busy slot, failed preflight, blocked host) is recorded exactly in Brokan
  and the task does not move to `review`.
- The delivery note lists each criterion as `PASS <criterion> — <evidence>` (command and
  result, full SHA, log path), then `NOT CHECKED: <what and why>` or `NOT CHECKED: none`,
  and `KEY ASSUMPTIONS:` when any exist.
