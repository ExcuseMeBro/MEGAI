// Advisory for agent-issued bash calls: only common direct shell forms are parsed.
// This is not an OS sandbox; user_bash, other agents and shell indirection are not intercepted.
// Each parsed command is a word array; `.piped` marks one that reads a `|` pipe.
function commands(input) {
  const result = [];
  let words = [], word = '', quote = '', active = false, piped = false;
  const flushWord = () => { if (active) { words.push(word); word = ''; active = false; } };
  const flushCommand = (nextPiped = false) => {
    flushWord();
    if (words.length) { words.piped = piped; result.push(words); }
    words = []; piped = nextPiped;
  };
  for (let i = 0; i < input.length; i++) {
    const char = input[i];
    if (char === '\\' && quote !== "'" && i + 1 < input.length) {
      word += input[++i]; active = true; continue;
    }
    if (quote) {
      if (char === quote) quote = '';
      else word += char;
      continue;
    }
    if (char === "'" || char === '"') { quote = char; active = true; continue; }
    if (/\s/.test(char)) { flushWord(); if (char === '\n') flushCommand(); continue; }
    if (';&|'.includes(char)) { flushCommand(char === '|' && input[i - 1] !== '|' && input[i + 1] !== '|'); continue; }
    word += char; active = true;
  }
  flushCommand();
  return result;
}

function broadRoot(path) {
  return /^(?:\.|\.\.|\/|~\/?|~\/(?:PROJECTS|Documents)\/?|\$(?:HOME|\{HOME\})(?:\/(?:PROJECTS|Documents))?\/?|\/(?:Users|home)\/[^/]+(?:\/(?:PROJECTS|Documents))?\/?)$/.test(path);
}

function broadRecursiveGrep(words) {
  if (words[0] !== 'grep') return false;
  let recursive = false, i = 1;
  for (; i < words.length; i++) {
    const option = words[i];
    if (option === '--') { i++; break; }
    if (!option.startsWith('-') || option === '-') break;
    if (option === '--recursive' || /^-[a-zA-Z]*[rR][a-zA-Z]*$/.test(option)) recursive = true;
    // A pattern argument to -e/-f is not a search root.
    if (option === '-e' || option === '-f' || option === '--regexp' || option === '--file') i++;
  }
  // With -e/-f the first non-option argument is a path; otherwise it is a pattern.
  const hasPatternOption = words.slice(1, i).some(arg => ['-e', '-f', '--regexp', '--file'].includes(arg));
  const roots = words.slice(i + (hasPatternOption ? 0 : 1));
  return recursive && roots.some(broadRoot);
}

export function guardBroadSearch(event) {
  if (event?.toolName !== 'bash' || typeof event.input?.command !== 'string') return undefined;
  if (!commands(event.input.command).some(broadRecursiveGrep)) return undefined;
  return { block: true, reason: 'Broad recursive grep discovery blocked before traversal. Use tgrep with a bounded path (or native rg for exhaustive/hidden/ignored coverage); scope first, not grep -v after scanning.' };
}

// Claude Code and Codex (megai-agent-sync's tgrep-guard hook): tgrep is the default search,
// so their own search paths are turned away with the exact tgrep command to use instead.
// Pi keeps guardBroadSearch only: its `tgrep` tool already routes searches through tgrep.
const TGREP_HINT = 'Use tgrep, the default search here: `tgrep --no-index -nH --no-heading -S -m 5 -F -- PATTERN PATH` '
  + '(drop -F for regex) or `tgrep --no-index --files --glob GLOB PATH` for filenames. '
  + '`rg` stays only as the fallback after tgrep (`tgrep ... || rg ...`) or for exhaustive hidden/ignored coverage (`rg -uuu`).';
const NATIVE_SEARCH_TOOLS = new Set(['Grep', 'Glob']);
const RG_EXHAUSTIVE = /^(?:-u{1,3}|--hidden|--no-ignore(?:-[a-z-]+)?|-[a-zA-Z]*u[a-zA-Z]*)$/;
const RG_INFO = /^(?:--version|-V|--help|-h|--type-list)$/;

function program(words) {
  let i = 0;
  while (i < words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i])) i++;  // VAR=value prefixes
  const name = (words[i] ?? '').split('/').pop();
  return { name, args: words.slice(i + 1) };
}

function recursiveGrep(name, args) {
  if (!['grep', 'egrep', 'fgrep', 'ggrep'].includes(name)) return false;
  for (const arg of args) {
    if (arg === '--') break;
    if (arg === '--recursive' || arg === '--dereference-recursive' || /^-[a-zA-Z]*[rR][a-zA-Z]*$/.test(arg)) return true;
  }
  return false;
}

export function guardTgrepFirst(event, { tgrepAvailable = true } = {}) {
  if (NATIVE_SEARCH_TOOLS.has(event?.toolName)) {
    return { block: true, reason: `The native ${event.toolName} tool is off: search runs through tgrep in the shell. ${TGREP_HINT}` };
  }
  const broad = guardBroadSearch(event);
  if (broad || !tgrepAvailable) return broad;
  if (event?.toolName !== 'bash' || typeof event.input?.command !== 'string') return undefined;
  const parsed = commands(event.input.command).map((words) => ({ ...program(words), piped: words.piped }));
  const usesTgrep = parsed.some(({ name }) => name === 'tgrep');
  for (const { name, args, piped } of parsed) {
    if (piped) continue;  // filtering another command's output is not a file search
    if (recursiveGrep(name, args)) return { block: true, reason: `Recursive grep blocked. ${TGREP_HINT}` };
    if (name === 'rg' && !usesTgrep && !args.some((a) => RG_EXHAUSTIVE.test(a) || RG_INFO.test(a))) {
      return { block: true, reason: `Plain rg blocked while tgrep is installed. ${TGREP_HINT}` };
    }
  }
  return undefined;
}
