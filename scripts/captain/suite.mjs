// A local, version-pinned suite selected by the enrolled profile. It runs in
// Factory's existing slot, after independent review, never from a bot command.
import { execFileSync, spawnSync } from 'node:child_process';
import { lstatSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, isAbsolute, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { profiles } from './main.mjs';
import { digest, objectId, read, requireThat } from './queue.mjs';

function input(file, hash) {
  requireThat(isAbsolute(file), 'absolute suite input required');
  const s = lstatSync(file);
  requireThat(s.isFile() && s.uid === process.getuid() && !(s.mode & 0o077), 'private suite input required');
  const bytes = readFileSync(file);
  requireThat(digest(bytes) === hash, 'suite input changed');
  return bytes;
}

const output = (cmd, args) => execFileSync(cmd, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();

// Local verification uses an isolated index so packaging attributes cannot
// remove tests. Only explicitly pinned synthetic environment files can replace
// tracked runtime inputs, and the original bytes never enter the container.
export function materialize(repo, head, src, fixtures = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'captain-index-'));
  const git = (...args) => execFileSync('git', ['--no-replace-objects', ...args], {
    cwd: repo, maxBuffer: 64 << 20, encoding: 'utf8', env: { ...process.env, GIT_INDEX_FILE: join(dir, 'index') }
  });
  try {
    git('read-tree', head);
    const names = git('ls-files', '-z').split('\0').filter(Boolean);
    const protectedPaths = names.filter(n =>
      /(?:^|\/)(?:\.env(?:\..*)?|\.npmrc|[^/]*\.(?:key|pem|p12|pfx|jks|keystore)|\.netrc|\.pypirc|credentials(?:\.json)?|id_(?:rsa|ed25519|ecdsa|dsa))$/i.test(n)
      && !/\.env(?:\.[a-z]+)?\.(?:example|sample|dist|template)$/i.test(n));
    requireThat(Object.keys(fixtures).length === protectedPaths.length && protectedPaths.every(n =>
      /(?:^|\/)(?:\.env(?:\.(?:development|production|test))?|\.npmrc)$/.test(n) &&
      Object.hasOwn(fixtures, n) && typeof fixtures[n] === 'string'), 'unapproved protected suite input');
    if (protectedPaths.length) git('update-index', '--force-remove', '--', ...protectedPaths);
    git('checkout-index', '--all', '--prefix=' + src + '/');
    for (const n of protectedPaths) {
      mkdirSync(dirname(join(src, n)), { recursive: true });
      writeFileSync(join(src, n), fixtures[n], { flag: 'wx', mode: 0o600 });
    }
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

function collect(path) {
  const s = lstatSync(path, { throwIfNoEntry: false });
  requireThat(s?.isFile() && s.nlink === 1 && s.size > 0 && s.size <= 64 << 20, 'invalid coverage artifact');
  writeFileSync(process.env.MEGAI_COVERAGE, readFileSync(path), { flag: 'wx', mode: 0o600 });
}

function local(job, head, report, authorize) {
  const repo = process.cwd();
  const branch = output('git', ['symbolic-ref', '--short', 'HEAD']);
  requireThat(/^task\/captain-[0-9a-f]{24}$/.test(branch), 'not a Captain checkout');
  const task = branch.slice(5);
  const labels = JSON.parse(output('megai-task-resources', ['labels', '--repo', repo, '--task', task]));
  requireThat(labels['io.megai.disposable'] === 'true' && labels['io.megai.repo'] &&
    labels['io.megai.task'] === task, 'missing task labels');
  const tags = Object.entries(labels).flatMap(([k, v]) => ['--label', k + '=' + v]);
  const dir = mkdtempSync(join(homedir(), '.local/state/megai-captain/check-'));
  const src = join(dir, 'source');
  const docker = ['--context', 'kiri'];
  try {
    mkdirSync(src, { mode: 0o700 });
    materialize(repo, head, src, job.fixtures);
    authorize();
    const platform = job.amd64 ? ['--platform', 'linux/amd64'] : [];
    let image = job.image;
    if (job.build) {
      image = 'captain-check:' + task + '-' + job.buildHash.slice(0, 12);
      execFileSync('docker', [...docker, 'build', ...platform, ...tags, '-t', image, '-f', job.build, src],
        { stdio: 'inherit' });
    }
    authorize();
    execFileSync('docker', [...docker, 'run', '--rm', ...platform, ...tags, '--cpus', '4', '--memory', '8g',
      '--tmpfs', '/ram:rw,exec,nosuid,nodev,mode=1777,size=3g', '-e', 'WORKER_CPUS=4', '-e', 'WORKER_RAM=/ram',
      ...(report ? ['-e', 'MEGAI_COVERAGE=/work/' + report] : []),
      ...(job.envFile ? ['--env-file', job.envFile] : []), '-v', src + ':/work', '-w', '/work', image, ...job.argv],
      { stdio: 'inherit' });
    if (report) collect(join(src, report));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

export function checkArchive(head) {
  // worker run --ref uses git archive, which honors export attributes even on directories.
  const options = { maxBuffer: 64 << 20 };
  const names = execFileSync('git', ['ls-tree', '-rtz', '--name-only', head], options);
  const attrs = execFileSync('git', ['check-attr', '--source=' + head, '--stdin', '-z',
    'export-ignore', 'export-subst'], { ...options, input: names, encoding: 'utf8' }).split('\0');
  for (let i = 0; i < attrs.length - 1; i += 3) {
    requireThat(['unspecified', 'unset'].includes(attrs[i + 2]), 'export would omit or rewrite verification inputs');
  }
}

export function verify(file, hash, head, launch = spawnSync, mac = local, worker = false, authorize = () => {}) {
  const jobs = JSON.parse(input(file, hash));
  requireThat(Array.isArray(jobs) && jobs.length > 0 && objectId.test(head), 'invalid suite');
  requireThat(jobs.filter(j => j.coverage).length <= 1, 'multiple coverage producers');
  for (const job of jobs) {
    const dir = mkdtempSync(join(tmpdir(), 'captain-input-'));
    try {
      for (const [field, pin, name] of [['build', 'buildHash', 'Dockerfile'], ['envFile', 'envHash', 'fixtures']]) {
        if (!job[field]) continue;
        const path = join(dir, name);
        writeFileSync(path, input(job[field], job[pin]), { flag: 'wx', mode: 0o600 });
        job[field] = path;
      }
      check(job, head, launch, mac, worker, authorize);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }
}

function check(job, head, launch, mac, worker, authorize) {
  requireThat(typeof job.portable === 'boolean' && (job.build ?
    !job.image : /^[a-z0-9][a-z0-9./:_@-]+$/.test(job.image ?? '')) && Array.isArray(job.argv) &&
    job.argv.length && job.argv.every(v => typeof v === 'string' && !v.includes('\0')), 'invalid gate');
  const report = job.coverage ? '.captain-coverage-' + randomUUID() : null;
  if (report) requireThat(isAbsolute(process.env.MEGAI_COVERAGE ?? ''), 'missing coverage destination');
  if (worker && job.portable) {
    requireThat(!job.fixtures, 'synthetic replacement requires local verification');
    if (launch === spawnSync) checkArchive(head);
    authorize();
    const r = launch('worker', ['run', '--ref', head, '--root',
      ...(report ? ['-e', 'MEGAI_COVERAGE=/work/' + report, '--fetch', report] : []),
      ...(job.build ? ['--build', job.build] : ['--image', job.image]),
      ...(job.envFile ? ['--env-file', job.envFile] : []), '--', ...job.argv],
    { encoding: 'utf8', maxBuffer: 16 << 20 });
    if (r.stdout) process.stdout.write(r.stdout);
    if (r.stderr) process.stderr.write(r.stderr);
    if (!r.error && r.status === 0) {
      if (report) {
        try { collect(report); } finally { rmSync(report, { force: true }); }
      }
      return;
    }
    requireThat(!r.error && r.status === 3 && !r.stdout &&
      /^worker: fleet mode is (?:'mac' \(Mac only\), so .+ is off\.|'auto' (?:and .+ does not answer|\(least connections\): .+), so this job runs on this Mac\.)\n/.test(r.stderr),
    'worker verification failed');
  }
  authorize();
  mac(job, head, report, authorize);
  if (report) requireThat(lstatSync(process.env.MEGAI_COVERAGE, { throwIfNoEntry: false })?.isFile(), 'missing coverage');
}

if (import.meta.main) {
  try {
    const head = output('git', ['rev-parse', 'HEAD']);
    const gate = read(process.env.MEGAI_CAPTAIN_GATE);
    const authorize = () => {
      const profile = profiles(gate.projectFile)[gate.project];
      requireThat(head === gate.head && profile && digest(JSON.stringify(profile)) === gate.policy &&
        !profile.draft && profile.verify[2] === process.argv[2] && profile.verify[3] === process.argv[3],
      'suite enrollment revoked');
      return profile.worker;
    };
    verify(process.argv[2], process.argv[3], head, spawnSync, local, authorize(), authorize);
  }
  catch { console.error('Captain project suite failed; no delivery.'); process.exitCode = 1; }
}
