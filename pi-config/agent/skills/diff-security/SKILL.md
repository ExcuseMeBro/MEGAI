---
name: diff-security
description: Review the full diff once for dependency additions/upgrades, auth, permissions, secrets/crypto or untrusted-input parsing. Otherwise use normal self-review.
---

# Diff security review

Review the complete changed-code diff once, after tests pass and before delivery.
Read-only; no artifacts. Report "security: <n> findings fixed / none / unverified: X".

## 0. Project security context

Find `SECURITY_CONTEXT.md` files (root, or the zone folder of a changed file) on the base branch and at head,
including ones this diff deletes (`git ls-tree -r --name-only <base>` and `HEAD`), and read the base ones first. Check the diff
against its trust boundaries, blessed primitives and Stop-and-Flag rules; a violated Stop-and-Flag rule is a blocking
finding unless the user confirmed it. Judge against the version on the base branch (`git show <base>:SECURITY_CONTEXT.md`):
if this diff also edits or deletes rules, report that as a policy change; it never waives the old rule for code in the
same diff. If boundary code changed, note "SECURITY_CONTEXT.md may need sync".

## 0b. Pattern scan

Run `node ~/.pi/agent/skills/safe-anything/triage.mjs <task-worktree> --base <base>`. It scans offline through the
pinned-binary guard and parses the complete report locally; exit 3 or a missing script means say "scan: unavailable",
never "clean". Never open a file it lists under SECRET or marks unverified. Open the other findings at their line and
classify each real or false positive in one line; real ones go through section 3. A clean scan is not proof of safety.

## 1. Classify the diff (10 seconds)

High-risk if it adds or changes any of: authentication, sessions, tokens, password or
key handling, authorization/role/permission/tenant checks, money movement or balance
math, crypto, deserialization or parsing of untrusted input, shell/SQL/template/eval
construction, file paths or uploads, outbound requests to user-supplied URLs (SSRF),
CORS/CSP/cookie flags, dependency additions, CI/release scripts.

- High-risk: also read the guidance part of `security-audit/SKILL.md`, always, also when you already know the fix:
  `awk '/^## /{p=($0~/^## (Operating modes|Universal execution safety|Core principles)$/)} p' ~/.pi/agent/skills/security-audit/SKILL.md`
  (no shell, or empty output: read the whole file), and the one companion file for the touched area from the same
  folder (e.g. WEB-PROTOCOL-AND-AUTH.md, DATA-ISOLATION-AND-LIFECYCLE.md, SUPPLY-CHAIN-AND-RELEASE.md). Never the full audit.
- Otherwise: this checklist is the whole review.

## 2. Checklist (only lines the diff touches)

- Input: every new external input (request field, header, query, file, env, message)
  is validated for type/size/range at the boundary; no trust in client-sent ids,
  prices, roles, tenant or owner.
- Authz: each new/changed endpoint or action checks the caller may act on THIS
  resource (owner/tenant/role) server-side, including list/export/bulk variants.
- Injection: queries parameterized; no string-built shell, SQL, HTML, regex from input;
  output escaped for its context.
- Secrets: none in code, logs, errors, tests or commits; errors do not leak internals.
- Money/state: amounts use exact types; balance changes are atomic (transaction/lock)
  and idempotent on retry; audit trail written where the domain expects one.
- Files/URLs: paths normalized and confined; uploads type/size-limited; fetch targets
  allowlisted.
- Dependencies: new packages are necessary, pinned, and from the expected source. For every added or
  upgraded package (lockfile or manifest) call the `securitycontext` MCP once with the exact
  package and version (`get_security_context`, or `search_security_context` for a batch): a known
  critical/high advisory or KEV/public exploit on that version is a blocking finding unless a fixed version
  is used; unavailable means "deps: unverified", never "clean". No call when no dependency changed.
  The lookup must not slow delivery: no `create_security_context` scans, no retries; a missing,
  failed or slow (>20 s) answer is recorded as "deps: unverified" and work continues.

## 3. Act

A finding needs a concrete path: lower-trust actor → input → missing control →
affected resource/result. Fix it at the last trusted decision point, add a regression
test, rerun affected tests. Missing best practice without a reachable path is a note,
not a blocker. Unresolvable facts (deployment, proxy, provider settings) are reported
as unverified, not guessed.
