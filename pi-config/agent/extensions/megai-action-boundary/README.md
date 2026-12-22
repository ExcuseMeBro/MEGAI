# MEGAI Pi action boundary

`index.ts` is a Pi `tool_call` approval hook, **not** an OS sandbox, shell parser,
network firewall, or permission system for another process. A user-facing local
confirmation is required for recognized risky model tool calls. Non-interactive
sessions deny those calls with a reason the model can see; a UI error also denies.
It does not retry a failed tool automatically.

STANDING APPROVAL (matches AGENTS.md "Autonomous dev delivery") — these run without a
prompt, also inside multi-line scripts, loops and `cd X && … 2>&1 | tail` chains:
- non-force pushes of any branch except main/master/prod/production/release*/gh-pages or a
  version-like name, in any common shape: `git -C "$repo" [-c k=v] push [-u|-q] origin
  "$sha":refs/heads/dev`, `HEAD:`/`<sha>:`/`$(git rev-parse X):`, `VAR=1 git push …`,
  with `> log`/`| tee log` output. A `$ref` target, `+refspec`, `--force*`, `--tags`,
  `--all`/`--mirror` or a protected target still prompts;
- deleting one or many non-protected branches locally (`git branch -D a b c`) or on the
  remote (`git push origin --delete a b`); one protected name keeps the prompt;
- `git worktree remove [--force] <path>`, `git clean -fd <build-subdir>`, `git clean -fdX`;
- `rm -rf` of temp dirs, variables (`"$scratch"`, `${tmp}/out`), relative build output and
  deep absolute paths; root, home, `~/X`, `~/X/Y` (a whole project), `..`, `*`, `.git`, `$(…)` and `"$x"/*` still prompt;
- `kill [-TERM|-9|-USR2…] <PID>|"$pid"|$!|-<PGID>|"$(< pidfile)"`, `kill -0` checks and
  `launchctl bootout gui/$(id -u)/<label>` (one job). `pkill`/`killall` and a whole
  launchd domain stay blocked;
- `sudo` and process stops inside a remote `ssh host '…'` command or an
  `ssh host 'bash -s' <<SH` script (server work); remote steps are still checked one by
  one, so `ssh host 'rm -rf /'` or a remote main push still prompts.
- a plain push to main/master/prod/release* (and `megai-deliver --main`) that the user's
  latest own message asks for (megai#2491): an action word (push, merge, chiqar, yubor,
  deploy, "release qil", "mainga merge qil") plus the branch or a release word
  (release/reliz/deploy/promote, prod/prodga). Claude reads the latest genuine user turn from the hook's
  `transcript_path` (tool results, meta, sidechain and subagent calls never count; an
  image-only turn means no request); Pi reads its session branch (never in an acp delegate
  child); Codex reads nothing and still denies. Only a bare `git push <remote> <refspec>…`
  or `megai-deliver … --main` qualifies (no quotes, variables, pipes, sudo). A negated
  request ("don't", "avoid", "not main", "qilma", "emas"), a question, another branch named
  (dev, staging), anything from a code fence or pasted/attached block on, system reminders,
  a message over 20k chars, a brace anywhere in the command, `tag <name>`, force, `--tags`/`--all`/`--mirror`, gh-pages or a
  version target, tag creation and protected deletes keep the prompt. It is a wording
  heuristic that fails toward asking.
- a plain `gh pr merge` (no `--admin`) when that same message has a merge word and names main, also
  in the "dev -> main PR" wording, and a production deploy when it says deploy or names prod. "Deploy it"
  or "release qil" alone never lets a merge through, and "push the release branch" allows no deploy. A
  message that names a PR (`PR 12`, `#12`, `12-pr`, a link) covers that PR in that repository only, so the
  command must name the same number (`megai#12` is a board card). Infrastructure
  destruction (`terraform destroy` and the like) never passes on message text.
Quoted text is data: `rg 'git push|kill'`, commit messages and `echo "…"` never prompt.
Code passed as a string (`bash -c '…'`, `sh -c`, `eval`, `trap`, `$(…)`, backticks) is
extracted and checked. Heredoc bodies fed to python/node/psql/cat/… are not parsed as
shell; shell heredocs are. `git reset --hard`, a worktree-wide `git clean -fd/-fdx`,
creating tags, local `sudo` and remote-script piping still need a prompt.

Commands that ask since megai#2591 (Codex denies them):

| Category | Asks | Stays silent |
| --- | --- | --- |
| `publish` | `gh pr merge`, `gh release` writes, `npm`/`pnpm`/`yarn`/`bun`/`cargo`/`uv publish` | `gh pr create`, `gh pr view` |
| `deploy` | production deploy CLIs, deploy workflows started with `gh workflow run` | builds and previews; a deploy whose environment option, project, app or service name says dev, staging, preview or test (an image path never counts) |
| `destructive-data` | `gh repo delete`/`archive`/`rename`, `terraform`/`kubectl`/`helm` destruction, unfiltered Docker prune, volume removal over ssh, destructive SQL over ssh or naming prod | volumes of a local task stack, build cache prune with a keep-storage bound |
| `destructive-file` | `git checkout -- .`, `git restore .`, `git stash clear`, deleting a protected branch ref | `rm -rf ./src`, `git stash drop` |
| `guard-bypass` | pointing `core.hooksPath` at nothing; changing or removing `hook.megai-ci.*` in the Git config | reading either key |

Replayed on 92,216 distinct commands from 14 days of real sessions: 42 ask that did not
before (29 publish, 8 destructive-file, 4 destructive-data, 1 guard-bypass), none became looser.

Other recognized categories: recursive destructive file and Git cleanup, push/tag/release,
remote script piping, privilege escalation, secret upload (`secret-exfil`: a network
tool such as curl/wget/nc/scp/rsync in the same step as `.env*`, `id_rsa`/`id_ed25519`,
`*.pem`/`*.key` or another `~/.ssh/` private file; `.env.example`-style templates, `.pub`
keys and an ssh `-i <key>` identity do not count), and Brokan task/project deletion.

Claude Code and Codex use the same `classify()` through
`scripts/agent-hooks/action-boundary.mjs` (installed by `megai-agent-sync`, see
`docs/agent-sync.md`): Claude gets `ask`, Codex (no `ask` support) gets `deny`.
Broad process stop (`pkill`, `killall`, `launchctl`/`systemctl` stop) is blocked; stopping
one blocking process by exact numeric PID (`kill <PID>`) is allowed without a prompt.
A direct `lockf` on a heavy-job slot lock (`~/.pi/agent/.mac-heavy-test.lock`, slot N `~/.pi/agent/.mac-heavy-test.N.lock`) is
blocked too (megai#1731): it takes slot 1 outside the slot helper and fails while another
session holds it. The reason points to `megai-task-resources slot -t 3600 -- CMD`. The same
lock inside a remote `ssh host '…'` command is the remote host's business and passes.
UI confirmation displays the bounded exact
shell command or Brokan target **locally**, never writes it to telemetry. If it
cannot display the subject safely it denies. Ordinary calls and unknown names
remain unaffected to preserve existing coding, web, image, memory and task tools.
This is an *advisory* layer: shell indirection, aliases, files/scripts invoked by
name, direct extension `pi.exec`, other processes, user `!` commands, MCP bridge
internals, and a tool whose name/hints are misleading can bypass its classifier.
Use host permissions/containers and CI/remote branch protections for hard walls.

Tool receipts are JSONL in `~/.megai/private/pi-tool-traces/` (directory 0700,
files 0600), with only timestamp, fixed action/category, bounded safe tool label,
boolean error, and duration. No prompt, arguments, command, output, path, session
ID or token is written. A risky call is denied if the private trace cannot be
written; a completed call cannot be retroactively denied. No raw trace should be
uploaded or attached to a public issue. The extension does not auto-select a
model, loop on failures, impose a spend budget, or silently change Pi settings.

Install only after source-current tests and acceptance: privately back up any
existing target; copy the *whole* `megai-action-boundary/` directory under
`~/.pi/agent/extensions/` and verify a fresh isolated Pi process loads it. Never
run the legacy full `pi-defaults/install.py` simply to install this extension: it
can replace newer packages/settings. Existing Pi sessions require an explicit
user reload to see new extensions; never restart or terminate them for installation.
