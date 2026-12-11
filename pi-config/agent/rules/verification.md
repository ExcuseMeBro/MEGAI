# Verification details

Read before adding a `CHECKS.md` line and before running `megai-change-review`.

## CHECKS.md

When the user or a reviewer catches a mistake a check could have caught, add one line
`- <observable pass/fail check> (source: <task id>)`; keep the file under 40 lines. Never
edit or delete a line to make work pass; that needs the user's OK and a
`Checks-Change: <reason>` commit trailer.

## Independent checker

- Run `megai-change-review` once on the final candidate with `--fail-on critical` only
  inside the risk list in AGENTS.md or over ~400 changed non-test lines. Use the
  inherited model; no automatic fallback or second model.
- Verify each critical/high finding in code: if it holds, test first, then fix; if not,
  record one line of evidence.
- Only a confirmed critical or a FAIL check blocks delivery. Re-review at most once, and
  only after fixing a critical or a FAIL check; never rerun to chase a better verdict.
- A timeout, exit 2/4 or a malformed report is not a blocker and is not retried: write
  `review: unavailable (<reason>)` under NOT CHECKED and deliver on your own diff review.
