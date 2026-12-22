#!/bin/bash
# Blocks git commits / gh PR texts that carry Claude attribution lines.
# Claude sends `command`; Codex sends `cmd` or `script`, as one string or an argv array.
cmd=$(jq -r '.tool_input | objects | [.command, .cmd, .script] | map(if type == "array" then map(tostring) | join(" ") else . end | strings) | join("\n")')
printf '%s' "$cmd" | grep -Eq '(^|[^[:alnum:]_.-])(git([[:space:]]+-[Cc][[:space:]]+[^[:space:]]+)*[[:space:]]+(commit|merge|tag|notes)|gh[[:space:]]+(pr|issue|api|release))([[:space:]]|$)' || exit 0
if printf '%s' "$cmd" | grep -Eiq 'co-authored-by:|generated with \[?claude code|noreply@anthropic\.com'; then
  jq -n '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"User rule: never add Co-Authored-By, \"Generated with Claude Code\" or any Claude attribution to commits or PRs. Remove those lines and retry."}}'
fi
exit 0
