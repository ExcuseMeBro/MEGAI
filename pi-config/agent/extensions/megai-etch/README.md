# megai-etch

Pi adapter for [Etch](https://github.com/francogalfre/etch) 0.1.1, the default automatic memory.
It records prompts, `bash`/`edit`/`write` results and answers, and adds the project's memory
to the system prompt at session start. Active only when `~/.etch/bin/etch` (or `ETCH_BINARY`)
exists. A hook gets 5 s and a handler waits at most 6 s. Test: `tests/pi-etch-extension.test.mjs`.

Claude Code and Codex use Etch's own hooks (`etch init`). Etch memory is per project, so
Engram stays for explicit saves and cross-project recall (`rules/memory.md`).

Remove: delete this folder and run `etch uninstall`.
