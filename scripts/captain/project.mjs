import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { homedir } from 'node:os';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { atomic, digest, objectId, read, requireThat } from './queue.mjs';
import { safePath } from './engine.mjs';
import { run } from './process.mjs';

const ref = 'refs/remotes/origin/dev';
const sha = objectId;
const text = buf => new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(buf);

// Pi processes have no repository or write tools. Only this Mac integrator
// materializes their disjoint outputs, via a private index and one task tree.
export class Project {
  constructor(profile, job, dir, trees = join(homedir(), '.t3/worktrees')) {
    this.profile = profile;
    this.root = profile.root;
    this.job = job;
    this.dir = dir;
    this.slug = 'captain-' + job.id;
    this.branch = 'task/' + this.slug;
    this.tree = join(trees, basename(this.root), this.slug);
    this.side = join(trees, basename(this.root), 'captain-dev-' + digest(this.root).slice(0, 16));
  }
  async git(args, options = {}) {
    return (await run('git', ['--no-replace-objects', ...args], { cwd: this.root, ...options })).stdout.trimEnd();
  }
  async base() {
    if (this.profile.draft) {
      const remotes = (await this.git(['remote'])).split('\n');
      const identity = remotes.includes('origin') ? await this.git(['remote', 'get-url', '--all', 'origin']) : this.root;
      requireThat(this.profile.origin === digest(identity), 'draft source mismatch');
      return this.git(['rev-parse', '--verify', 'refs/heads/main^{commit}']);
    }
    const url = await this.git(['remote', 'get-url', '--all', 'origin']);
    requireThat(url && url === await this.git(['remote', 'get-url', '--push', '--all', 'origin']) &&
      this.profile.origin === digest(url), 'origin mismatch');
    const branch = await this.git(['symbolic-ref', '--short', 'HEAD']);
    if (branch !== 'dev') requireThat(!url.includes('\n') && /^(?:\/|(?:https?|ssh|file):\/\/|[\w.@-]+:[^/])/.test(url),
      'dev sibling requires an absolute origin');
    this.dev = branch === 'dev' ? this.root : this.side;
    requireThat(branch === 'dev' || (branch === 'main' && this.profile.sideDev === true), 'dev checkout required');
    await this.git(['fetch', '--no-tags', 'origin', 'refs/heads/dev:' + ref]);
    const base = await this.git(['rev-parse', ref]);
    requireThat(sha.test(base), 'invalid dev tip');
    if (branch !== 'dev') {
      // Share Factory's common-dir lock. Never switch, reset or update main.
      if (!existsSync(this.side)) {
        const dev = await this.git(['rev-parse', '--verify', '--quiet', 'refs/heads/dev'], { allow: [1] });
        await this.git(['worktree', 'add', ...(dev ? [this.side, 'dev'] : ['--no-track', '-b', 'dev', this.side, ref])]);
      }
      const common = ['rev-parse', '--path-format=absolute', '--git-common-dir'];
      requireThat(await this.git(common, { cwd: this.side }) === await this.git(common) &&
        await this.git(['symbolic-ref', '--short', 'HEAD'], { cwd: this.side }) === 'dev', 'unexpected dev sibling');
    }
    return base;
  }
  async current() {
    requireThat(await this.base() === this.job.base, 'dev moved: a fresh goal and review are required');
  }
  async loadTree() {
    const entries = new Map();
    const out = await this.git(['ls-tree', '-rltz', this.job.base], { maxBuffer: 32 << 20 });
    for (const line of out.split('\0').filter(Boolean)) {
      const tab = line.indexOf('\t');
      const [mode, , oid, bytes] = line.slice(0, tab).split(/\s+/);
      const path = line.slice(tab + 1);
      const key = path.toLowerCase();
      entries.set(key, entries.has(key) ? { ambiguous: true } : { path, mode, oid, bytes: Number(bytes) });
    }
    return entries;
  }
  async manifest() {
    this.loading ??= this.loadTree();
    this.entries = await this.loading;
    return Array.from(this.entries.values()).filter(e => /^100(644|755)$/.test(e.mode) &&
      e.bytes <= 96000 && safePath(e.path, this.profile.scope)).map(e => e.path);
  }
  async sources(paths) {
    await this.manifest();
    const files = {};
    for (const name of new Set(paths)) {
      requireThat(safePath(name, this.profile.scope), 'unsafe path');
      const parts = name.split('/');
      for (let i = 1; i <= parts.length; i++) {
        const prefix = parts.slice(0, i).join('/');
        const e = this.entries.get(prefix.toLowerCase());
        if (e) requireThat(e.path === prefix && (i < parts.length ? e.mode === '040000' :
          /^100(644|755)$/.test(e.mode) && e.bytes <= 96000), 'unsafe path, case alias or large file');
      }
      const e = this.entries.get(name.toLowerCase());
      if (!e) { files[name] = null; continue; }
      const { stdout } = await run('git', ['--no-replace-objects', 'cat-file', 'blob', e.oid],
        { cwd: this.root, encoding: 'buffer' });
      const source = typeof stdout === 'string' ? stdout : text(stdout);
      requireThat(!/[\0\ufffd]/.test(source), 'not UTF-8 text');
      files[name] = source;
    }
    return files;
  }
  async draft() {
    requireThat(this.profile.draft === true, 'not a draft');
    const files = Object.assign({}, ...Object.values(this.job.results).map(r => r.output));
    requireThat(Object.keys(files).length && Buffer.byteLength(JSON.stringify(files)) < 512000, 'draft too large');
    const originals = await this.sources(Object.keys(files));
    const tmp = mkdtempSync(join(this.dir, 'patch-'));
    try {
      for (const [side, values] of [['a', originals], ['b', files]]) {
        mkdirSync(join(tmp, side), { mode: 0o700 });
        for (const [name, content] of Object.entries(values)) {
          if (content === null) continue;
          const dest = join(tmp, side, name);
          mkdirSync(dirname(dest), { recursive: true, mode: 0o700 });
          writeFileSync(dest, content, { flag: 'wx', mode: this.entries.get(name.toLowerCase())?.mode === '100755' ? 0o700 : 0o600 });
        }
      }
      const { code, stdout } = await run('git', ['diff', '--no-index', '--no-ext-diff', '--no-textconv',
        '--no-color', '--no-renames', '--no-prefix', '--', 'a', 'b'], { cwd: tmp, allow: [1] });
      requireThat(code === 1 && stdout, 'empty draft');
      return () => {
        const staged = join(this.dir, 'patch-' + randomUUID());
        writeFileSync(staged, stdout, { mode: 0o600, flag: 'wx', flush: true });
        renameSync(staged, join(this.dir, 'proposal.patch'));
      };
    } finally { rmSync(tmp, { recursive: true, force: true }); }
  }
  async candidate() {
    const files = Object.assign({}, ...Object.values(this.job.results).map(r => r.output));
    requireThat(Object.keys(files).length && Buffer.byteLength(JSON.stringify(files)) < 512000, 'candidate too large');
    await this.sources(Object.keys(files));
    const index = join(this.dir, 'index-' + randomUUID());
    const env = { GIT_INDEX_FILE: index };
    try {
      await this.git(['read-tree', this.job.base], { env });
      for (const [path, content] of Object.entries(files)) {
        const mode = this.entries.get(path.toLowerCase())?.mode ?? '100644';
        const oid = await this.git(['hash-object', '-w', '--stdin'], { input: content });
        await this.git(['update-index', '--add', '--cacheinfo', mode, oid, path], { env });
      }
      const tree = await this.git(['write-tree'], { env });
      const changed = await this.git(['diff', '--no-renames', '--name-only', '-z', this.job.base, tree]);
      requireThat(changed && changed.split('\0').filter(Boolean).every(p => Object.hasOwn(files, p)), 'unexpected tree change');
      const commit = await this.git(['commit-tree', tree, '-p', this.job.base, '-m', (this.job.card ?? this.job.project) + ': Captain ' + this.job.id]);
      requireThat(sha.test(commit), 'commit failed');
      return commit;
    } finally { rmSync(index, { force: true }); }
  }
  async checkout() {
    if (!existsSync(this.tree)) {
      const prior = await this.git(['rev-parse', '--verify', '--quiet', 'refs/heads/' + this.branch], { allow: [1] });
      requireThat(!prior || prior === this.job.head, 'branch occupied');
      const args = prior ? [this.tree, this.branch] : ['-b', this.branch, this.tree, this.job.head];
      await this.git(['coworktree', 'add', ...args]);
    }
    await this.pristine();
  }
  async pristine() {
    const local = (...a) => this.git(a, { cwd: this.tree });
    requireThat(await local('rev-parse', 'HEAD') === this.job.head &&
      await local('symbolic-ref', '--short', 'HEAD') === this.branch &&
      !await local('status', '--porcelain', '-z', '--untracked-files=all', '--ignored') &&
      !(await local('ls-files', '-v', '-z')).split('\0').some(p => /^[a-zS]/.test(p)),
    'candidate checkout changed or contains local files');
  }
  async review(authorize) {
    await this.current();
    await this.checkout();
    const job = this.job;
    const file = join(this.dir, 'goal.md');
    writeFileSync(file, job.brief, { mode: 0o600, flush: true });
    const command = join(homedir(), '.pi/agent/skills/megai-change-review/review.mjs');
    authorize();
    const { code, stdout } = await run(process.execPath, [command, '--base', job.base, '--model', job.model,
      '--goal-file', file, '--fail-on', 'high'], { cwd: this.tree, group: true, timeout: 2100000, allow: [2, 3, 4] });
    const report = /^report: (.+)$/m.exec(stdout)?.[1];
    if (report) writeFileSync(join(this.dir, 'review.md'), readFileSync(report), { mode: 0o600 });
    requireThat(!code && report && stdout.includes('; base ' + job.base + '; head ' + job.head) &&
      /^Risk: .*; verdict: ship$/m.test(stdout), 'independent review not approved; see private review.md');
    return job.head;
  }
  async deliver(board, authorize, projectFile) {
    requireThat(!this.profile.draft, 'draft cannot deliver');
    const j = this.job;
    requireThat(sha.test(j.head) && j.review === j.head, 'candidate lacks independent review');
    await this.current();
    const { verify } = this.profile; // trusted local profile, never the ticket, plan or candidate
    requireThat(Array.isArray(verify) && verify.length && verify.every(a => typeof a === 'string' && a), 'missing suite');
    const gate = join(this.dir, 'gate');
    authorize();
    atomic(gate, { base: j.base, head: j.head, card: j.card, title: j.title, brief: j.brief,
      project: j.project, projectFile, policy: j.policy, boardHome: board.home, verify });
    const verifier = fileURLToPath(new URL('./verify.mjs', import.meta.url));
    const { code, stdout, stderr } = await run('megai-deliver', ['--keep', '--factory-origin', this.profile.origin,
      '--factory', j.head, '--factory-base', j.base, this.branch, '--verify',
      'megai-task-resources', 'slot', '-t', '3600', '--', process.execPath, verifier, gate],
    { cwd: this.root, timeout: 7800000, env: { PI_CODING_AGENT: 'true' }, maxBuffer: 16 << 20, allow: [1, 2, 3, 4, 5] });
    writeFileSync(join(this.dir, 'factory.log'), stdout + '\n' + stderr, { mode: 0o600, flush: true });
    requireThat(!code && stdout.includes('delivered ' + j.head + ' dev '), 'Factory refused or interrupted; see private factory.log');
  }
  async landed() {
    const remote = await this.base();
    const { code } = await run('git', ['merge-base', '--is-ancestor', this.job.head, remote], { cwd: this.root, allow: [1] });
    if (code !== 0) return false;
    requireThat(this.job.review === this.job.head && read(join(this.dir, 'verified')) === this.job.head,
      'dev includes commit without a matching verification receipt');
    return true;
  }
  async cleanup() {
    const local = await run('git', ['merge-base', '--is-ancestor', this.job.head, 'dev'],
      { cwd: this.root, allow: [1] });
    // Only Factory may move dev, under its shared lock and collision checks.
    requireThat(!local.code, 'remote delivered; local dev needs reconciliation');
    const branch = 'refs/heads/' + this.branch;
    const head = await this.git(['rev-parse', '--verify', '--quiet', branch], { allow: [1] });
    requireThat(!head || head === this.job.head, 'candidate branch changed');
    if (existsSync(this.tree)) {
      await this.pristine();
      const args = ['cleanup', '--repo', this.tree, '--task', this.slug, '--context', 'kiri', '--commit', this.job.head];
      await run('megai-task-resources', args);
      await run('megai-task-resources', [...args, '--apply']);
      await this.pristine();
      await this.git(['worktree', 'remove', this.tree]);
    }
    if (head) {
      const cwd = this.dev ?? this.root;
      requireThat(await this.git(['symbolic-ref', '--short', 'HEAD'], { cwd }) === 'dev', 'dev checkout changed');
      await this.git(['branch', '-d', this.branch], { cwd });
    }
  }
}
