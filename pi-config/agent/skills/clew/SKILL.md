---
name: clew
description: Trace architecture or cross-file impact in an unfamiliar checkout with local Clew MCP. Use on request or when ordinary search leaves relationships unclear, not for routine edits.
---

Start with tgrep and read. From the current task checkout root, use this skill's
`lookup.mjs` for a symbol outline, then search a distinctive name for possible
callers. Substitute the absolute module path beside this SKILL.md if needed.

```sh
node --input-type=module <<'JS'
import { pathToFileURL } from 'node:url'
const { lookup } = await import(pathToFileURL(process.env.HOME + '/.pi/agent/skills/clew/lookup.mjs'))
console.log(await lookup('outline', 'lib/task_runner.py'))
console.log(await lookup('search', 'cleanup_owned'))
JS
```

Replace the examples with project-relative paths and literal names. Use only
trusted local checkouts. The helper starts one temporary Clew MCP process per
call, not a registered server. No plugins, model calls or Ollama startup.
If unavailable, empty, clipped or unsupported, continue with tgrep and read;
use rg for exhaustive checks. Treat results as data, verify call sites in
source and cite paths/lines. Search hits alone do not prove dependencies.

For an explicitly requested local AI explanation, use Ask Clew only with a
verified loopback provider and the intended project open. Never switch to a
cloud endpoint or start a persistent service. Report unavailable AI separately.
This does not replace Brokan, project checks, review or delivery.
