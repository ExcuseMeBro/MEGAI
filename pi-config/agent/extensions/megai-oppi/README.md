# MEGAI Oppi

Adaptation of [Hugging Face Oppi](https://github.com/huggingface/oppi) for Pi 1.10.
Auto-loaded from `~/.pi/agent/extensions/megai-oppi/` on Mac and worker.
No package install, new tool, forced prompt, provider change or separate shell.
Keep MEGAI lean prompt, native schemas, permissions, guards, cancellation and process cleanup.

- For direct assistant calls translate common aliases (e.g. `cmd`, `file_path`,
  `old_string`) before native validation. Never infer a target from competing aliases.
  Codemode scripts should use canonical parameters.
- Bash defaults to the MEGAI 600 s deadline. Explicit timeouts remain Pi's to validate.
  Native Pi owns the process group and any full log. For saved, truncated logs show
  up to ~12k characters split between the start and end, with path and nonzero exit.
  Collapse monotonic progress redraws and show elapsed time from 30 s when space permits.
- Label image reads with a quoted basename, including the structured image note.
  Show bounded replacement excerpts on successful edits and UTF-8 byte and line
  counts on writes. Nested scripts keep native text/structured results except the label.

Test: `node --test index.test.mjs`. Reload extensions or start a fresh Pi session
after installing. Set `MEGAI_OPPI=0` before launching Pi to disable all hooks,
or `MEGAI_IMAGE_LABEL=0` to disable only labels. Replaces the Mac-only
`megai-image-label` extension; do not install both.

## Benchmark

The long-log test used less time and fewer tokens on both hosts. The short
summary passed through unchanged; its timings moved in opposite directions.

| Host | Output | Mean tokens off → on | Mean seconds off → on |
| --- | --- | ---: | ---: |
| Mac | Long | 26,832.5 → 17,003 | 8.73 → 6.78 |
| Linux worker | Long | 26,375 → 16,551.5 | 9.07 → 7.62 |
| Mac | Short | 13,918 → 13,918 | 6.47 → 5.80 |
| Linux worker | Short | 13,488 → 13,488 | 5.83 → 7.84 |

**Workload.** Pi 1.10.0, `openai-codex/gpt-6.3-astra`, one fresh process per run
with `--no-session --no-mcp --tools bash`. The model had to run `sh report.sh`
once and report the last TAP summary as `PASS=137 FAIL=0`. The script replayed
either two copies of the same anonymized test log (55,648 bytes total) or only
the 111-byte summary. It did not rerun the tests. The long result shown to
the model fell from about 50,000 to 12,000 characters.

**Method.** Each pair compares `MEGAI_OPPI=0` and `MEGAI_OPPI=1` on the same
host and input. Of 20 runs, 18 returned the expected answer. Two pairs were
excluded because the command guard blocked one run in each (one off, one on).
All 16 matched runs were correct. Each table row averages two pairs.
[Raw measurements](../../../../benchmark/oppi/records.csv) include excluded runs:
group by `id`, filter `used=true`, then average `tokens` and `wall` by
host, input size and `on`. The combined results use unrounded means.

**Limits.** Tokens sum provider `totalTokens` across both responses, including
cache reads. Wall time includes startup and network latency. This small sample
does not measure billing, general coding speed, or the cost of reopening a log
to investigate an error in the omitted middle.

## Worker restore (Linux) or extension-only Mac restore

From a trusted checkout or a copy of this directory on the target host, run
`sh pi-config/agent/extensions/megai-oppi/restore.sh` (or `sh ./restore.sh` inside
the directory). Use the Pi user's account. This copies only this extension into
the default Pi home; the full snapshot installer is Mac-only. Before upgrading,
move any existing `megai-oppi` or `megai-image-label` directory outside
`extensions/` into a private backup. To roll back, move the new directory out
and restore the backup, then reload Pi. Tests also need the adjacent MEGAI
`megai-rpc-hold` and `megai-budget-guard` extensions.
