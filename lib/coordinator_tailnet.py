"""Opt-in Coordinator and worker pilot. No shell, installer, or arbitrary remote operation."""
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import hmac
import ipaddress
import os
import re
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import islice
from pathlib import Path

# -I excludes the script directory; import only the adjacent repository helpers.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from coordinator_rollout import (
    DIGEST,
    RolloutError,
    atomic_json,
    decode,
    encode,
    private_dir,
    read_bounded,
    regular_file,
    sync_dir,
    valid_name,
)

LIMIT = 64 * 1024
HISTORY = 256
TAILNET = ipaddress.IPv4Network('100.64.0.0/10')
RUN_ROOT = re.compile(r'megai-tailnet-[a-z0-9_]{8}')
NODE_ID = re.compile(r'[A-Za-z0-9]{5,80}')
VERSION = re.compile(r'[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}(?:-[A-Za-z0-9.-]{1,40})?')
PI_CLI = Path('node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js')
CLEAN_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C'}


class Fault(RolloutError):
    """An expected local or protocol refusal with a stable, non-secret code."""


def require(condition, code):
    if not condition:
        raise Fault(code)


def fields(obj, *keys):
    return isinstance(obj, dict) and set(obj) == set(keys)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def version(value):
    return type(value) is int and 1 <= value <= 2**31 - 1


def pi_version(value):
    return isinstance(value, str) and VERSION.fullmatch(value) is not None


def build():
    here = Path(__file__).resolve()
    return sha(here.read_bytes() + b'\0' + here.with_name('coordinator_rollout.py').read_bytes())


def absolute(raw):
    require(isinstance(raw, str) and '\0' not in raw and 0 < len(raw) < 4096, 'path')
    path = Path(raw)
    require(path.is_absolute() and '..' not in path.parts and str(path) == raw, 'path')
    return path


def executable(raw):
    path = absolute(raw).resolve(strict=True)
    require(path.is_file() and os.access(path, os.X_OK), 'tool')
    return str(path)


def local_file(raw):
    path = absolute(raw)
    require(path.resolve(strict=True) == path, 'path')
    with regular_file(path) as stream:
        m = os.fstat(stream.fileno())
        require(m.st_uid in (0, os.getuid()) and not m.st_mode & 0o022, 'permissions')
    return path


def environment(home):
    return {**CLEAN_ENV, 'HOME': str(home), 'XDG_CONFIG_HOME': str(home / 'config'),
            'XDG_CACHE_HOME': str(home / 'cache'), 'XDG_DATA_HOME': str(home / 'data'),
            'TMPDIR': str(home)}


def call_tool(argv, home, timeout, *, data=None, limit=LIMIT, env=None):
    # A regular output file avoids unbounded pipe buffering. All invoked programs
    # are locally installed, trusted tools (not a request-supplied executable).
    with tempfile.TemporaryFile(dir=home) as out:
        try:
            result = subprocess.run(argv, cwd=home, env=env or environment(home), input=data or b'',
                                    stdout=out, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Fault('tool-unavailable') from exc
        out.seek(0)
        result_bytes = out.read(limit + 1)
    require(result.returncode == 0 and len(result_bytes) <= limit, 'tool-failed')
    return result_bytes


def root_path(raw):
    path = absolute(str(raw))
    require(RUN_ROOT.fullmatch(path.name) and path.resolve(strict=True) == path, 'pilot-root')
    return private_dir(path)


def init_root(parent):
    parent = absolute(str(parent))
    require(parent.resolve(strict=True) == parent, 'pilot-root')
    private_dir(parent)
    root = Path(tempfile.mkdtemp(prefix='megai-tailnet-', dir=parent))
    for name in ('writer', 'lease', 'server'):
        (root / name).touch(mode=0o600, exist_ok=False)
    for name in ('profiles', 'runtimes'):
        (root / name).mkdir(mode=0o700)
    sync_dir(root)
    sync_dir(parent)
    return root


@contextmanager
def lock(root, name):
    with regular_file(root / name) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Fault('busy') from exc
        yield


def tracked_ip(value):
    try:
        addr = ipaddress.IPv4Address(value)
    except (ValueError, TypeError) as exc:
        raise Fault('tailnet-ip') from exc
    require(isinstance(value, str) and str(addr) == value and addr in TAILNET, 'tailnet-ip')
    return value


def endpoint(obj, worker=False):
    keys = ['ip', 'node_id', 'cert_sha256'] + (['port'] if worker else [])
    require(fields(obj, *keys), 'endpoint')
    tracked_ip(obj['ip'])
    require(isinstance(obj['node_id'], str) and NODE_ID.fullmatch(obj['node_id'])
            and digest(obj['cert_sha256']), 'endpoint')
    if worker:
        require(type(obj['port']) is int and 1024 <= obj['port'] <= 65535, 'endpoint-port')
    return obj


def distinct(peers):
    for field in ('ip', 'node_id', 'cert_sha256'):
        require(len({p[field] for p in peers}) == len(peers), 'duplicate-endpoint')


def assert_tailnet(raw, local, peers):
    obj = decode(raw)
    require(isinstance(obj, dict) and obj.get('BackendState') == 'Running', 'tailnet-not-running')
    self_node, remote = obj.get('Self'), obj.get('Peer')
    require(isinstance(self_node, dict) and isinstance(remote, dict), 'tailnet-state')

    def match(item, pin):
        return (isinstance(item, dict) and item.get('ID') == pin['node_id']
                and item.get('Online') is True and isinstance(item.get('TailscaleIPs'), list)
                and pin['ip'] in item['TailscaleIPs'])

    require(match(self_node, local), 'tailnet-self-identity')
    for peer in peers:
        require(sum(match(item, peer) for item in remote.values()) == 1, 'tailnet-peer-identity')


def config(path, role):
    path = local_file(str(path))
    c = decode(read_bounded(path, LIMIT))
    common = ('schema', 'root', 'fleet', 'tailscale', 'openssl', 'cert', 'key', 'ca', 'signing_public')
    keys = ('coordinator', 'workers', 'canary', 'max_parallel') if role == 'coordinator' else (
        'id', 'worker', 'coordinator', 'node', 'approved_runtimes')
    require(fields(c, *common, *keys) and type(c['schema']) is int and c['schema'] == 1
            and valid_name(c['fleet']), 'config-schema')
    root_path(c['root'])
    for name in ('tailscale', 'openssl') + (('node',) if role == 'worker' else ()):
        executable(c[name])
    for name in ('ca', 'cert', 'key', 'signing_public'):
        local_file(c[name])
    require(not local_file(c['key']).stat().st_mode & 0o077, 'key-permissions')
    endpoint(c['coordinator'])
    if role == 'worker':
        endpoint(c['worker'], worker=True)
        distinct([c['coordinator'], c['worker']])
        choices = c['approved_runtimes']
        require(valid_name(c['id']) and isinstance(choices, list) and 1 <= len(choices) <= 8
                and all(map(digest, choices)) and len(set(choices)) == len(choices), 'worker-config')
    else:
        workers, parallel = c['workers'], c['max_parallel']
        require(isinstance(workers, dict) and 2 <= len(workers) <= 8 and all(map(valid_name, workers))
                and valid_name(c['canary']) and c['canary'] in workers
                and type(parallel) is int and 1 <= parallel <= 4, 'coordinator-config')
        distinct([c['coordinator'], *(endpoint(p, worker=True) for p in workers.values())])
    return c


def tailnet(c, root, role, *, peers=None):
    here = c[role]
    if peers is None:
        peers = list(c['workers'].values()) if role == 'coordinator' else [c['coordinator']]
    raw = call_tool([executable(c['tailscale']), 'status', '--json'], root, 6, limit=2**20)
    assert_tailnet(raw, here, peers)


def tls_context(c, server):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    if not server:
        ctx.check_hostname = False  # Exact DER pin below; the CA alone is never an identity.
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(c['ca'])
    def no_password():
        raise Fault('encrypted-tls-key')  # Never prompt a worker or log a credential.
    ctx.load_cert_chain(c['cert'], c['key'], password=no_password)
    return ctx


def authenticate(sock, pin):
    cert = sock.getpeercert(binary_form=True)
    require(sock.getpeername()[0] == pin['ip'] and cert is not None
            and hmac.compare_digest(sha(cert), pin['cert_sha256']), 'peer-identity')


def receive(sock, timeout=6):
    end = time.monotonic() + timeout

    def read_exact(n):
        result = bytearray()
        while len(result) < n:
            remaining = end - time.monotonic()
            require(remaining > 0, 'timeout')
            sock.settimeout(remaining)
            block = sock.recv(n - len(result))
            require(block, 'short-frame')
            result.extend(block)
        return bytes(result)

    size, = struct.unpack('!I', read_exact(4))
    require(0 < size <= LIMIT, 'frame-limit')
    return decode(read_exact(size))


def send(sock, obj):
    raw = encode(obj)
    require(len(raw) <= LIMIT, 'frame-limit')
    sock.settimeout(6)
    sock.sendall(struct.pack('!I', len(raw)) + raw)


class Client:
    def __init__(self, c):
        self.c = c
        self.ctx = tls_context(c, False)

    def __call__(self, worker, obj):
        p = self.c['workers'][worker]
        try:
            tailnet(self.c, root_path(self.c['root']), 'coordinator', peers=[p])
            with (
                socket.create_connection((p['ip'], p['port']), timeout=6,
                                         source_address=(self.c['coordinator']['ip'], 0)) as raw,
                self.ctx.wrap_socket(raw) as conn,
            ):
                authenticate(conn, p)
                send(conn, {'build': build(), 'request': obj})
                reply = receive(conn, timeout=54)
        except (OSError, RolloutError) as exc:
            raise Fault('worker-unreachable-or-unverified') from exc
        require(isinstance(reply, dict), 'worker-response')
        if fields(reply, 'error'):
            error = reply['error']
            raise Fault(error if valid_name(error) else 'worker-rejected')
        require(fields(reply, 'worker', 'build', 'active', 'pending', 'high', 'last')
                and reply['worker'] == worker and reply['build'] == build(), 'worker-build-or-id')
        return reply


def serve(worker, seconds):
    c = worker.c
    require(type(seconds) is int and 1 <= seconds <= 3600, 'serve-window')
    ctx = tls_context(c, True)
    pin = c['coordinator']
    end = time.monotonic() + seconds
    with lock(worker.root, 'server'), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((c['worker']['ip'], c['worker']['port']))
        listener.listen(4)
        while (remaining := end - time.monotonic()) > 0:
            listener.settimeout(min(remaining, 1))
            try:
                raw, peer = listener.accept()
            except TimeoutError:
                continue
            with raw:
                if peer[0] != pin['ip']:
                    continue
                raw.settimeout(6)
                try:
                    with ctx.wrap_socket(raw, server_side=True) as conn:
                        authenticate(conn, pin)
                        # No privileged operation before device, certificate and framing checks.
                        envelope = receive(conn)
                        tailnet(c, worker.root, 'worker')
                        try:
                            require(fields(envelope, 'build', 'request')
                                    and envelope['build'] == build(), 'worker-build')
                            reply = worker.request(envelope['request'])
                        except Fault as exc:
                            reply = {'error': str(exc)}
                        except (OSError, RolloutError):
                            reply = {'error': 'local-refusal'}
                        send(conn, reply)
                except (OSError, RolloutError):
                    continue


def manifest(obj):
    require(fields(obj, 'schema', 'fleet', 'release', 'label', 'pi_version', 'targets')
            and type(obj['schema']) is int and obj['schema'] == 1 and valid_name(obj['fleet'])
            and version(obj['release']) and valid_name(obj['label']) and pi_version(obj['pi_version']),
            'manifest')
    targets = obj['targets']
    require(isinstance(targets, dict) and 2 <= len(targets) <= 8
            and all(map(valid_name, targets)) and all(map(digest, targets.values())), 'manifest-targets')
    return obj


def sig_bytes(value):
    require(isinstance(value, str) and len(value) == 88, 'signature')
    try:
        signature = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise Fault('signature') from exc
    require(len(signature) == 64 and base64.b64encode(signature).decode() == value, 'signature')
    return signature


def verify_signed(c, root, doc):
    require(fields(doc, 'manifest', 'signature'), 'signed-envelope')
    payload = manifest(doc['manifest'])
    require(payload['fleet'] == c['fleet'], 'signed-fleet')
    signature = sig_bytes(doc['signature'])
    # Canonical Ed25519 SubjectPublicKeyInfo only; no negotiated algorithm or key ID.
    public = read_bounded(local_file(c['signing_public']), 44)
    require(len(public) == 44 and public.startswith(bytes.fromhex('302a300506032b6570032100')), 'signing-key')
    with tempfile.TemporaryDirectory(prefix='.verify-', dir=root) as folder:
        work = Path(folder)
        for name, data in [('message', encode(payload)), ('signature', signature), ('key', public)]:
            (work / name).write_bytes(data)
        try:
            call_tool([executable(c['openssl']), 'pkeyutl', '-verify', '-pubin', '-keyform', 'DER',
                       '-inkey', 'key', '-rawin', '-in', 'message', '-sigfile', 'signature'], work, 4)
        except Fault as exc:
            raise Fault('signature') from exc
    return payload, sha(encode(payload))


def runtime_digest(root):
    """Identity of an out-of-band offline runtime; no tar extraction or remote executable input."""
    root = private_dir(root)
    ident = hashlib.sha256(b'megai-pi-offline-tree-v1\0')
    count = total = 0

    def fail_walk(exc):
        raise exc

    for parent, dirs, files in os.walk(root, followlinks=False, onerror=fail_walk):
        dirs.sort()
        base = Path(parent)
        for name in sorted(dirs + files):
            p = base / name
            count += 1
            st = p.lstat()
            require(count <= 30000 and len(p.relative_to(root).parts) <= 48
                    and st.st_uid == os.getuid() and not st.st_mode & 0o022, 'runtime-layout')
            rel = str(p.relative_to(root))
            require(rel.isascii() and len(rel) <= 500 and all(32 < ord(x) < 127 for x in rel)
                    and '\\' not in rel, 'runtime-path')
            if stat.S_ISDIR(st.st_mode):
                ident.update(encode([rel, 'directory']))
                continue
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'runtime-layout')
            with regular_file(p) as f:
                meta = os.fstat(f.fileno())
                require((meta.st_dev, meta.st_ino) == (st.st_dev, st.st_ino), 'runtime-changed')
                total += meta.st_size
                require(total <= 512 * 1024 * 1024, 'runtime-limit')
                ident.update(encode([rel, st.st_mode & 0o111, meta.st_size]))
                left = meta.st_size
                while left:
                    b = f.read(min(left, 1024 * 1024))
                    require(b, 'runtime-changed')
                    ident.update(b)
                    left -= len(b)
                require(not f.read(1) and os.fstat(f.fileno()).st_mtime_ns == meta.st_mtime_ns,
                        'runtime-changed')
    require((root / PI_CLI).is_file(), 'runtime-entrypoint')
    return ident.hexdigest()


def profile_bytes(label):
    # Fixed templates only. Even the release signing key cannot supply JS, shell,
    # package URLs, arbitrary settings, providers, credentials or filesystem paths.
    return {
        'settings.json': encode({'enableSkillCommands': True}),
        'skill.md': f'---\nname: pilot-{label}\ndescription: Pilot release {label}.\n---\n# Pilot\n'.encode(),
        'plugin.mjs': ("export default function (pi) { pi.registerCommand('pilot-" + label
                       + "', {description:'Coordinator pilot', handler: async () => {}}); }\n").encode(),
    }


def pi_health(worker, active):
    profile = worker.profile(active)
    runtime = private_dir(private_dir(worker.root / 'runtimes') / active['runtime'])
    require(runtime_digest(runtime) == active['runtime'], 'runtime-digest')
    with tempfile.TemporaryDirectory(prefix='.pi-probe-', dir=worker.root) as folder:
        home = Path(folder)
        agent = home / 'agent'
        agent.mkdir(mode=0o700)
        (agent / 'settings.json').write_bytes(read_bounded(profile / 'settings.json', LIMIT))
        skill = home / 'SKILL.md'
        skill.write_bytes(read_bounded(profile / 'skill.md', LIMIT))
        env = {**environment(home), 'PI_CODING_AGENT_DIR': str(agent),
               'PI_CODING_AGENT_SESSION_DIR': str(home / 'sessions'),
               'PI_OFFLINE': '1', 'PI_SKIP_VERSION_CHECK': '1', 'PI_TELEMETRY': '0'}
        argv = [executable(worker.c['node']), '--max-old-space-size=256', str(runtime / PI_CLI)]
        reported = call_tool([*argv, '--version'], home, 8, env=env).decode('utf-8').strip()
        require(reported == active['pi_version'], 'pi-version')
        flags = ['--mode', 'rpc', '--no-session', '--no-extensions', '--no-skills', '--no-tools',
                 '--no-prompt-templates', '--no-themes', '-e', str(profile / 'plugin.mjs'), '--skill', str(skill)]
        queries = [{'id': 'commands', 'type': 'get_commands'}, {'id': 'state', 'type': 'get_state'}]
        raw = call_tool([*argv, *flags], home, 16, data=b''.join(map(encode, queries)), env=env)
        replies = [decode(line) for line in raw.splitlines()]
        hits = {d.get('id'): d.get('data') for d in replies if isinstance(d, dict)
                and d.get('type') == 'response' and d.get('success') is True}
        require(isinstance(hits.get('commands'), dict) and isinstance(hits.get('state'), dict), 'pi-rpc')
        commands = hits['commands'].get('commands')
        require(isinstance(commands, list), 'pi-rpc')
        found = {(x.get('name'), x.get('source')) for x in commands if isinstance(x, dict)}
        label = active['label']
        require({(f'pilot-{label}', 'extension'), (f'skill:pilot-{label}', 'skill')} <= found,
                'pi-resources')
        settings_module = (runtime / PI_CLI).parent.parent / 'core/settings-manager.js'
        js = ("import {pathToFileURL} from 'node:url'; "
              "const {SettingsManager} = await import(pathToFileURL(process.argv[1]).href); "
              "const m = SettingsManager.create(process.cwd(), process.env.PI_CODING_AGENT_DIR); "
              "process.stdout.write(JSON.stringify([m.getGlobalSettings().enableSkillCommands, m.getEnableSkillCommands()]));")
        managed = call_tool([argv[0], argv[1], '--input-type=module', '-e', js, str(settings_module)],
                            home, 8, env=env)
        require(managed == b'[true,true]' and not hits['state'].get('sessionFile')
                and not (home / 'sessions').exists() and not (agent / 'sessions').exists(), 'pi-profile')
    return {'pi': reported, 'skill': f'pilot-{label}', 'plugin': f'pilot-{label}',
            'managed': {'enableSkillCommands': True}}


def state_for(path, initial, binding):
    try:
        obj = decode(read_bounded(path, 512 * 1024))
    except FileNotFoundError:
        return {'binding': binding, **initial}
    require(isinstance(obj, dict) and set(obj) == {'binding', *initial} and obj['binding'] == binding,
            'journal-binding')
    return obj


class Worker:
    def __init__(self, c, health=pi_health):
        self.c, self.health = c, health
        self.root = root_path(c['root'])
        self.path = self.root / 'worker.json'
        self.binding = sha(encode({k: c[k] for k in ('fleet', 'id', 'worker', 'coordinator')}))

    def state(self):
        return state_for(self.path, {'active': None, 'pending': None, 'high': 0, 'last': None}, self.binding)

    def save(self, s):
        atomic_json(self.path, s, 512 * 1024)

    def status(self):
        return {'worker': self.c['id'], 'build': build(), **self.state_public(self.state())}

    @staticmethod
    def state_public(s):
        return {key: s[key] for key in ('active', 'pending', 'high', 'last')}

    def profile(self, active):
        require(digest(active['digest']) and valid_name(active['label']), 'profile')
        path = private_dir(private_dir(self.root / 'profiles') / active['digest'])
        expected = profile_bytes(active['label'])
        require({p.name for p in islice(path.iterdir(), len(expected) + 1)} == expected.keys(), 'profile-layout')
        require(all(read_bounded(path / k, len(v)) == v for k, v in expected.items()), 'profile-bytes')
        return path

    def stage(self, active):
        base = private_dir(self.root / 'profiles')
        out = base / active['digest']
        if not out.exists():
            with tempfile.TemporaryDirectory(prefix='.profile-', dir=base) as root:
                stage = Path(root)
                for k, v in profile_bytes(active['label']).items():
                    with (stage / k).open('xb') as f:
                        f.write(v)
                        f.flush()
                        os.fsync(f.fileno())
                sync_dir(stage)
                os.rename(stage, out)
                sync_dir(base)
        self.profile(active)

    def apply(self, s, m, d):
        n = m['release']
        if s['pending'] and s['pending']['digest'] == d:
            require(s['pending']['phase'] == 'healthy', 'needs-rollback')
            return
        require(s['pending'] is None and n > s['high'], 'stale-or-pending')
        runtime = m['targets'].get(self.c['id'])
        require(runtime in self.c['approved_runtimes'], 'unapproved-runtime')
        require(runtime_digest(private_dir(self.root / 'runtimes') / runtime) == runtime, 'runtime-digest')
        active = {'release': n, 'digest': d, 'runtime': runtime,
                  'label': m['label'], 'pi_version': m['pi_version'], 'health': None}
        self.stage(active)
        s['pending'] = {'release': n, 'digest': d, 'previous': s['active'], 'phase': 'checking'}
        s['high'], s['active'] = n, active
        self.save(s)
        try:
            current = self.health(self, active)
        except (RolloutError, OSError, UnicodeError) as exc:
            self.finish(s, n, d, 'rollback')
            raise Fault('health') from exc
        s['active']['health'] = current
        s['pending']['phase'] = 'healthy'
        self.save(s)

    def finish(self, s, n, d, action):
        p = s['pending']
        if p is None:
            last = s['last']
            if last and last['digest'] == d:
                require(last['outcome'] == action, 'decision-conflict')
                return
            require(action == 'rollback' and n > s['high'], 'stale-decision')
            # Fence any apply for which the Coordinator lost its reply. No active
            # profile is touched here (including when a local Pi lease is held).
        else:
            require(p['digest'] == d and p['release'] == n, 'decision-conflict')
            if action == 'commit':
                require(p['phase'] == 'healthy', 'needs-rollback')
            else:
                if p['previous']:
                    self.profile(p['previous'])
                s['active'] = p['previous']
        s['high'] = max(s['high'], n)
        s['pending'] = None
        s['last'] = {'release': n, 'digest': d, 'outcome': action}
        self.save(s)

    def request(self, req):
        if req == {'op': 'status'}:
            return self.status()
        require(fields(req, 'op', 'bundle') and req['op'] in ('apply', 'commit', 'rollback'), 'operation')
        m, d = verify_signed(self.c, self.root, req['bundle'])
        require(self.c['id'] in m['targets'], 'worker-target')
        with lock(self.root, 'writer'):
            s = self.state()
            if req['op'] == 'apply':
                with lock(self.root, 'lease'):
                    self.apply(s, m, d)
            else:
                self.finish(s, m['release'], d, req['op'])
            return self.status()

    def probe(self):
        with lock(self.root, 'lease'):
            s = self.state()
            require(s['active'] is not None and s['pending'] is None, 'no-stable-profile')
            return self.health(self, s['active'])


class Coordinator:
    def __init__(self, c, request):
        self.c, self.request = c, request
        self.root = root_path(c['root'])
        self.path = self.root / 'coordinator.json'
        self.binding = sha(encode({k: c[k] for k in ('fleet', 'coordinator', 'workers', 'canary', 'max_parallel')}))

    def state(self):
        return state_for(self.path, {'pending': None, 'high': 0, 'runs': []}, self.binding)

    def save(self, s):
        atomic_json(self.path, s, 512 * 1024)

    def status(self):
        return {'journal': self.state(), 'workers': {w: self.query(w, {'op': 'status'}) for w in self.c['workers']}}

    def query(self, worker, req):
        try:
            return self.request(worker, req)
        except (OSError, RolloutError) as exc:
            return {'error': str(exc) if isinstance(exc, Fault) else 'worker-unavailable'}

    def rollout(self, doc):
        m, d = verify_signed(self.c, self.root, doc)
        require(m['targets'].keys() == self.c['workers'].keys(), 'fleet-targets')
        with lock(self.root, 'writer'):
            s = self.state()
            require(s['pending'] is None, 'recover-first')
            n = m['release']
            for finished in s['runs']:
                if finished['release'] == n:
                    require(finished['digest'] == d, 'release-conflict')
                    return finished
            require(n > s['high'] and len(s['runs']) < HISTORY, 'stale-or-history-full')
            p = {'release': n, 'digest': d, 'bundle': doc, 'attempted': [], 'decision': 'rollback',
                 'failure': None}
            s['high'], s['pending'] = n, p
            self.save(s)
            first, width = self.c['canary'], self.c['max_parallel']
            followers = [w for w in self.c['workers'] if w != first]
            waves = [[first], *(followers[i:i + width] for i in range(0, len(followers), width))]
            with ThreadPoolExecutor(max_workers=width) as pool:
                for wave in waves:
                    p['attempted'].extend(wave)
                    self.save(s)  # Write-ahead: even reply loss is recoverable.
                    jobs = {w: pool.submit(self.query, w, {'op': 'apply', 'bundle': doc}) for w in wave}
                    results = {w: f.result() for w, f in jobs.items()}
                    failed = {w: r.get('error', 'invalid-health') for w, r in results.items()
                              if not self.applied(r, m, d, w)}
                    if failed:
                        p['failure'] = failed
                        self.save(s)
                        break
                else:
                    p['decision'] = 'commit'  # Persist the single global decision before sending it.
                    self.save(s)
            return self.resolve(s)

    @staticmethod
    def applied(reply, m, d, w):
        a, p = reply.get('active'), reply.get('pending')
        health = {'pi': m['pi_version'], 'skill': f"pilot-{m['label']}", 'plugin': f"pilot-{m['label']}",
                  'managed': {'enableSkillCommands': True}}
        return (isinstance(a, dict) and isinstance(p, dict) and a.get('digest') == d
                and a.get('runtime') == m['targets'][w] and a.get('health') == health
                and p.get('digest') == d and p.get('phase') == 'healthy')

    def resolve(self, s):
        p = s['pending']
        if p is None:
            return {'outcome': 'nothing-pending'}
        action = p['decision']
        incomplete = []
        for worker in p['attempted']:
            reply = self.query(worker, {'op': action, 'bundle': p['bundle']})
            expected = {'release': p['release'], 'digest': p['digest'], 'outcome': action}
            a = reply.get('active')
            matches = isinstance(a, dict) and a.get('digest') == p['digest']
            if reply.get('last') != expected or reply.get('pending') is not None or matches != (action == 'commit'):
                incomplete.append(worker)
        if incomplete:
            return {'outcome': 'needs-recovery', 'decision': action, 'workers': incomplete}
        done = {k: p[k] for k in ('release', 'digest', 'attempted', 'failure')}
        done['outcome'] = 'succeeded' if action == 'commit' else 'rolled-back'
        s['runs'].append(done)
        s['pending'] = None
        self.save(s)
        return done

    def recover(self):
        with lock(self.root, 'writer'):
            return self.resolve(self.state())


def sign(c, manifest_file, key_file):
    root = root_path(c['root'])
    payload = manifest(decode(read_bounded(manifest_file, LIMIT)))
    key = local_file(str(key_file))
    require(not key.stat().st_mode & 0o077, 'key-permissions')
    with tempfile.TemporaryDirectory(prefix='.sign-', dir=root) as tmp:
        tmp = Path(tmp)
        (tmp / 'message').write_bytes(encode(payload))
        signature = call_tool([executable(c['openssl']), 'pkeyutl', '-sign', '-inkey', str(key),
                               '-rawin', '-in', 'message'], tmp, 4, limit=64)
    doc = {'manifest': payload, 'signature': base64.b64encode(signature).decode()}
    verify_signed(c, root, doc)
    return doc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init').add_argument('--parent', type=Path, required=True)
    commands.add_parser('build')
    commands.add_parser('runtime-digest').add_argument('--runtime', type=Path, required=True)
    for cmd in ('sign', 'serve', 'worker-status', 'probe', 'status', 'rollout', 'recover'):
        sub = commands.add_parser(cmd)
        sub.add_argument('--config', type=Path, required=True)
        if cmd == 'serve':
            sub.add_argument('--seconds', type=int, default=600)
        if cmd == 'sign':
            sub.add_argument('--manifest', type=Path, required=True)
            sub.add_argument('--signing-key', type=Path, required=True)
        if cmd == 'rollout':
            sub.add_argument('--bundle', type=Path, required=True)
    a = parser.parse_args(argv)
    try:
        ret = 0
        if a.command == 'init':
            obj = {'root': str(init_root(a.parent))}
        elif a.command == 'build':
            obj = {'build': build()}
        elif a.command == 'runtime-digest':
            obj = {'sha256': runtime_digest(absolute(str(a.runtime)))}
        elif a.command in ('serve', 'worker-status', 'probe'):
            require(os.geteuid() != 0, 'run-as-dedicated-non-root-user')
            worker = Worker(config(a.config, 'worker'))
            if a.command == 'serve':
                tailnet(worker.c, worker.root, 'worker')
                serve(worker, a.seconds)
                obj = {'outcome': 'listener-closed'}
            else:
                obj = worker.status() if a.command == 'worker-status' else worker.probe()
        else:
            c = config(a.config, 'coordinator')
            if a.command == 'sign':
                obj = sign(c, a.manifest, a.signing_key)
            else:
                tailnet(c, root_path(c['root']), 'coordinator', peers=[])
                ctr = Coordinator(c, Client(c))
                if a.command == 'status':
                    obj = ctr.status()
                    ret = int(any('error' in r for r in obj['workers'].values()))
                elif a.command == 'rollout':
                    obj = ctr.rollout(decode(read_bounded(a.bundle, LIMIT)))
                    ret = int(obj['outcome'] != 'succeeded')
                else:
                    obj = ctr.recover()
                    ret = int(obj['outcome'] == 'needs-recovery')
        sys.stdout.buffer.write(encode(obj))
        return ret
    except (OSError, RolloutError, ValueError) as exc:
        # Do not print config paths, certificates, Peer JSON, subprocess output, or secrets.
        print(f'coordinator: {exc if isinstance(exc, Fault) else "local-refusal"}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
