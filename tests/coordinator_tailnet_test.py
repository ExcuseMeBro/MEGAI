"""Coordinator acceptance checks; --live requires separate operator-supplied approval."""
import base64
import hashlib
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'lib'))
import coordinator_tailnet as t


def tool(*args):
    result = subprocess.run(args, capture_output=True, check=True, timeout=10)
    return result.stdout


def exec_path(name):
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'test prerequisite not present: {name}')
    return str(Path(found).resolve())


def make_cert(work, name, issuer=None):
    key, cert, csr = [work / (name + '.' + x) for x in ('key', 'crt', 'csr')]
    openssl = exec_path('openssl')
    if issuer is None:
        tool(openssl, 'req', '-x509', '-newkey', 'ed25519', '-noenc', '-subj', f'/CN={name}',
             '-days', '1', '-keyout', str(key), '-out', str(cert))
    else:
        tool(openssl, 'req', '-new', '-newkey', 'ed25519', '-noenc', '-subj', f'/CN={name}',
             '-keyout', str(key), '-out', str(csr))
        ca_cert, ca_key = issuer
        tool(openssl, 'x509', '-req', '-in', str(csr), '-CA', str(ca_cert), '-CAkey', str(ca_key),
             '-CAcreateserial', '-days', '1', '-out', str(cert))
    key.chmod(0o600)
    return cert, key


def pin(cert):
    return t.sha(ssl.PEM_cert_to_DER_cert(cert.read_text()))


def sample_pin(n):
    return {'ip': f'100.95.44.{n}', 'node_id': f'node{n}fixture', 'cert_sha256': str(n) * 64}


def fake_health(worker, active):
    worker.profile(active)
    kind = f"pilot-{active['label']}"
    return {'pi': active['pi_version'], 'skill': kind, 'plugin': kind, 'managed': {'enableSkillCommands': True}}


class Local(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.home.chmod(0o700)
        self.secret = self.home / 'release.key'
        pub = self.home / 'release-pub.der'
        openssl = exec_path('openssl')
        tool(openssl, 'genpkey', '-algorithm', 'Ed25519', '-out', str(self.secret))
        self.secret.chmod(0o600)
        tool(openssl, 'pkey', '-in', str(self.secret), '-pubout', '-outform', 'DER', '-out', str(pub))
        self.c = {'root': str(t.init_root(self.home)), 'fleet': 'fixture', 'openssl': openssl,
                  'signing_public': str(pub), 'coordinator': sample_pin(1),
                  'canary': 'canary', 'max_parallel': 2, 'workers': {}}
        self.workers = {}
        self.targets = {}
        self.calls = []
        self.configure('canary', 'a-one', 'b-two', 'c-three', 'd-four', 'e-five')

    def configure(self, *names):
        for idx, name in enumerate(names, 2):
            cfg = {**self.c, 'id': name, 'root': str(t.init_root(self.home)),
                   'worker': {**sample_pin(idx), 'port': 34443}}
            self.c['workers'][name] = cfg['worker']
            init = Path(cfg['root']) / 'runtimes/raw'
            init.mkdir(mode=0o700)
            (init / t.PI_CLI).parent.mkdir(parents=True)
            (init / t.PI_CLI).write_text('synthetic: no JS execution')
            d = t.runtime_digest(init)
            init.rename(init.with_name(d))
            cfg['approved_runtimes'] = [d]
            self.targets[name] = d
            self.workers[name] = t.Worker(cfg, fake_health)

    def bundle(self, release, label=None, pi='1.5.2'):
        manifest = {'schema': 1, 'fleet': self.c['fleet'], 'release': release,
                    'pi_version': pi, 'label': label or f'v{release}', 'targets': self.targets}
        p = self.home / 'manifest.json'
        p.write_bytes(t.encode(manifest))
        return t.sign(self.c, p, self.secret)

    def request(self, w, req):
        self.calls.append((w, req['op']))
        return self.workers[w].request(req)

    def ctr(self, request=None):
        return t.Coordinator(self.c, request or self.request)

    def baseline(self):
        self.assertEqual(self.ctr().rollout(self.bundle(1))['outcome'], 'succeeded')
        self.calls.clear()
        return {w: obj.status()['active'] for w, obj in self.workers.items()}


class Security(Local):
    def test_tailnet_status_and_manifest_refusals(self):
        c, a, b = [sample_pin(i) for i in (1, 2, 3)]
        def node(x):
            return {'ID': x['node_id'], 'Online': True, 'TailscaleIPs': [x['ip']]}
        ts = {'BackendState': 'Running', 'Self': node(c), 'Peer': {'a': node(a), 'b': node(b)}}
        t.assert_tailnet(t.encode(ts), c, [a, b])
        for changed, error in [(dict(ts, BackendState='NeedsLogin'), 'tailnet-not-running'),
                               (dict(ts, Self=node(a)), 'tailnet-self-identity'),
                               (dict(ts, Peer={'a': node(b)}), 'tailnet-peer-identity')]:
            with self.assertRaisesRegex(t.Fault, error):
                t.assert_tailnet(t.encode(changed), c, [a, b])
        for ip in ('127.0.0.1', '127.1', '100.128.0.1', 'worker.example', '::ffff:100.95.44.1'):
            with self.assertRaisesRegex(t.Fault, 'tailnet-ip'):
                t.tracked_ip(ip)
        with self.assertRaisesRegex(t.Fault, 'duplicate-endpoint'):
            t.distinct([a, a])
        w = self.workers['canary']
        before = w.status()
        doc = self.bundle(1)
        forged = {**doc, 'signature': base64.b64encode(bytes(64)).decode()}
        tampered = {**doc, 'manifest': {**doc['manifest'], 'label': 'unexpected'}}
        secret = {**doc, 'manifest': {**doc['manifest'], 'settings': {'auth': 'dummy'}}}
        for req in ({'op': 'shell', 'bundle': doc}, {'op': 'apply', 'bundle': forged},
                    {'op': 'apply', 'bundle': tampered}, {'op': 'apply', 'bundle': secret},
                    {'op': 'status', 'path': '/tmp'}):
            with self.assertRaises(t.Fault):
                w.request(req)
        self.assertEqual(w.status(), before)
        self.assertFalse(w.path.exists())
        self.assertFalse(list((w.root / 'profiles').iterdir()))
        with self.assertRaises(t.RolloutError):
            t.decode(b'{"op":"status","op":"apply"}')

    def test_pins_in_both_directions_on_real_loopback_tls(self):
        issuer = make_cert(self.home, 'ca')
        server, server_key = make_cert(self.home, 'worker', issuer)
        client, client_key = make_cert(self.home, 'controller', issuer)
        wrong, wrong_key = make_cert(self.home, 'unapproved', issuer)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        # Only test harness substitutes loopback for Tailnet. It uses real TLS and worker dispatch.
        cpin = {'ip': '127.0.0.1', 'node_id': 'fixture1', 'cert_sha256': pin(client)}
        wpin = {'ip': '127.0.0.1', 'node_id': 'fixture2', 'cert_sha256': pin(server), 'port': port}
        base = {'ca': str(issuer[0]), 'coordinator': cpin}
        wc = {**self.workers['canary'].c, **base, 'worker': wpin, 'cert': str(server), 'key': str(server_key)}
        worker = t.Worker(wc)
        coord = {**base, 'root': self.c['root'], 'workers': {'canary': wpin}, 'cert': str(client), 'key': str(client_key)}
        refused = []

        def server_thread():
            try:
                t.serve(worker, 4)
            except (OSError, t.RolloutError) as exc:
                refused.append(exc)

        with patch.object(t, 'tailnet', return_value=None):
            thread = threading.Thread(target=server_thread)
            thread.start()
            try:
                end = time.monotonic() + 2
                while time.monotonic() < end:
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                            break
                    except ConnectionRefusedError:
                        time.sleep(0.01)
                self.assertEqual(t.Client(coord)('canary', {'op': 'status'})['worker'], 'canary')
                doc = self.bundle(1)
                with (socket.create_connection(('127.0.0.1', port), timeout=1) as tcp,
                      t.tls_context(coord, False).wrap_socket(tcp) as conn):
                    t.authenticate(conn, wpin)
                    t.send(conn, {'build': '0' * 64, 'request': {'op': 'apply', 'bundle': doc}})
                    self.assertEqual(t.receive(conn), {'error': 'worker-build'})
                self.assertFalse(worker.path.exists())
                other = {**coord, 'cert': str(wrong), 'key': str(wrong_key)}
                with self.assertRaisesRegex(t.Fault, 'unreachable-or-unverified'):
                    t.Client(other)('canary', {'op': 'status'})
                wrong_pin = {'canary': {**wpin, 'cert_sha256': pin(wrong)}}
                with self.assertRaisesRegex(t.Fault, 'unreachable-or-unverified'):
                    t.Client({**coord, 'workers': wrong_pin})('canary', {'op': 'status'})
                with self.assertRaisesRegex(t.Fault, 'operation'):
                    t.Client(coord)('canary', {'op': 'exec'})
                self.assertFalse(worker.path.exists())
            finally:
                thread.join(6)
        self.assertFalse(thread.is_alive())
        self.assertFalse(refused)
        print('observed: TLS 1.3 loopback; pinned peers only; same-CA wrong client and server pins rejected')


class Orchestration(Local):
    def test_bounded_overlapping_actual_stage_and_canary(self):
        self.baseline()
        barrier = threading.Barrier(2, timeout=3)
        lock = threading.Lock()
        in_flight = set()
        peak = 0
        original = t.Worker.stage

        def stage(worker, a):
            nonlocal peak
            w = worker.c['id']
            if w == 'canary':
                return original(worker, a)
            self.assertEqual(self.workers['canary'].status()['pending']['phase'], 'healthy')
            with lock:
                in_flight.add(w)
                peak = max(peak, len(in_flight))
            if w in {'a-one', 'b-two'}:
                barrier.wait()
            try:
                original(worker, a)  # Actual profile writes under the deterministic barrier.
                if w in {'a-one', 'b-two'}:
                    barrier.wait()
            finally:
                with lock:
                    in_flight.remove(w)

        with patch.object(t.Worker, 'stage', stage):
            result = self.ctr().rollout(self.bundle(2))
        self.assertEqual(result['outcome'], 'succeeded')
        self.assertEqual(peak, 2)
        for w in self.workers.values():
            a = w.status()['active']
            self.assertEqual(a['release'], 2)
            self.assertEqual(a['health'], fake_health(w, a))
            self.assertEqual(t.runtime_digest(w.root / 'runtimes' / a['runtime']), a['runtime'])
        print('observed: peak=2 real stage writers; canary healthy before followers; all component paths verified')

    def test_canary_and_later_wave_fail_without_touching_unstarted(self):
        before = self.baseline()
        def fail(w, a):
            self.assertEqual(w.state()['active']['digest'], a['digest'])
            raise t.Fault('fixture-health')
        self.workers['canary'].health = fail
        result = self.ctr().rollout(self.bundle(2))
        self.assertEqual(result['outcome'], 'rolled-back')
        self.assertEqual(result['failure'], {'canary': 'health'})
        self.assertEqual({w for w, _ in self.calls}, {'canary'})
        self.assertEqual({w: o.status()['active'] for w, o in self.workers.items()}, before)
        self.workers['canary'].health = fake_health
        self.workers['c-three'].health = fail
        self.calls.clear()
        result = self.ctr().rollout(self.bundle(3))
        self.assertEqual(result['outcome'], 'rolled-back')
        self.assertEqual(result['failure'], {'c-three': 'health'})
        self.assertEqual({w for w, _ in self.calls}, set(self.workers) - {'e-five'})
        self.assertEqual({w: o.status()['active'] for w, o in self.workers.items()}, before)
        print('observed: canary failure left all followers untouched; later failure restored prior 5; last follower unscheduled')


class Recovery(Local):
    def test_busy_and_stale_replay(self):
        before = self.baseline()
        w = self.workers['canary']
        doc = self.bundle(2)
        with t.lock(w.root, 'lease'):
            run = self.ctr().rollout(doc)
            self.assertEqual(run['failure'], {'canary': 'busy'})
            self.assertEqual(w.status()['active'], before['canary'])
            self.assertEqual(len(list((w.root / 'profiles').iterdir())), 1)
        self.assertEqual(self.ctr().rollout(doc), run)
        with self.assertRaisesRegex(t.Fault, 'release-conflict'):
            self.ctr().rollout(self.bundle(2, 'other'))
        with self.assertRaisesRegex(t.Fault, 'stale-or-pending'):
            w.request({'op': 'apply', 'bundle': doc})
        with self.assertRaisesRegex(t.Fault, 'stale-or-pending'):
            w.request({'op': 'apply', 'bundle': self.bundle(1)})

    def test_response_lost_after_activation_and_after_commit(self):
        before = self.baseline()
        def dropped(worker, req):
            if req['op'] == 'rollback':
                raise OSError('fixture: disconnected')
            value = self.request(worker, req)
            if req['op'] == 'apply':
                raise OSError('fixture: lost reply after activation')
            return value
        run = self.ctr(dropped).rollout(self.bundle(2))
        self.assertEqual(run['outcome'], 'needs-recovery')
        self.assertEqual(self.workers['canary'].status()['active']['release'], 2)
        with self.assertRaisesRegex(t.Fault, 'recover-first'):
            self.ctr().rollout(self.bundle(3))
        self.assertEqual(self.ctr().recover()['outcome'], 'rolled-back')
        self.assertEqual({w: o.status()['active'] for w, o in self.workers.items()}, before)

        def committed(worker, req):
            value = self.request(worker, req)
            if req['op'] == 'commit' and worker == 'canary':
                raise OSError('fixture: lost final reply')
            return value
        run = self.ctr(committed).rollout(self.bundle(3))
        self.assertEqual(run['decision'], 'commit')
        self.assertEqual(self.ctr().recover()['outcome'], 'succeeded')
        self.assertEqual(self.workers['canary'].status()['active']['release'], 3)
        print('observed: busy lease unchanged; lost apply/commit replies reconcile durable rollback/commit; replays fenced')


class PiRuntime(Local):
    def test_real_pi_offline_only(self):
        fixture = os.environ.get('MEGAI_TAILNET_TEST_RUNTIME')
        self.assertTrue(fixture, 'Set MEGAI_TAILNET_TEST_RUNTIME to independently prepared read-only Pi fixture')
        source = Path(fixture)
        worker = self.workers['canary']
        runtime = worker.root / 'runtimes' / 'real'
        shutil.copytree(source, runtime)
        runtime.chmod(0o700)
        worker.c['node'] = exec_path('node')
        actual = t.runtime_digest(runtime)
        runtime.rename(runtime.with_name(actual))
        self.targets['canary'] = actual
        worker.c['approved_runtimes'] = [actual]
        worker.health = t.pi_health
        fake_main = self.home / 'normal' / '.pi' / 'agent'
        for relative in ('auth.json', 'settings.json', 'sessions/current.jsonl', 'extensions/plugin.mjs'):
            target = fake_main / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('do not touch normal Pi fixtures')
        def inventory():
            return {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                    for p in fake_main.rglob('*') if p.is_file()}
        sentinel = inventory()
        pv = os.environ.get('MEGAI_TAILNET_TEST_PI_VERSION', '1.5.2')
        doc = self.bundle(1, pi=pv)
        with patch.dict(os.environ, {'HOME': str(fake_main.parent.parent), 'PI_CODING_AGENT_DIR': str(fake_main),
                                     'PI_CODING_AGENT_SESSION_DIR': str(fake_main / 'sessions'),
                                     'PI_PROVIDER': 'sentinel', 'PI_MODEL': 'sentinel',
                                     'PI_REASONING_LEVEL': 'sentinel'}):
            applied = worker.request({'op': 'apply', 'bundle': doc})
            worker.request({'op': 'commit', 'bundle': doc})
            self.assertEqual(worker.probe(), applied['active']['health'])
            with self.assertRaisesRegex(t.Fault, '^health$'):
                worker.request({'op': 'apply', 'bundle': self.bundle(2, pi='0.0.0')})
            self.assertEqual(worker.status()['active'], applied['active'])
            self.assertEqual(worker.probe(), applied['active']['health'])
        self.assertEqual(applied['active']['health'], {'pi': pv, 'skill': 'pilot-v1', 'plugin': 'pilot-v1',
                                                      'managed': {'enableSkillCommands': True}})
        self.assertEqual(inventory(), sentinel)
        print(f'observed: actual Pi {pv} RPC; extension and skill loaded; managed setting read; wrong version restored; auth/session sentinels unchanged')


class Regression(unittest.TestCase):
    def test_unchanged_acceptance_and_local_pilots(self):
        for name in ('coordinator_rollout_test.py', 'acceptance_brokan.py'):
            env = dict(os.environ, TESTSCOPE='off')
            result = subprocess.run([sys.executable, '-I', '-B', str(HERE / name)],
                                    env=env, timeout=40, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stdout.decode() + result.stderr.decode())
            print(result.stdout.decode() + result.stderr.decode())


def live(path):
    # Input is an owner-prepared private local file referenced by the frozen command,
    # not by a request body or remotely suggested path. No file => no network.
    path = Path(path)
    if not path.is_file():
        print('BLOCKED: two approved distinct pilot devices, config, and signed bundles not provisioned')
        return 3
    source = t.local_file(str(path))
    t.require(not source.stat().st_mode & 0o077, 'live-input-permissions')
    obj = t.decode(t.read_bounded(source, t.LIMIT))
    t.require(t.fields(obj, 'schema', 'approved_build', 'approved_nodes', 'config', 'good', 'bad')
              and type(obj['schema']) is int and obj['schema'] == 1 and obj['approved_build'] == t.build(),
              'live-input-or-build')
    cfg = t.config(t.absolute(obj['config']), 'coordinator')
    nodes = {w: e['node_id'] for w, e in cfg['workers'].items()}
    t.require(len(nodes) == 2 and obj['approved_nodes'] == nodes, 'two-approved-nodes')
    root = t.root_path(cfg['root'])
    docs = [t.decode(t.read_bounded(t.local_file(obj[k]), t.LIMIT)) for k in ('good', 'bad')]
    (good, gd), (bad, bd) = [t.verify_signed(cfg, root, d) for d in docs]
    t.require(good['release'] < bad['release'] and good['targets'] == bad['targets']
              and good['targets'].keys() == nodes.keys() and bad['pi_version'] == '0.0.0'
              and good['pi_version'] != '0.0.0', 'live-test-bundles')
    t.tailnet(cfg, root, 'coordinator')
    ctr = t.Coordinator(cfg, t.Client(cfg))
    t.require(ctr.state()['pending'] is None and ctr.state()['high'] < good['release'], 'fresh-live-attempt')
    first = ctr.status()['workers']
    t.require(all('error' not in r and r['pending'] is None and r['high'] < good['release']
                  for r in first.values()), 'live-worker-not-ready')
    result = ctr.rollout(docs[0])
    canary = cfg['canary']
    follower = next(w for w in nodes if w != canary)
    t.require(result['outcome'] == 'succeeded' and result['attempted'] == [canary, follower]
              and result['digest'] == gd, 'live-good-wave')
    healthy = t.Coordinator(cfg, t.Client(cfg)).status()['workers']
    expected = f"pilot-{good['label']}"
    for w, report in healthy.items():
        a = report.get('active')
        t.require(isinstance(a, dict) and a['digest'] == gd and a['runtime'] == good['targets'][w]
                  and a['health'] == {'pi': good['pi_version'], 'skill': expected, 'plugin': expected,
                                      'managed': {'enableSkillCommands': True}}
                  and report['pending'] is None, 'live-pi-health')
    failed = ctr.rollout(docs[1])
    t.require(failed['outcome'] == 'rolled-back' and failed['digest'] == bd
              and failed['failure'] == {canary: 'health'} and failed['attempted'] == [canary], 'live-bad-canary')
    final = t.Coordinator(cfg, t.Client(cfg)).status()
    t.require(final['workers'][canary]['active'] == healthy[canary]['active']
              and final['workers'][canary]['pending'] is None
              and final['workers'][follower] == healthy[follower]
              and final['journal']['runs'][-2:] == [result, failed]
              and final['journal']['pending'] is None, 'live-rollback-unverified')
    print(t.encode({'observed': 'two-approved-tailnet-workers', 'build': t.build(), 'pi': good['pi_version'],
                    'stable_release': gd, 'rolled_back': bd, 'canary_then_follower': True,
                    'follower_untouched_after_failure': True}).decode().strip())
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--live':
        try:
            raise SystemExit(live(sys.argv[2]))
        except (OSError, t.RolloutError) as exc:
            print(f'live gate: {exc if isinstance(exc, t.Fault) else "local-refusal"}', file=sys.stderr)
            raise SystemExit(1) from None
    unittest.main(verbosity=2)
