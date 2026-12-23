import { randomUUID } from 'node:crypto';
import { constants as fsFlags, mkdirSync, lstatSync, openSync, writeSync, closeSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { isAbsolute, join, normalize } from 'node:path';

// A visible, best-effort Pi tool-call approval boundary, NOT an OS sandbox or a
// shell interpreter. Keep classifications conservative and report uncovered paths.
// Dangerous patterns run on a quote-masked segment: text inside quotes ('git push' in an
// rg pattern or a commit message) is data, not a command. Shell code passed as a string
// (`bash -c '…'`, `eval`, `trap`, `ssh host '…'`) is extracted and classified on its own.
const AT_COMMAND = String.raw`(?:^|[|(\x60]\s*|\b(?:xargs|sudo|exec|nohup|env|command|builtin|timeout(?:\s+-\S+)*\s+\S+)\s+(?:-\S+\s+)*)`;
const GIT_CMD = String.raw`\bgit\s+(?:-[Cc]\s+\S+\s+)*`;
const DANGEROUS_SHELL = [
  ['session-stop', new RegExp(String.raw`${AT_COMMAND}(?:killall|pkill|kill(?!\s+-0\b))(?![\w-])|\b(?:launchctl\s+(?:stop|remove|bootout|kill)|systemctl\s+(?:stop|restart|kill))\b`, 'i')],
  ['destructive-file', new RegExp(String.raw`${GIT_CMD}(?:reset\s+--hard|clean\s+-[\w]*f[\w]*)\b`, 'i')],
  // Case-sensitive: `git branch -d` (merged-only delete) is the normal cleanup step.
  ['destructive-file', new RegExp(String.raw`${GIT_CMD}branch\s+(?:-D|--delete\s+--force|-d\s+--force|--force\s+-d|-df|-fd)\b`)],
  // Listing tags (`git tag`, `git tag -l`) is read-only; creating/deleting one is reserved.
  ['publish', new RegExp(String.raw`${GIT_CMD}push\b|${GIT_CMD}tag\s+(?!-l\b|--list\b|-n\d*\b|--contains\b|--points-at\b|--merged\b|--no-merged\b|-v\b|--verify\b|--sort\b|--column\b)[^\s|)&;]|\b(?:npm\s+publish|eas\s+(?:deploy|submit|update)|docker\s+push)\b`, 'i')],
  ['remote-script', /\b(?:curl|wget)\b[^\n;]{0,500}\|\s*(?:sh|bash|zsh)\b/i],
  ['privilege', /(?:^|[\s;&|(])(?:sudo(?=\s)|chmod\s+-R\s+777\b)/i],
];
const BROKAN_DESTRUCTIVE = /^mcp__brokan__(?:delete_task|delete_project)$/;

// STANDING APPROVAL (see AGENTS.md "Autonomous dev delivery"): these shapes run without
// a prompt. Force flags, tags, --all/--mirror and protected branches still need one.
const GIT = String.raw`git (?:-C (?:"[^"\x60]+"|[^\s;&|\x60'"]+) )?`;
const NAME = String.raw`(?!-)[\w.\/-]+`;
const REMOTE = String.raw`(?!-)[\w.-]+`;
const VAR = String.raw`"?\$\{?\w+\}?"?`;
const REV_PARSE = String.raw`"?\$\(git (?:-C [^\s()]+ )?rev-parse(?: --verify)? [\w.\/^~@{}-]+\)"?`;
const PUSH_PROTECTED = /^(?:main|master|prod|production|release(?:[\/-].*)?|gh-pages|v?\d+(?:\.\d+)+.*)$/;
const DELETE_PROTECTED = /^(?:main|master|dev|develop|staging|prod|production|release(?:[\/-].*)?|pi|for-ustama|validationsdk|gh-pages)$/;
// `git [-C dir] [-c k=v] push [-u|-q] <remote> <refspec>…`: approved when every refspec
// targets a literal, unprotected branch. Force (`+src:dst`, --force*), --tags/--all/
// --mirror, a ref held in a variable (`$sha:$ref`) or a protected target still prompt.
const PUSH_OK_FLAGS = new Set(['-u', '--set-upstream', '-q', '--quiet', '--porcelain', '-v', '--verbose', '--progress', '--no-progress', '--atomic']);
const SOURCE = /^(?:HEAD|@|[a-f0-9]{7,40}|[\w.\/-]+|\$\{?\w+\}?|\$\(git (?:-C \S+ )?rev-parse(?: --verify)? [\w.\/^~@{}-]+\))$/;
function words(text) { return text.match(/(?:\$\([^()]*\)|[^\s"']+|"[^"]*"|'[^']*')+/g) || []; }
function pushTargets(raw) {
  const w = words(raw); let i = 0;
  if (w[i++] !== 'git') return null;
  for (; w[i] === '-C' || w[i] === '-c'; i += 2) {
    // A push that swaps the hooks path skips the pre-push gate (megai#2591).
    if (w[i] === '-c' && /^(?:core\.hookspath|hook\.megai-ci)\b/i.test(bare(w[i + 1] ?? ''))) return null;
  }
  if (w[i++] !== 'push') return null;
  while (PUSH_OK_FLAGS.has(w[i])) i += 1;
  const remote = w[i++];
  if (!remote || remote.startsWith('-') || i >= w.length) return null;
  const targets = [];
  for (const spec of w.slice(i).map(unquote)) {
    if (spec.startsWith('-') || spec.startsWith('+') || spec === 'tag') return null;
    const colon = spec.indexOf(':');
    const src = colon < 0 ? spec : spec.slice(0, colon);
    const dst = (colon < 0 ? spec : spec.slice(colon + 1)).replace(/^refs\/heads\//, '');
    if (!SOURCE.test(src) || !new RegExp(`^${NAME}$`).test(dst) || dst.startsWith('refs/')) return null;
    targets.push(dst);
  }
  return targets;
}
const REF = String.raw`(?:refs\/heads\/)?(?:${NAME}|${VAR})`;
const DELETE = new RegExp(`^${GIT}push (?:-q |--quiet )?${REMOTE} (?:--delete |-d |:)(${REF}(?: ${REF})*)$`);
// Every named branch must be deletable; one protected name keeps the prompt.
const allDeletable = (names) => names.trim().split(/\s+/).every(n => !DELETE_PROTECTED.test(n.replace(/^"|"$/g, '').replace(/^refs\/heads\//, '')));
const PID = String.raw`(?:-?\d{2,}|\d+|${VAR}|"?\$!"?|"?\$\((?:<\s*|cat )[^()]+\)"?)`;
const STANDING_APPROVED = [
  ['branch-push', (part) => { const t = pushTargets(part); return !!t && t.every(dst => !PUSH_PROTECTED.test(dst)); }],
  ['branch-cleanup', (part) => { const m = DELETE.exec(part); return !!m && allDeletable(m[1]); }],
  // Squash/ours-merged task branches need -D (one or many at once); protected
  // long-lived branches still prompt.
  ['branch-cleanup', (part) => { const m = new RegExp(`^${GIT}branch (?:-D|-d --force|--delete --force|-f -d|-df|-fd) (${REF}(?: ${REF})*)$`).exec(part); return !!m && allDeletable(m[1]); }],
  // `git clean` scoped to a build/output subdirectory; a bare repo-wide clean still prompts.
  ['scoped-clean', (part) => { const m = new RegExp(`^${GIT}clean -[dfqxX]+ (?:-- )?((?:[^\\s;&|\x60$/-][^\\s;&|\x60$]*\\s*)+)$`).exec(part); return !!m && !/(?:^|\s)\.\.?(?:\/|\s|$)/.test(m[1]); }],
  // `-X` removes only ignored files (build output), never untracked work.
  ['ignored-clean', (part) => new RegExp(`^${GIT}clean -[dfqX]*X[dfqX]*$`).test(part)],
  // One named launchd job (a dev daemon), not a broad stop.
  ['targeted-service-stop', (part) => { const m = /^launchctl (?:stop|bootout|remove|kill \w+) "?((?:[\w.\/{}$-]|\$\(id -u\))+)"?$/.exec(part); return !!m && !/^(?:system|(?:gui|user)\/[^/]+)\/?$/.test(m[1]); }],
  ['task-worktree-cleanup', (part) => new RegExp(`^${GIT}worktree remove (?:--force |-f )?[^\\s;&|\\x60$]+$`).test(part)],
  // One blocking process (or its own process group) by exact PID, a script's own child
  // in a variable, or a PID file. Broad name-based pkill/killall stays blocked: it would
  // stop every session, including the agent itself. `kill -0` only checks liveness.
  ['targeted-session-stop', (part) => new RegExp(`^kill (?:-(?:TERM|15|9|KILL|INT|2|HUP|1|QUIT|3|USR1|USR2|STOP|CONT) |-s (?:TERM|KILL|INT|HUP|USR1|USR2) )?${PID}(?: ${PID})*$`).test(part)],
  ['process-check', (part) => /^kill -0(?:\s|$)/.test(part)],
];
const SEVERITY = { normal: 0, approval: 1, block: 2 };

// megai#2491: a plain push to main/master/prod/release* or `megai-deliver --main` is the
// user's to approve. When the user's latest own message itself asks for it, that message is
// the approval and the call runs without a second prompt. A request needs an action word
// (push, merge, chiqar, yubor, deploy, "release qil", …) and either the target branch or a
// release word (release/reliz/deploy/promote). Only a bare `git push <remote> <refspec>…`
// or `megai-deliver … --main …` qualifies: no quotes, variables, substitutions, pipes,
// redirections or wrappers (sudo), no force/--tags/--all/--mirror, no gh-pages or version
// target, no tag creation or protected delete. A negated request ("don't push main", "dev,
// not main", "mainga push qilma", "kerak emas"), code blocks, pasted or attached text and
// system reminders keep the prompt. A wording heuristic: when in doubt it asks.
const REQUEST_TARGET = /^(?:main|master|prod|production|release(?:[\/-][\w.\/-]+)?)$/;
const RELEASE_WORD = /^(?:release|reliz|relis|deploy|promote)/;
// Strong verbs ask on their own; a light verb (qil, et) only right after a release word or
// the target ("release qil", "mainga merge qil"), so "prodda bug bor, fix qil" is no request.
const STRONG_VERB = /^(?:push|pushla|pushlab|pushlang|merge|merj|merjla|ship|chiqar|chiqaring|chiqarib|chiqaramiz|yubor|yuboring|yuborib|deliver|yetkaz|yetkazing|deploy|deployla|promote)$/;
const LIGHT_VERB = /^(?:qil|qiling|qilib|qilamiz|qilaylik|qilgin|et|eting)$/;
const UZ_SUFFIX = /^(?:|ga|ni|da|dan|gacha|ning|ka|qa|dagi)$/;
const NEGATED = /n't\b|\b(?:dont|do\s+not|never|not|no|without|except|instead|skip|avoid|stop|wait|hold\s+off|refrain|cannot)\b|(?:qil|pushla|push|chiqar|yubor|teg|birlashtir|merge|merj|jo'?nat|yukla|deploy|reliz|release|et|ot)(?:ma|mang|mangiz|masin|masdan|may|maylik|mayin)(?![\p{L}])|(?:^|[^\p{L}])(?:emas|kerakmas|shartmas|yo'q)(?![\p{L}])/iu;
const MAX_REQUEST = 20000;
// A question ("why did you push main?") or another branch named ("deploy to staging only",
// "dev, then main") is no request for this push: ask.
const OTHER_BRANCH = /^(?:dev|develop|development|staging|stage|test|testing|qa|preview|beta|canary)(?:|ga|ni|da|dan|gacha|ning|ka|qa|dagi)$/;
const BLOCK_TAGS = 'system-reminder|pasted_content|file|attachment|document|local-command-stdout|command-message|command-args';
export function requestText(text) {
  if (typeof text !== 'string' || text.length > MAX_REQUEST) return '';
  return text
    .replace(/[’ʼʻ`´]/g, (c) => c === '`' ? c : "'")
    // Everything from the first pasted/attached block or code fence on is data (nesting too).
    .replace(new RegExp(`<(?:${BLOCK_TAGS})\\b[\\s\\S]*$`), ' ')
    .replace(/```[\s\S]*$/, ' ')
    .replace(/`[^`\n]*`/g, ' ');
}
const stem = (token, base) => token.startsWith(base) && UZ_SUFFIX.test(token.slice(base.length));
export function userAsked(userText, targets) {
  const text = requestText(userText);
  if (!text.trim() || !targets.length || NEGATED.test(text) || text.includes('?')) return false;
  const tokens = text.toLowerCase().split(/[^\p{L}\p{N}.\/'-]+/u).map(t => t.replace(/^[.\/'-]+|[.\/'-]+$/g, '').replace(/'.*$/, '')).filter(Boolean);
  const wants = targets.map(target => target.toLowerCase());
  const releaseAt = (t) => (RELEASE_WORD.test(t) && UZ_SUFFIX.test(t.replace(RELEASE_WORD, '').replace(/^s$/, ''))) || /^prod(?:uction)?(?:ga)?$/.test(t);
  const targetAt = (t) => wants.some(want => stem(t, want));
  if (tokens.some(t => OTHER_BRANCH.test(t))) return false;
  const acting = tokens.some((t, i) => STRONG_VERB.test(t) || (LIGHT_VERB.test(t) && i > 0 && (releaseAt(tokens[i - 1]) || targetAt(tokens[i - 1]))));
  if (!acting) return false;
  return tokens.some(releaseAt) || wants.every(want => tokens.some(t => stem(t, want)));
}
const PLAIN_SEGMENT = /^[\w.\/:@~^{}=, -]+$/;
function requestedProtected(raw, decision, userText) {
  if (!userText || !PLAIN_SEGMENT.test(raw)) return false;
  if (decision.category === 'protected-push') {
    return /^(?:(?:~|\.)?[\w.\/-]*\/)?megai-deliver(?: (?:--[\w-]+|[\w.\/-]+))*$/.test(raw) && userAsked(userText, ['main']);
  }
  if (decision.category !== 'publish') return false;
  const targets = pushTargets(raw);
  if (!targets || !targets.length || !/^git (?:-C [\w.\/~-]+ )?push /.test(raw)) return false;
  const protectedTargets = targets.filter(dst => PUSH_PROTECTED.test(dst));
  return protectedTargets.length > 0 && protectedTargets.every(dst => REQUEST_TARGET.test(dst)) && userAsked(userText, protectedTargets);
}

// `rm -rf` is routine for temp dirs, build output and task cleanup. Prompt only when a
// target could wipe a root, home, a repository's .git or an unknown expansion.
const TEMP_ROOT = /^(?:\/tmp|\/private\/tmp|\/var\/folders|\/private\/var\/folders)\/[^/]+/;
const HOME_VAR = /^(?:~|\$HOME|\$\{HOME\})(?=\/|$)/;
function riskyRmTarget(raw) {
  const target = raw.replace(/^(['"])(.*)\1$/, '$2').replace(/["']/g, '');
  if (!target || /\$\(|\x60/.test(target)) return true;
  const parts = target.split('/').filter(Boolean);
  if (parts.some(part => part === '.git')) return true;
  if (HOME_VAR.test(target)) return parts.length < 4 || target.includes('*') && parts.length < 5;   // same depth as /Users/x/…
  if (/^\$(?:PWD|USER|TMPDIR|OLDPWD)\b|^\$\{(?:PWD|USER|TMPDIR|OLDPWD)\}/.test(target)) return true;
  if (/^\$\{?\w+\}?/.test(target)) {
    const rest = target.replace(/^\$\{?\w+\}?/, '');
    return rest !== '' && !/^\/[^*/][^*]*$/.test(rest);   // $x or ${x}/sub; never $x/ or $x/*
  }
  if (target.startsWith('/')) {
    if (TEMP_ROOT.test(target)) return false;
    return parts.length < 5 || target.includes('*') && parts.length < 6;
  }
  return /^\.\.?(?:\/|$)\*?$|^\*$|^\.\.\//.test(target);
}
// `masked` finds a real `rm` (not one inside a quoted pattern); targets are read unmasked.
function rmIsRisky(masked, unmask = (text) => text) {
  const match = /(?:^|[\s(])rm\s+(.*)$/.exec(masked);
  if (!match) return false;
  const tokens = unmask(match[1]).match(/"[^"]*"|'[^']*'|\S+/g) || [];
  const flags = tokens.filter(token => /^-/.test(token)).join(' ');
  if (!/(?:^|\s)-(?:\w*r\w*f|\w*f\w*r)\b|-r\s+-f|-f\s+-r|--recursive|-R\b/.test(flags)) return false;
  const targets = tokens.filter(token => !/^-/.test(token));
  return targets.length === 0 || targets.some(riskyRmTarget);
}

// A network tool (as a real command, not quoted text) whose step names a secret file:
// `curl -d @.env`, `curl -T ~/.ssh/id_ed25519`, `cat .env | nc host`, `scp .env host:`.
// `.env.example`-style templates, public keys, an ssh `-i <key>` identity and an
// `--exclude .env` pattern are not uploads.
const NETWORK_TOOL = /(?:^|[\s|(])(?:curl|wget|https?|nc|ncat|socat|scp|rsync|sftp)\s/;
const SECRET_FILE = /(?:^|[\s'"@=<:\/])(?:\.env(?!\.(?:example|sample|template|dist)\b)(?:\.[\w-]+)?|id_(?:rsa|ed25519|ecdsa|dsa)(?!\.pub)|[\w-]+\.(?:pem|p12|pfx|key))(?=$|[\s'";|)])|\.ssh\/(?!known_hosts|config|authorized_keys|[\w.-]*\.pub\b)[\w.-]+/;
function secretUpload(masked, unmask) {
  if (!NETWORK_TOOL.test(` ${masked}`)) return false;
  return SECRET_FILE.test(unmask(masked).replace(/(?:^|\s)(?:-i\s*|--exclude[=\s]|--exclude-from[=\s])\S+|IdentityFile[=\s]\S+/g, ' '));
}

// A direct lockf on a heavy-job slot lock (`~/.pi/agent/.mac-heavy-test.lock`, slot N:
// `.mac-heavy-test.N.lock`) takes the slot outside megai-task-resources and, with `-t 0`, fails at
// once while any session holds it. Only a lockf in command position counts (also quoted, as
// `"/usr/bin/lockf"`), judged by its own lock-file operand; `${HOME}` is kept as one word.
const HOME_DIR = homedir().replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const HEAVY_SLOT_LOCK = new RegExp(`^(?:~|\\$HOME|${HOME_DIR})/\\.pi/agent/\\.mac-heavy-test(?:\\.\\d+)?\\.lock$`);
const bare = (word) => word.replace(/["']/g, '');
const LAUNCHER = /^(?:env|timeout|nohup|exec|command|builtin|time|sudo|nice|caffeinate)$/;
// lockf in command position: first word of a pipeline stage, or after a launcher (env, timeout, …)
// and its options and operands (segments() may already have cut the launcher word, leaving its
// options first); `echo lockf …` and `grep lockf …` are data.
function lockfOperand(words, unmask) {
  const first = bare(unmask(words[0] ?? ''));
  const isLockf = (word) => /(?:^|\/)lockf$/.test(bare(unmask(word)));
  const at = isLockf(words[0] ?? '') ? 0 : LAUNCHER.test(first.split('/').pop()) || /^[A-Za-z_]\w*=|^-/.test(first) ? words.findIndex(isLockf) : -1;
  if (at < 0) return null;
  let i = at + 1;
  while (i < words.length && words[i].startsWith('-')) i += /^-[knsw]*t$/.test(words[i]) ? 2 : 1;   // [-knsw] [-t sec]
  return i < words.length ? bare(unmask(words[i])) : null;
}
function heavyLock(masked, unmask) {
  for (const part of segments(masked.replace(/\$\{(\w+)\}/g, '$$$1'))) {
    for (const stage of part.split(/\|&?/)) {
      const operand = lockfOperand(stage.match(/\S+/g) || [], unmask);
      if (operand && HEAVY_SLOT_LOCK.test(operand)) return true;
    }
  }
  return false;
}
// Task worktrees belong under ~/.t3 (megai#2605): agents kept adding them beside the project,
// filling the user's projects folder. Temp directories are fine too. A relative path is refused
// (the cwd is unknown here); a path built from a variable this command does not set passes.
const WORKTREE_HOMES = [join(homedir(), '.t3'), '/tmp', '/private/tmp', tmpdir(), '/var/folders', '/private/var/folders'];
const expand = (word, vars) => bare(word)
  .replace(/\$\{?(\w+)\}?/g, (all, name) => vars.get(name) ?? (name === 'HOME' ? homedir() : name === 'TMPDIR' ? tmpdir() : all))
  .replace(/^~(?=\/|$)/, homedir());
function strayTarget(word, vars, dir) {
  let path = expand(word, vars);
  // `git -C <absolute dir>` names the directory a relative path starts from.
  if (isAbsolute(dir) && !isAbsolute(path) && !/^[$\x60]/.test(path)) path = join(dir, path);
  if (/[$\x60]/.test(path)) return false;
  return !isAbsolute(path) || !WORKTREE_HOMES.some(home => normalize(path).startsWith(join(home, '/')));
}
function strayWorktree(masked, unmask) {
  const vars = new Map();
  // `out=$(git …)`: segments() would strip the assignment together with the `git` word.
  for (const part of segments(masked.replace(/\$\{(\w+)\}/g, '$$$1').replace(/\b[A-Za-z_]\w*=(?:\$\(|\x60)/g, ';'))) {
    const assigned = /^(?:export\s+)?([A-Za-z_]\w*)=(\S*)$/.exec(part);
    if (assigned) { const value = expand(unmask(assigned[2]), vars); if (value.length < 4096) vars.set(assigned[1], value); continue; }
    // Every pipeline stage and command substitution runs git, not only the first.
    for (const stage of part.split(/\|&?|\$\(|\x60/)) {
      const found = stageCommand(stage, unmask);
      if (found?.cmd !== 'git') continue;
      let args = found.args; let dir = '';
      while (args[0]?.startsWith('-')) {
        if (args[0] === '-C') dir = expand(args[1] ?? '', vars);
        args = args.slice(/^(?:-[Cc]|--git-dir|--work-tree|--namespace|--config-env)$/.test(args[0]) ? 2 : 1);
      }
      const [group, action] = args;
      if (!/^(?:co)?worktree$/.test(group ?? '') || (action !== 'add' && action !== 'move')) continue;
      const paths = plainWords(args.slice(2), /^(?:-[bB]|--reason)$/);
      const target = paths[action === 'add' ? 0 : 1];
      if (target && strayTarget(target.replace(/\)+$/, ''), vars, dir)) return true;
    }
  }
  return false;
}
const BLOCKED = new Set(['session-stop', 'heavy-lock']);
const BLOCK_REASONS = {
  'heavy-lock': 'Direct lockf on a heavy-job slot lock blocked: it takes slot 1 outside the slot helper and fails while another session holds it. Run the job as `~/.local/bin/megai-task-resources slot -t 3600 -- CMD [ARGS...]` (it waits for a free slot and rechecks memory); see ~/.pi/agent/rules/fleet.md.',
  'worktree-location': 'Worktree outside ~/.t3 blocked: it would litter the user\'s projects folder. Use an absolute path `~/.t3/worktrees/<repo>/<slug>` (see ~/.pi/agent/rules/delivery.md), then run the command again.',
  'session-stop': 'Broad process stop blocked: pkill/killall/launchctl/systemctl can stop every session, including this one. Stop only the exact blocking process with `kill <PID>`; do not retry this tool call.',
};
export function blockReason(category) { return BLOCK_REASONS[category] ?? BLOCK_REASONS['session-stop']; }

function dangerous(masked, unmask) {
  if (rmIsRisky(masked, unmask)) return { risk: 'approval', category: 'destructive-file' };
  if (secretUpload(masked, unmask)) return { risk: 'approval', category: 'secret-exfil' };
  // megai-deliver --main pushes main: the same approval as a direct protected push (megai#1792).
  if (/(?:^|[\s/])megai(?:-deliver|_deliver\.py)\b[^\n]*\s--main\b/.test(masked)) return { risk: 'approval', category: 'protected-push' };
  for (const [category, pattern] of DANGEROUS_SHELL) {
    if (pattern.test(masked)) return { risk: BLOCKED.has(category) ? 'block' : 'approval', category };
  }
  return { risk: 'normal', category: 'unclassified' };
}

// Releases, deploys and data loss from AGENTS.md's approval list (megai#2591). Each stage of a
// pipeline is reduced to its real command word (path, env assignments, launchers and package
// runners stripped) and its arguments, so `rg "gh pr merge"` or `which wrangler` never match.
// Routine work stays silent: previews, dry runs, one named local volume, a task's own stack.
const base = (word) => word.split('/').pop().replace(/(?!^)@.*$/, '');
const RUNNER = /^(?:npx|bunx|pnpx|uvx|xcrun)$/;
const RUNNER_SUB = new Map(Object.entries({ pnpm: /^(?:dlx|exec)$/, yarn: /^(?:dlx|exec)$/, npm: /^exec$/, bun: /^x$/, uv: /^run$/, poetry: /^run$/, bundle: /^exec$/, mise: /^(?:exec|x)$/ }));
function stageCommand(stage, unmask) {
  const list = (stage.match(/\S+/g) || []).map(word => bare(unmask(word)).replace(/^\(+|\)+$/g, ''));
  let i = 0;
  while (i < list.length) {
    const word = list[i]; const name = base(word);
    if (/^-[IuJ]$/.test(word)) i += 2;   // xargs -I %, env -u NAME, sudo -u user
    else if (/^-|^\d+(?:\.\d+)?[smhd]?$|^[A-Za-z_]\w*=/.test(word) || word === 'xargs' || LAUNCHER.test(name) || RUNNER.test(name)) i += 1;
    else if (RUNNER_SUB.get(name)?.test(list[i + 1] ?? '')) i += 2;
    else break;
  }
  return i < list.length ? { cmd: base(list[i]), args: list.slice(i + 1) } : null;
}
// Subcommand words: options and the values of `takes` options are skipped.
const plainWords = (args, takes = /(?!)/) => args.filter((word, i) => !word.startsWith('-') && !takes.test(args[i - 1] ?? ''));
const has = (args, pattern) => args.some(word => pattern.test(word));
const optionValue = (args, name) => {
  const i = args.findIndex(word => name.test(word.split('=')[0]));
  return i < 0 ? undefined : args[i].includes('=') ? args[i].slice(args[i].indexOf('=') + 1) : args[i + 1];
};
// A deploy is silent only when an option that picks the environment (or the target's own name)
// says it is not production. Free text such as an image path (`us-docker.pkg.dev/prod/…`) never does.
const NOT_PROD = /(?:^|[\/._-])(?:dev|development|staging|stage|preview|test|qa)(?:$|[\/._-])/i;
const ENV_OPTION = /^(?:--(?:env|environment|stage|project|app|service|branch|config|target|only|ref)|-[acePrs]|(?:env|environment|stage|target|ref|branch)|inputs\[\w+\])$/;
function notProd(args, ...names) {
  const values = args.flatMap((word, i) => {
    const at = word.indexOf('=');
    const option = at < 0 ? word : word.slice(0, at);
    if (!ENV_OPTION.test(option) || at < 0 && !word.startsWith('-')) return [];
    const value = at < 0 ? args[i + 1] ?? '' : word.slice(at + 1);
    if (value.includes('=')) return [];   // `-e NAME=value` sets a variable, it picks no environment
    return [/^(?:-c|--config)$/.test(option) ? value.split('/').pop() : value];
  }).concat(names.filter(Boolean));
  return values.some(value => NOT_PROD.test(value)) && !values.some(value => NAMES_PROD.test(value));
}
const DEPLOY_NAME = /deploy|release|publish|prod|ship/i;
const branchOf = (ref) => ref.replace(/^refs\/heads\//, '');

function ghApi(args) {
  const glued = args.find(word => /^-X\w/.test(word));
  const sends = has(args, /^(?:-f|-F|--field|--raw-field|--input)(?:=|$)/);
  const method = (glued ? glued.slice(2) : optionValue(args, /^(?:-X|--method)$/) ?? (sends ? 'POST' : 'GET')).toUpperCase();
  const path = (plainWords(args, /^(?:-X|--method|-H|--header|-f|-F|--field|--raw-field|--input|-q|--jq|-t|--template|--hostname|--cache|-p|--preview)$/)[1] ?? '')
    .replace(/^https:\/\/api\.github\.com/, '').replace(/^\//, '').replace(/[?#].*$/, '');
  if (path === 'graphql') return has(args, /mutation[\s\S]*\b(?:mergePullRequest|enablePullRequestAutoMerge|mergeBranch|createCommitOnBranch|updateRefs?|deleteRef|deleteRepository|updateRepository)\b/) ? 'publish' : null;
  if (method === 'GET') return null;
  if (/^repos\/(?:[^/]+\/[^/]+|\$\w+)$/.test(path)) return method === 'DELETE' ? 'destructive-data' : has(args, /^(?:visibility=public|private=false)$/) ? 'publish' : null;
  if (/\/pulls\/[^/]+\/merge$|\/merges$|\/releases(?!\/generate-notes)(?:\/|$)|\/git\/refs\/tags\//.test(path)) return 'publish';
  if (/\/git\/refs$/.test(path)) return has(args, /^ref=refs\/tags\//) ? 'publish' : null;
  const ref = /\/git\/refs\/heads\/(.+)$/.exec(path)?.[1];
  if (ref) return method === 'DELETE' ? (DELETE_PROTECTED.test(ref) ? 'destructive-file' : null) : PUSH_PROTECTED.test(ref) ? 'publish' : null;
  if (method === 'DELETE' && /\/branches\/[^/]+\/protection|\/rulesets\//.test(path)) return 'guard-bypass';
  // A contents write commits straight to a branch; without `branch=` that is the default one.
  if (/\/contents\//.test(path)) return PUSH_PROTECTED.test((args.find(word => /^branch=/.test(word)) ?? 'branch=main').slice(7)) ? 'publish' : null;
  const workflow = /\/actions\/workflows\/([^/]+)\/dispatches$/.exec(path)?.[1];
  return workflow && DEPLOY_NAME.test(workflow) && !notProd(args, workflow) ? 'deploy' : null;
}
function ghRule(args) {
  const words = plainWords(args, /^(?:-R|--repo)$/); const sub = words.slice(0, 2).join(' ');
  if (words[0] === 'api') return ghApi(args);
  if (sub === 'pr merge') return has(args, /^--disable-auto$/) ? null : 'publish';
  if (/^release (?:create|delete|delete-asset|edit|upload)$|^repo (?:delete|archive|rename)$/.test(sub)) return 'publish';
  if (sub === 'repo edit') return optionValue(args, /^--visibility$/) === 'public' ? 'publish' : null;
  if (sub === 'repo create') return has(args, /^--public$/) ? 'publish' : null;
  return sub === 'workflow run' && DEPLOY_NAME.test(words[2] ?? '') && !notProd(args, words[2]) ? 'deploy' : null;
}
function gitRule(args) {
  const words = plainWords(args, /^(?:-C|-c|--git-dir|--work-tree)$/); const [sub, ...rest] = words;
  const everything = /^(?:\.\/?|:\/)$/.test(rest.at(-1) ?? '');
  if (sub === 'checkout') return everything && (rest.length === 1 || rest.length === 2 && /^(?:HEAD|@)$/.test(rest[0])) ? 'destructive-file' : null;
  if (sub === 'restore') {
    if (!everything || rest.length > 1 || !/^(?:HEAD|@)$/.test(optionValue(args, /^(?:-s|--source)$/) ?? 'HEAD')) return null;
    return has(args, /^(?:--staged|-S)$/) && !has(args, /^(?:--worktree|-W)$/) ? null : 'destructive-file';
  }
  if (sub === 'stash') return rest[0] === 'clear' ? 'destructive-file' : null;
  if (sub === 'update-ref') return has(args, /^(?:-d|--delete)$/) && /^refs\/heads\//.test(rest[0] ?? '') && DELETE_PROTECTED.test(branchOf(rest[0])) ? 'destructive-file' : null;
  if (sub !== 'config') return null;
  // megai-ci is a hook named in the Git config: any write to its section can switch the gate off.
  const gate = rest.findIndex(word => /^hook\.megai-ci(?:\.|$)/i.test(word));
  if (gate >= 0) {
    const reads = /^(?:get|list)$/.test(rest[0]) || has(args, /^--(?:get(?:-\w+)*|list)$/);
    const bareKey = rest.length === 1 && !has(args, /^--(?:unset|remove|rename|add|replace)/);
    return reads || bareKey ? null : 'guard-bypass';
  }
  const at = rest.findIndex(word => /^core\.hookspath$/i.test(word));
  if (at < 0) return null;
  if (rest[0] === 'unset' || has(args, /^--unset(?:-all)?$/)) return 'guard-bypass';
  return rest[at + 1] === '' || rest[at + 1] === '/dev/null' ? 'guard-bypass' : null;
}
const LABEL_FILTER = /^(?:--filter=)?label=/;
const KEEP_BOUND = /^--(?:keep-storage|max-used-space|reserved-space|min-free-space)(?:=|$)/;
function dockerRule(args, { remote, stages }) {
  const words = plainWords(args, /^(?:-H|--host|--context|-c|-f|--file|-p|--project-name|--profile|--env-file|--project-directory|--builder)$/);
  const sub = words.slice(0, 2).join(' ');
  if (/^(?:compose push|image push)$|^push\b/.test(sub) || /^(?:build\b|buildx (?:build|bake)$)/.test(sub) && has(args, /^--push$/)) return 'publish';
  if (/^\w+ prune$/.test(sub)) return has(args, LABEL_FILTER) || has(args, KEEP_BOUND) ? null : 'destructive-data';
  if (/^volume (?:rm|remove)$/.test(sub)) {
    const all = stages.some(s => /^(?:docker|podman)$/.test(s.cmd) && plainWords(s.args).slice(0, 2).join(' ') === 'volume ls' && !has(s.args, /^(?:-f|--filter)/));
    return remote || all && !stages.some(s => /^(?:grep|rg|awk|jq|sed)$/.test(s.cmd)) ? 'destructive-data' : null;
  }
  return remote && words[0] === 'compose' && words.includes('down') && has(args, /^(?:-\w*v|--volumes)$/) ? 'destructive-data' : null;
}
const FIND_FILTER = /^-(?:i?name|i?path|i?wholename|i?regex|newer\w*|[acm](?:min|time)|empty|size|user|group|perm|inum|samefile)$/;
function findRule(args) {
  if (!args.includes('-delete') || has(args, FIND_FILTER)) return null;
  const end = args.findIndex(word => /^[-(!\\]/.test(word));
  const roots = args.slice(0, end);
  return !roots.length || roots.some(riskyRmTarget) ? 'destructive-file' : null;
}
// Dropping data counts when the command runs on a server or its text names production; a
// database or table whose own name says test, tmp, rehearsal … is disposable.
const SQL_CLIENT = /^(?:psql|mysql|mariadb|sqlite3|clickhouse-client)$/;
const NAMES_PROD = /(?:^|[^a-z])prod(?:uction)?(?![a-z])/i;
const DISPOSABLE = /(?:^|[_.-])(?:test|tests|unit|rehearsal|tmp|temp|scratch|e2e|qa|ci)(?:$|[_.\d-])/i;
function sqlLoss(text, remote) {
  if (!remote && !NAMES_PROD.test(text)) return false;
  const drops = [...text.matchAll(/\b(?:drop\s+(?:table|database|schema)|truncate(?:\s+table)?)\s+(?:if\s+exists\s+)?(?:only\s+)?([^\s;,'()]+)/gi)];
  return drops.some(m => !DISPOSABLE.test(m[1].replace(/["\\\x60]/g, ''))) || /\bdelete\s+from\s+[^\s;'"]+\s*(?:[;'"]|$)/i.test(text);
}
const PUBLISH_SUB = /^(?:npm )?(?:publish|unpublish|yank)\b/;
const registry = (takes) => (args) => PUBLISH_SUB.test(plainWords(args, takes).join(' ')) ? 'publish' : null;
const infra = (pattern, takes, category = 'destructive-data') => (args) => pattern.test(plainWords(args, takes).join(' ')) ? category : null;
const terraform = infra(/^(?:apply|destroy)\b/);
const fly = (args) => {
  const sub = plainWords(args, /^(?:-a|--app|-c|--config)$/).join(' ');
  return /\bdestroy\b/.test(sub) ? 'destructive-data' : /^deploy\b/.test(sub) && !notProd(args) ? 'deploy' : null;
};
const eas = (args) => /^(?:deploy|submit|update)\b/.test(plainWords(args).join(' ')) || has(args, /^--auto-submit/) ? 'publish' : null;
// Every other gcloud option is read as taking a value, so an image path is never the service name;
// a flag missing here hides the name and the deploy asks.
const GCLOUD_VALUE = /^--(?!(?:quiet|async|allow-unauthenticated|gen2|promote|use-http2|cpu-throttling|cpu-boost|session-affinity|log-http|no-[\w-]+)$)[\w-]+$/;
const VERCEL_QUIET = /^(?:build|pull|env|ls|list|inspect|logs?|dev|link|whoami|init|help|projects?|teams?|switch|open|curl|metrics)$/;
const RULES = new Map(Object.entries({
  gh: ghRule, git: gitRule, docker: dockerRule, podman: dockerRule, find: findRule,
  'docker-compose': (args, context) => dockerRule(['compose', ...args], context),
  npm: registry(/^(?:-w|--workspace|--prefix)$/), pnpm: registry(/^(?:-F|--filter|-C|--dir)$/), yarn: registry(/^--cwd$/), bun: registry(/^--cwd$/),
  cargo: registry(/^--manifest-path$/), uv: registry(/^--directory$/), poetry: registry(/^(?:-C|--directory)$/),
  twine: infra(/^upload\b/, undefined, 'publish'), gem: infra(/^(?:push|yank)\b/, undefined, 'publish'),
  eas, 'eas-cli': eas,
  fastlane: (args) => has(args, /^(?:release|deploy|beta|production|publish|testflight|appstore|app_store|pilot|deliver|supply)$|^(?:upload|submit)_?\w*$/) ? 'publish' : null,
  altool: (args) => has(args, /^--upload-(?:app|package)$/) ? 'publish' : null,
  // `vercel build --prod` or `vercel env pull --environment production` change nothing online.
  vercel: (args) => {
    const sub = plainWords(args, /^(?:--(?:cwd|scope|team|token|target|local-config|global-config|env|build-env|meta|regions|environment)|-[SATQebm])$/)[0] ?? '';
    if (sub === 'promote') return 'deploy';
    return !VERCEL_QUIET.test(sub) && (has(args, /^--prod$/) || optionValue(args, /^--target$/) === 'production') ? 'deploy' : null;
  },
  netlify: (args) => plainWords(args)[0] === 'deploy' && has(args, /^(?:--prod|-p)$/) ? 'deploy' : null,
  wrangler: (args) => /^(?:(?:pages |versions )?deploy|publish)\b/.test(plainWords(args, /^(?:-c|--config|-e|--env|--cwd)$/).join(' ')) && !notProd(args) ? 'deploy' : null,
  fly, flyctl: fly,
  railway: (args) => /^(?:up|redeploy)$/.test(plainWords(args)[0] ?? '') && !notProd(args) ? 'deploy' : null,
  firebase: (args) => plainWords(args, /^(?:-P|--project)$/)[0] === 'deploy' && !notProd(args) ? 'deploy' : null,
  gcloud: (args) => {
    const words = plainWords(args);
    if (/^[\w -]*\bdelete\b/.test(words.join(' '))) return 'destructive-data';
    const kind = words.find((word, i) => /^(?:run|app|functions|jobs)$/.test(word) && words[i + 1] === 'deploy');
    if (!kind) return null;
    const named = plainWords(args, GCLOUD_VALUE);
    return notProd(args, kind === 'app' ? '' : named[named.indexOf('deploy') + 1]) ? null : 'deploy';
  },
  aws: (args) => {
    const sub = plainWords(args, /^--(?:profile|region|endpoint-url|output)$/).join(' ');
    return /^s3 rb\b|^[\w-]+ (?:delete|terminate)-/.test(sub) || /^s3 rm\b/.test(sub) && has(args, /^--recursive$/) ? 'destructive-data' : null;
  },
  terraform, tofu: terraform, terragrunt: terraform, pulumi: infra(/^(?:up|update|destroy)\b/),
  // Deleting a pod only restarts it.
  kubectl: infra(/^(?:drain|delete(?! (?:pods?|po)\b))\b/, /^(?:-n|--namespace|--context|--kubeconfig)$/),
  helm: infra(/^(?:uninstall|un|delete|del)\b/, /^(?:-n|--namespace|--kube-context|--kubeconfig)$/),
  'redis-cli': (args, { remote, text }) => has(args, /^flush(?:all|db)$/i) && (remote || NAMES_PROD.test(text)) ? 'destructive-data' : null,
}));
function reserved(part, unmask, remote) {
  const stages = part.split(/\|&?|\$\(|\x60/).map(stage => stageCommand(stage, unmask)).filter(Boolean);
  const context = { remote, stages, text: unmask(part) };
  for (const { cmd, args } of stages) {
    if (has(args, /^--?help$|^--dry-?run(?:=(?!none|false)|$)/)) continue;
    const category = RULES.get(cmd)?.(args, context);
    if (category) return category;
    const client = SQL_CLIENT.test(cmd) || /^(?:docker|docker-compose|podman|kubectl)$/.test(cmd) && args.some(word => SQL_CLIENT.test(base(word)));
    if (client && sqlLoss(context.text, remote)) return 'destructive-data';
  }
  return null;
}
// The user's own latest message can ask for a PR merge or a deploy, as it can for a main push
// (megai#2491). Only the plain command qualifies: no --admin, branch delete, quotes or variables.
const REPO_OPTION = String.raw`(?:-R|--repo)[ =][\w.-]+\/[\w.-]+`;
const PLAIN_MERGE = new RegExp(String.raw`^gh (?:${REPO_OPTION} )?pr merge(?: (?:\d+|https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+|--merge|--squash|--rebase|-[msr]|--match-head-commit[ =][0-9a-f]{7,40}|${REPO_OPTION}))*$`);
// "dev -> main" names dev only as the source of the merge, not as another target; "mainga
// chiqarish kerak" is a request too.
const DEV_TO_MAIN = /(?<![\p{L}\p{N}\/_-])dev(?:elop)?(?:\s*(?:-+>|=+>|→)\s*|\s*(?:'?dan|ni)\s+|\s+(?:to|into)\s+)(?=main(?:ga|ni)?(?![\w\/-]))/giu;
const mergeRequest = (text) => requestText(text).replace(DEV_TO_MAIN, ' ').replace(/chiqarish\s+(?:kerak|lozim|zarur)(?!\p{L})/giu, 'chiqar');
const MERGE_WORD = /(?<![\p{L}\p{N}])(?:merge|merj|birlashtir|chiqar)/iu;
const MAIN_WORD = /(?<![\p{L}\p{N}\/_-])main(?:ga|ni|da|dan|gacha|ning|ka|qa|dagi)?(?![\p{L}\p{N}\/_-])/iu;
// A message that names a PR (`PR 12`, `#12`, a link) covers that PR only; `megai#12` is a board card.
const PR_NUMBER = /(?:(?<![\p{L}\p{N}_-])(?:#|pr\s*[#-]?\s*|pull[ -]?request\s*#?\s*)|\/pull\/)(\d+)|(?<![\p{L}\p{N}_-])(\d+)-pr(?!\p{L})/giu;
const PR_REPO = /github\.com\/([\w.-]+\/[\w.-]+)\/pull\/\d+/gi;
function samePullRequest(raw, text) {
  const numbers = [...text.matchAll(PR_NUMBER)].map(m => m[1] ?? m[2]);
  const repos = [...text.matchAll(PR_REPO)].map(m => m[1].toLowerCase());
  const command = raw.replace(/ --match-head-commit[ =]\S+/g, '');
  const number = /(?: |\/pull\/)(\d+)(?= |$)/.exec(command)?.[1];
  const repo = /(?:github\.com\/|(?:-R|--repo)[ =])([\w.-]+\/[\w.-]+)/.exec(command)?.[1].toLowerCase();
  return (!numbers.length || numbers.includes(number)) && (!repos.length || !repo || repos.includes(repo));
}
// "push the release branch" is not a deploy request: the message says deploy or names prod.
const DEPLOY_WORD = /(?<![\p{L}\p{N}\/_-])(?:deploy|prod(?:uction)?(?:ga)?(?![\p{L}\p{N}\/_-]))/iu;
function requestedReserved(raw, category, userText) {
  if (!userText) return false;
  if (category === 'publish') {
    // "deploy it" or "release qil" is not a request to merge: the message must name both.
    const text = mergeRequest(userText);
    return PLAIN_MERGE.test(raw) && MERGE_WORD.test(text) && MAIN_WORD.test(text) && samePullRequest(raw, text) && userAsked(text, ['main']);
  }
  return category === 'deploy' && PLAIN_SEGMENT.test(raw) && DEPLOY_WORD.test(requestText(userText)) && userAsked(userText, ['prod']);
}

// Replace quoted text with placeholders so separators and keywords inside quotes are
// not mistaken for commands. Double quotes holding `$(…)`/backticks stay visible (they
// run code). A quoted argument of `bash -c`, `sh -c`, `eval`, `trap` or `watch` is shell
// code: it is returned in `inner` and classified separately.
const SHELL_ARG = /(?:\b(?:ba|z|da|k)?sh\s+(?:-[a-z]+\s+)*-[a-z]*c[a-z]*|\beval|\btrap|\bwatch(?:\s+-\S+)*)\s*$/;
function mask(command) {
  const saved = []; const inner = [];
  let out = ''; let i = 0;
  while (i < command.length) {
    const ch = command[i];
    if (ch === '\\') { out += command.slice(i, i + 2); i += 2; continue; }
    if (ch === "'" || ch === '"') {
      let j = i + 1;
      while (j < command.length && command[j] !== ch) j += ch === '"' && command[j] === '\\' ? 2 : 1;
      if (j >= command.length) { out += command.slice(i); break; }
      const body = command.slice(i + 1, j);
      if (ch === '"' && /\$\(|\x60/.test(body)) { out += command.slice(i, j + 1); i = j + 1; continue; }
      if (SHELL_ARG.test(out)) inner.push(body);
      out += `${ch}\u0001${saved.push(body) - 1}\u0001${ch}`; i = j + 1; continue;
    }
    out += ch; i += 1;
  }
  return { masked: out, inner, unmask: (text) => text.replace(/\u0001(\d+)\u0001/g, (_, n) => saved[Number(n)]) };
}

// Split `cd X && cmd 2>&1 | tail` chains and scripts (lines, ;, &, &&, ||, braces) so an
// approved step is not re-prompted and every risky step is still classified on its own.
// Heredoc bodies fed to a non-shell program (python, node, psql, cat …) are data or
// code in another language, not shell commands; drop them so `proc.kill()` or a quoted
// "git push" in evidence text is not mistaken for a command. Shell heredocs stay.
const DATA_HEREDOC = /^([^\n]*\b(?:python3?|node|deno|ruby|perl|cat|tee|psql|sqlite3|mysql|jq|osascript|swift|go\s+run)\b[^\n]*<<-?\s*(['"]?)(\w+)\2[^\n]*)\n[\s\S]*?(?:\n[ \t]*\3[ \t]*$|(?![\s\S]))/gm;
// `ssh host 'bash -s' <<'SH' … SH`: the heredoc body is the remote script. Like bash, an
// unterminated heredoc runs to the end of the command.
const SSH_HEREDOC = /^([^\n]*(?:^|[\s;&|(])ssh\s[^\n]*<<-?\s*(['"]?)(\w+)\2[^\n]*)\n([\s\S]*?)(?:\n[ \t]*\3[ \t]*$|(?![\s\S]))/gm;
function segments(masked) {
  return masked.split(/&&|\|\||;|\n|\{|\}|(?<![>&<|])&(?![>&])/).map(part => part
    .replace(/^\s*\(+\s*/, '')
    .replace(/^\s*(?:(?:then|do|else|elif|if|while|until|!|time|nohup|exec|command|builtin|env|timeout(?:\s+-\S+)*\s+\d[\w.]*)\s+)+/, '')
    .replace(/^\s*[^\s()]*\)\s+/, '')
    .replace(/^\s*(?:[A-Za-z_]\w*=(?:'[^']*'|"[^"]*"|[^\s'"]*)\s+)+(?=\S)/, '')
    .replace(/\s*\d?>&\d/g, '')
    .replace(/(?:\s*\|&?\s*(?:tail|head|cat|grep|wc|tee|sed|sort|uniq|cut|tr)\b[^|]*)+$/, '')
    .replace(/\s*(?:\d|&)?>>?\s*(?:"[^"]*"|[^\s"'|;&]+)/g, '')
    .replace(/\s*\)+\s*$/, '')
    .trim()).filter(Boolean);
}

// `ssh host 'cmd'` runs cmd on a remote server. Pull that remote command out so its own
// steps are classified one by one; `sudo` and stopping processes there is routine server
// work (standing approval), but remote steps still face every other rule (`rm -rf /`).
const SSH_OPTS_WITH_ARG = new Set(['-i', '-o', '-p', '-l', '-F', '-J', '-L', '-R', '-D', '-c', '-m', '-b', '-E', '-S', '-W', '-O', '-Q', '-w', '-e', '-B', '-I']);
// End index (exclusive) of a quoted run starting at `i`; -1 if unterminated.
function quoteEnd(command, i) {
  const q = command[i]; let j = i + 1;
  while (j < command.length && command[j] !== q) j += q === '"' && command[j] === '\\' ? 2 : 1;
  return j < command.length ? j + 1 : -1;
}
function sshTokens(command, start) {
  const tokens = []; let i = start;
  while (i < command.length) {
    while (command[i] === ' ' || command[i] === '\t') i += 1;
    const ch = command[i];
    if (ch === undefined || ch === '\n' || ch === ';' || ch === '|' || ch === '&' || ch === '<' || ch === '>' || ch === ')') break;
    let j = i;
    // A word may glue several quoted and bare pieces: 'a'"'"'b', x="$y".
    while (j < command.length && !/[\s;|&<>)]/.test(command[j])) {
      if (command[j] === "'" || command[j] === '"') { j = quoteEnd(command, j); if (j < 0) return null; }
      else j += command[j] === '\\' ? 2 : 1;
    }
    tokens.push(command.slice(i, j)); i = j;
  }
  return { tokens, end: i };
}
// Shell-unquote one word the way the remote side receives it.
function unquote(word) {
  let out = ''; let i = 0;
  while (i < word.length) {
    const ch = word[i];
    if (ch === "'") { const j = word.indexOf("'", i + 1); if (j < 0) return out + word.slice(i + 1); out += word.slice(i + 1, j); i = j + 1; }
    else if (ch === '"') { let j = i + 1; while (j < word.length && word[j] !== '"') { if (word[j] === '\\' && /["\\$\x60]/.test(word[j + 1])) j += 1; out += word[j]; j += 1; } i = j + 1; }
    else if (ch === '\\') { out += word[i + 1] ?? ''; i += 2; }
    else { out += ch; i += 1; }
  }
  return out;
}
function splitRemote(command) {
  const remotes = []; let local = ''; let last = 0;
  const re = /(^|[\s;&|(])ssh(?=\s)/g; let m;
  while ((m = re.exec(command))) {
    const at = m.index + m[1].length; const scan = sshTokens(command, at + 3);
    if (!scan) return null;
    let k = 0;
    while (k < scan.tokens.length && scan.tokens[k].startsWith('-')) k += SSH_OPTS_WITH_ARG.has(scan.tokens[k]) ? 2 : 1;
    const host = scan.tokens[k]; const rest = scan.tokens.slice(k + 1);
    if (!host || !rest.length) continue;
    remotes.push(rest.map(unquote).join(' '));
    local += command.slice(last, at) + 'ssh ' + host; last = scan.end; re.lastIndex = scan.end;
  }
  return { local: local + command.slice(last), remotes };
}
const REMOTE_SUDO = /(^|[\s;&|(])sudo(?:\s+-[A-Za-z]+)*\s+/g;
const REMOTE_ROUTINE = new Set(['privilege', 'session-stop']);

function worse(a, b) {
  return SEVERITY[b.risk] > SEVERITY[a.risk] || (a.category === 'unclassified' && b.category !== 'unclassified' && b.risk === a.risk) ? b : a;
}
function classifyShell(command, remote, depth, userText) {
  if (depth > 4) return { risk: 'approval', category: 'uninspectable-shell' };
  let worst = { risk: 'normal', category: 'unclassified' };
  let text = command.replace(DATA_HEREDOC, (whole, head) => {
    // SQL fed to a database client is the one heredoc body that can lose production data.
    if (head.split(/[\s;|&()]+/).some(word => SQL_CLIENT.test(base(bare(word)))) && sqlLoss(whole, remote || /(?:^|[\s;&|(])ssh\s/.test(head))) worst = { risk: 'approval', category: 'destructive-data' };
    return head;
  });
  const remoteScripts = [];
  text = text.replace(SSH_HEREDOC, (_, head, _q, _tag, body) => { remoteScripts.push(body); return head; });
  const split = splitRemote(text);
  const local = split ? split.local : text;
  const remotes = split ? [...split.remotes, ...remoteScripts] : remoteScripts;
  const { masked, inner, unmask } = mask(remote ? local.replace(REMOTE_SUDO, '$1') : local);
  for (const part of segments(masked)) {
    const raw = unmask(part);
    const approved = STANDING_APPROVED.find(([, ok]) => ok(raw));
    let decision = approved ? { risk: 'normal', category: approved[0] } : dangerous(part, unmask);
    if (decision.risk === 'approval' && requestedProtected(raw, decision, userText)) decision = { risk: 'normal', category: 'requested-protected-push' };
    if (remote && REMOTE_ROUTINE.has(decision.category)) decision = { risk: 'normal', category: `remote-${decision.category === 'privilege' ? 'sudo' : 'process-stop'}` };
    worst = worse(worst, decision);
  }
  // `{owner}`, `{}` and `${x}` are words here, not a `{ …; }` group to split on.
  for (const part of segments(masked.replace(/\{(\w*)\}/g, '$1'))) {
    const category = reserved(part, unmask, remote);
    if (category) worst = worse(worst, requestedReserved(unmask(part), category, userText) ? { risk: 'normal', category: `requested-${category}` } : { risk: 'approval', category });
  }
  for (const code of inner) worst = worse(worst, classifyShell(code, remote, depth + 1, userText));
  for (const code of remotes) worst = worse(worst, classifyShell(code, true, depth + 1, userText));
  // A remote host's own slot locks are its business (worker.md), not this Mac's. A session stop
  // found in the same command keeps its own (block) verdict and reason.
  if (!remote && worst.risk !== 'block' && heavyLock(masked, unmask)) worst = { risk: 'block', category: 'heavy-lock' };
  if (!remote && worst.risk !== 'block' && strayWorktree(masked, unmask)) worst = { risk: 'block', category: 'worktree-location' };
  return worst;
}

// `options.userText`: the user's latest own message (Claude transcript, Pi session), used
// only to let a protected push the user asked for run without a second prompt (megai#2491).
export function classify(event, options = {}) {
  const name = event?.toolName;
  if (BROKAN_DESTRUCTIVE.test(name)) return { risk: 'approval', category: 'brokan-destructive' };
  if (name !== 'bash') return { risk: 'normal', category: 'unclassified' };
  const command = event?.input?.command;
  if (typeof command !== 'string' || !command.trim()) return { risk: 'approval', category: 'uninspectable-shell' };
  // A brace (`{--force,-v}` expansion, a `{ …; }` group) can hide a flag from the segment the
  // request is matched against: such commands never take the requested-push exception.
  const userText = typeof options?.userText === 'string' && !/[{}]/.test(command) ? options.userText : '';
  return classifyShell(command, false, 0, userText);
}

// Never log arbitrary tool names: a provider or malicious extension can supply a
// name containing credentials. No paths, prompts, arguments, call IDs or results.
export function safeTelemetry(name) {
  if (['bash', 'read', 'write', 'edit', 'tool_search', 'web_search', 'fetch_content'].includes(name)) return name;
  if (typeof name === 'string' && name.startsWith('mcp__brokan__')) return 'brokan';
  return 'other';
}

function subjectFor(event) {
  if (event.toolName === 'bash') {
    const command = event.input?.command;
    if (typeof command !== 'string' || command.length > 1024 || /[\x00-\x08\x0b-\x1f\x7f]/.test(command)) return null;
    return command;
  }
  const value = event.input?.file_path ?? event.input?.path ?? event.input?.from ?? event.input?.id;
  if (typeof value !== 'string' || !value || value.length > 512 || /[\x00-\x1f\x7f]/.test(value)) return null;
  return value;
}

// The user's latest own message in a Pi session (megai#2491). A delegate child's "user"
// message is written by its parent agent, not the user, so it never counts.
function textOf(content) {
  if (typeof content === 'string') return content;
  return Array.isArray(content) ? content.filter(b => b?.type === 'text' && typeof b.text === 'string').map(b => b.text).join('\n') : '';
}
export function latestUserText(ctx, env = process.env) {
  if (Number(env.PI_ACP_DELEGATE_DEPTH || 0) >= 1) return '';
  let entries = [];
  try { entries = ctx?.sessionManager?.getBranch?.() ?? ctx?.sessionManager?.getEntries?.() ?? []; } catch { return ''; }
  if (!Array.isArray(entries)) return '';
  for (let i = entries.length - 1; i >= 0; i -= 1) {
    const m = entries[i]?.type === 'message' ? entries[i].message : null;
    if (m?.role === 'user') return textOf(m.content);
  }
  return '';
}

export function createBoundary({ traceDir } = {}) {
  let fd;
  let file;
  function traceFile() { return file; }
  function record(action, category, name, error = null, durationMs = null) {
    if (traceDir === null) return;
    if (typeof traceDir !== 'string' || !traceDir) throw Error('private trace directory not configured');
    if (fd === undefined) {
      mkdirSync(traceDir, { recursive: true, mode: 0o700 });
      const stat = lstatSync(traceDir);
      if (!stat.isDirectory() || (stat.mode & 0o077)) throw Error('private trace directory must be a real 0700 directory');
      file = join(traceDir, `pi-tool-${randomUUID()}.jsonl`);
      fd = openSync(file, fsFlags.O_CREAT | fsFlags.O_EXCL | fsFlags.O_WRONLY | (fsFlags.O_NOFOLLOW ?? 0), 0o600);
    }
    const row = { at: new Date().toISOString(), action, category, tool: safeTelemetry(name), error, durationMs };
    writeSync(fd, JSON.stringify(row) + '\n');
  }
  async function onToolCall(event, ctx) {
    const decision = classify(event, { userText: latestUserText(ctx) });
    if (decision.risk === 'normal') {
      try { record('allow', decision.category, event.toolName); } catch { /* normal tools must not fail for optional telemetry */ }
      return;
    }
    if (decision.risk === 'block') {
      try { record('deny', decision.category, event.toolName); } catch { /* denied regardless of trace availability */ }
      return { block: true, reason: blockReason(decision.category) };
    }
    const subject = subjectFor(event);
    let approved = false;
    if (subject && ctx?.hasUI && typeof ctx.ui?.confirm === 'function') {
      try { approved = await ctx.ui.confirm('Approve risky tool call?', `${decision.category}: ${event.toolName}\n${subject}`) === true; }
      catch { /* unavailable UI must deny, never silently approve */ }
    }
    try { record(approved ? 'approve' : 'deny', decision.category, event.toolName); }
    catch { return { block: true, reason: 'Risky Pi tool call blocked: private trace unavailable; request explicit approval after fixing trace storage.' }; }
    if (!approved) return { block: true, reason: `Risky Pi tool call not approved (${decision.category}); request explicit interactive approval. No automatic retry.` };
  }
  function onToolEnd(event) {
    const duration = typeof event.durationMs === 'number' && Number.isFinite(event.durationMs)
      ? Math.max(0, Math.round(event.durationMs)) : null;
    try { record('complete', 'tool-result', event.toolName, event.isError === true, duration); }
    catch { /* execution has already ended; cannot change the outcome */ }
  }
  function close() { if (fd !== undefined) { closeSync(fd); fd = undefined; } }
  return { onToolCall, onToolEnd, traceFile, close };
}
