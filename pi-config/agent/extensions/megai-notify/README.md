# megai-notify

Reports the duration of every settled run in a watched session (`tui`, `rpc`) to
`~/.local/bin/megai-notify send --agent pi`. The CLI decides whether to notify
(`MEGAI_NOTIFY_MIN_SECONDS`, default 180; `MEGAI_NOTIFY=0` turns it off) and where
(desktop, Telegram when `~/.config/megai/notify.env` holds a bot token and chat id).
Print and json sessions (delegates, scripts) never notify. Source: megai#1796.
- A turn ending with a question (Codex `last-assistant-message`, Pi last reply) posts an immediate "needs you" notification, rate-limited per session (megai#1796).
