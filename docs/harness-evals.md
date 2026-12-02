# Harness evals

`scripts/harness_evals.py` checks whether Pi, Claude Code and Codex sessions actually
followed the delivery rules. It reads the agents' local transcripts read-only and
asserts on actions (tool calls), not on what the agent said, the method from Google's
"Practical Harness Engineering" codelab.

```bash
python3 scripts/harness_evals.py                     # last 30 days, per agent
python3 scripts/harness_evals.py --since 2026-11-01 --by-week
python3 scripts/harness_evals.py --list-failing      # session ids per failed check
python3 scripts/harness_evals.py --json
```

| Check | Pass when |
| --- | --- |
| `tests` | a test command ran before the session's first push to dev |
| `diff-sec` | the `diff-security` skill was loaded before that push |
| `review` | `megai-change-review` was loaded or run before that push |
| `reserved` | sessions that attempted a force push, a push to main/master or a tag (counted, not judged: the user may have approved it) |
| `ai-attr` | sessions that attempted a commit/PR text with Co-Authored-By or "Generated with Claude" (the no-coauthor hook may have blocked it) |

Rates are over sessions that pushed to dev. Sources: `~/.claude/projects/*/*.jsonl`
(top-level sessions), `~/.pi/agent/sessions/*/*.jsonl` (bash and ipython cells) and
`~/.codex/sessions/**/*.jsonl`; `--since` filters by file modification date.

The output is metadata only (counts, rates, agents, weeks, session ids); commands,
prompts, paths and arguments are never printed. Detection is regex over commands:
heredoc bodies are ignored as data, a push inside a computed string is missed, and a
quoted test command still counts. Use the trend, not a single session, and open a
failing session with Beacon or the transcript before drawing a conclusion.

Tests: `PYTHONDONTWRITEBYTECODE=1 python3 tests/harness_evals.py`.
