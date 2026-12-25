# Local Pi Antigravity ACP integration

This loads the pinned npm release `pi-agy-acp@0.2.0` unchanged through the installed official `agy` binary. The npm tarball SHA-512 was verified before installation. Pi default provider, model and thinking settings are unchanged. Select `antigravity-acp/*` explicitly in `/model`. The other `antigravity/*` IDs still use the legacy transport and may return 429.

Pi executes tools through its own permission pipeline. The adapter puts Pi's dynamic system instructions in the opening ACP prompt under a static system directive, not in the provider system field. This is a different prompt hierarchy and is not a substitute for enforced permissions.

Each Pi extension lifetime gets a private temporary ACP home. The home explicitly disables AI Credits. It is removed on clean Pi shutdown; abnormal termination may leave its private temporary directory behind. `catalog.json` is the initial account-observed model list without account metadata; ACP discovers and validates live models per process. The initial catalog can become stale as account availability changes.

Rollback: remove this package's `index.ts` path from `~/.pi/agent/settings.json` `extensions`, then restart Pi. Leave other settings untouched.
