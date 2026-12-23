// A local, version-pinned suite selected by the enrolled profile. It runs in
// Factory's existing slot, after independent review, never from a bot command.
import { execFileSync, spawnSync } from 'node:child_process';
import { lstatSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { digest, objectId, requireThat } from './queue.mjs';

function input(file, hash) {
  requireThat(isAbsolute(file), 'absolute suite input required');
  const s = lstatSync(file);
  requireThat(s.isFile() && s.uid === process.getuid() && !(s.mode & 0o077), 'private suite input required');
  const bytes = readFileSync(file);
  requireThat(digest(bytes) === hash, 'suite input changed');
  return bytes;
}

const output = (cmd, args) => execFileSync(cmd, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();

function local(job, head) {
  const repo = process.cwd();
  const branch = output('git', ['symbolic-ref', '--short', 'HEAD']);
  requireThat(/^task\/captain-[0-9a-f]{24}$/.test(branch), 'not a Captain checkout');
  const task = branch.slice(5);
  const labels = JSON.parse(output('megai-task-resources', ['labels', '--repo', repo, '--task', task]));
  requireThat(labels['io.megai.disposable'] === 'true' && labels['io.megai.repo'] &&
    labels['io.megai.task'] === task, 'missing task labels');
  const tags = Object.entries(labels).flatMap(([k, v]) => ['--label', k + '=' + v]);
  const dir = mkdtempSync(join(homedir(), '.local/state/megai-captain/check-'));
  const src = join(dir, 'source'), tar = join(dir, 'source.tar');
  const docker = ['--context', 'kiri'];
  try {
    mkdirSync(src, { mode: 0o700 });
    output('git', ['archive', '--format=tar', '-o', tar, head, '--', '.',
      ':(exclude,glob)**/.env', ':(exclude,glob)**/.env.*.local', ':(exclude,glob)**/.env.local',
      ':(exclude,glob)**/.env.production', ':(exclude,glob)**/.env.development', ':(exclude,glob)**/*.pem', ':(exclude,glob)**/*.key']);
    output('/usr/bin/tar', ['-xf', tar, '-C', src]);
    const platform = job.amd64 ? ['--platform', 'linux/amd64'] : [];
    let image = job.image;
    if (job.build) {
      image = 'captain-check:' + task + '-' + job.buildHash.slice(0, 12);
      execFileSync('docker', [...docker, 'build', ...platform, ...tags, '-t', image, '-f', job.build, src],
        { stdio: 'inherit' });
    }
    execFileSync('docker', [...docker, 'run', '--rm', ...platform, ...tags, '--cpus', '4', '--memory', '8g',
      '--tmpfs', '/ram:rw,exec,nosuid,nodev,mode=1777,size=3g', '-e', 'WORKER_CPUS=4', '-e', 'WORKER_RAM=/ram',
      ...(job.envFile ? ['--env-file', job.envFile] : []), '-v', src + ':/work', '-w', '/work', image, ...job.argv],
      { stdio: 'inherit' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function checkArchive(head) {
  // git archive (both routes) honors export attributes even on directories.
  const options = { maxBuffer: 64 << 20 };
  const names = execFileSync('git', ['ls-tree', '-rtz', '--name-only', head], options);
  const attrs = execFileSync('git', ['check-attr', '--source=' + head, '--stdin', '-z',
    'export-ignore', 'export-subst'], { ...options, input: names, encoding: 'utf8' }).split('\0');
  for (let i = 0; i < attrs.length - 1; i += 3) {
    if (attrs[i + 1] === 'export-ignore' && attrs[i].split('/').at(-1) === '.env.example') continue;
    requireThat(['unspecified', 'unset'].includes(attrs[i + 2]), 'export would omit or rewrite verification inputs');
  }
}

export function verify(file, hash, head, launch = spawnSync, mac = local, worker = false) {
  const jobs = JSON.parse(input(file, hash));
  requireThat(Array.isArray(jobs) && jobs.length > 0 && objectId.test(head), 'invalid suite');
  for (const job of jobs) {
    const dir = mkdtempSync(join(tmpdir(), 'captain-input-'));
    try {
      for (const [field, pin, name] of [['build', 'buildHash', 'Dockerfile'], ['envFile', 'envHash', 'fixtures']]) {
        if (!job[field]) continue;
        const path = join(dir, name);
        writeFileSync(path, input(job[field], job[pin]), { flag: 'wx', mode: 0o600 });
        job[field] = path;
      }
      check(job, head, launch, mac, worker);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }
}

function check(job, head, launch, mac, worker) {
  requireThat(typeof job.portable === 'boolean' && (job.build ?
    !job.image : /^[a-z0-9][a-z0-9./:_@-]+$/.test(job.image ?? '')) && Array.isArray(job.argv) &&
    job.argv.length && job.argv.every(v => typeof v === 'string' && !v.includes('\0')), 'invalid gate');
  if (worker && job.portable) {
    const r = launch('worker', ['run', '--ref', head, '--root',
      ...(job.build ? ['--build', job.build] : ['--image', job.image]),
      ...(job.envFile ? ['--env-file', job.envFile] : []), '--', ...job.argv],
    { encoding: 'utf8', maxBuffer: 16 << 20 });
    if (r.stdout) process.stdout.write(r.stdout);
    if (r.stderr) process.stderr.write(r.stderr);
    if (!r.error && r.status === 0) return;
    requireThat(!r.error && r.status === 3 && !r.stdout &&
      /^worker: fleet mode is (?:'mac' \(Mac only\), so .+ is off\.|'auto' (?:and .+ does not answer|\(least connections\): .+), so this job runs on this Mac\.)\n/.test(r.stderr),
    'worker verification failed');
  }
  mac(job, head);
}

if (import.meta.main) {
  try {
    const head = output('git', ['rev-parse', 'HEAD']);
    checkArchive(head);
    verify(process.argv[2], process.argv[3], head, spawnSync, local, process.env.MEGAI_CAPTAIN_WORKER === '1');
  }
  catch { console.error('Captain project suite failed; no delivery.'); process.exitCode = 1; }
}
