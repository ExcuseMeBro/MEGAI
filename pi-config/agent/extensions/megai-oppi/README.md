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

## Worker restore (Linux) or extension-only Mac restore

From a trusted checkout or a copy of this directory on the target host, run
`sh pi-config/agent/extensions/megai-oppi/restore.sh` (or `sh ./restore.sh` inside
the directory). Use the Pi user's account. This copies only this extension into
the default Pi home; the full snapshot installer is Mac-only. Before upgrading,
move any existing `megai-oppi` or `megai-image-label` directory outside
`extensions/` into a private backup. To roll back, move the new directory out
and restore the backup, then reload Pi. Tests also need the adjacent MEGAI
`megai-rpc-hold` and `megai-budget-guard` extensions.
