#!/usr/bin/python3 -I
"""megai-ci run BASE -- COMMAND [ARGS...]

From a clean, committed repository root, run the project's test command. For CLI
changes write LCOV, coverage.py JSON or a Go coverprofile to $MEGAI_COVERAGE.
Use the same command in a blocking CI job and locally before a Pi/Claude push.
"""
import bisect
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


CLI = re.compile(r'(?:^|/)(?:cli/.*|bin/[^/]+|cli)\.(?:[cm]?[jt]sx?|py|go|rs|dart|rb)$', re.I)
TEST = re.compile(r'(?:^|/)(?:tests?|__tests__|fixtures|specs?|vendor|node_modules)/|(?:^|/)test_|[._-](?:spec|test)s?\.|\.d\.ts$', re.I)
OID = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})')
LIMIT = 64 * 1024 * 1024


class Block(Exception):
    pass


def git(*args):
    return subprocess.check_output(['git', '--no-replace-objects', *args], stdin=subprocess.DEVNULL,
                                   timeout=20, stderr=subprocess.DEVNULL).decode('utf-8', 'surrogateescape')


def commit(ref):
    if OID.fullmatch(ref) and ref == git('hash-object', '-t', 'tree', '--stdin').strip():
        return ref  # first push of a new branch
    return git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').strip()


def check_list(base, head):
    # Enforce the existing CHECKS.md exception protocol, including real trailers only.
    def items(tree):
        if not git('ls-tree', tree, '--', 'CHECKS.md'):
            return collections.Counter()
        return collections.Counter(s.rstrip() for s in git('show', tree + ':CHECKS.md').splitlines()
                                   if s.lstrip().startswith(('- ', '* ')))
    removed = items(base) - items(head)
    if not removed:
        return
    for sha in git('rev-list', base + '..' + head, '--', 'CHECKS.md').splitlines():
        if not git('log', '-1', '--format=%(trailers:key=Checks-Change,valueonly)', sha).strip():
            continue
        for parent in git('show', '-s', '--format=%P', sha).split():
            removed -= items(parent) - items(sha)
        if not removed:
            return
    raise Block('CHECKS.md lost an existing check. Restore it; intentional edits require user approval and a Checks-Change: reason on the editing commit.')


def cli_delta(base, head):
    paths = git('diff', '--no-ext-diff', '--no-renames', '--name-only', '-z', '--diff-filter=AMT', base, head, '--')
    changed = {}
    for path in paths.split('\0'):
        if not CLI.search(path) or TEST.search(path):
            continue
        comment = '#' if path.endswith(('.py', '.rb')) else '//'
        patch = git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--no-color',
                    '-U0', base, head, '--', ':(literal)' + path)
        if re.search(r'^Binary files .+ differ$', patch, re.M):
            raise Block(f'cannot measure binary CLI source {path!r}')
        # Only inspect additions inside hunks; +++ in the header names the file.
        body = patch.partition('\n@@ ')[2]
        additions = (line[1:].strip() for line in body.split('\n') if line.startswith('+'))
        if not any(line and not line.startswith(comment) for line in additions):
            continue
        spans = []
        for match in re.finditer(r'^@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@', patch, re.M):
            start, count = int(match[1]), int(match[2] or '1')
            if count:
                spans.append(range(start, start + count))
        if spans:
            changed[path] = spans
    return changed


def coverage(report, paths):
    if not report.exists() or not stat.S_ISREG(report.lstat().st_mode) or not 0 < report.stat().st_size <= LIMIT:
        raise Block('missing, empty or oversized $MEGAI_COVERAGE report (64 MiB maximum)')
    data = report.read_text(encoding='utf-8')
    lines = {name: {} for name in paths}

    def source(name):
        if not isinstance(name, str) or not name or '..' in Path(name).parts:
            raise Block('invalid coverage source path')
        if os.path.isabs(name):
            name = os.path.relpath(name)
        return lines.get(os.path.normpath(name))

    def record(target, number, count):
        if type(number) is not int or not 1 <= number <= 100000000 or count < 0:
            raise Block('invalid coverage data')
        if target is not None:
            target[number] = target.get(number, True) and count > 0

    if data.lstrip().startswith('{'):
        for name, info in json.loads(data)['files'].items():
            target = source(name)
            for key, count in [('executed_lines', 1), ('missing_lines', 0)]:
                if not isinstance(info[key], list):
                    raise Block('invalid coverage.py line list')
                for number in info[key]:
                    record(target, number, count)
    elif data.startswith('mode: '):
        module = git('show', 'HEAD:go.mod')
        prefix = re.search(r'^module\s+(\S+)', module, re.M)
        if not prefix:
            raise Block('Go coverage requires a module at the repository root')
        remaining = 2000000
        for line in data.splitlines()[1:]:
            m = re.fullmatch(r'(.+):(\d+)\.\d+,(\d+)\.\d+ (\d+) (\d+)', line)
            if not m or not 0 <= int(m[3]) - int(m[2]) <= 100000:
                raise Block('invalid Go coverage block')
            target = source(m[1].removeprefix(prefix[1] + '/'))
            if target is not None and int(m[4]):
                remaining -= int(m[3]) - int(m[2]) + 1
                if remaining < 0:
                    raise Block('excessive Go coverage ranges')
                for number in range(int(m[2]), int(m[3]) + 1):
                    record(target, number, int(m[5]))
    else:
        active = False
        for line in data.splitlines():
            if line.startswith('SF:') and not active:
                target, active = source(line[3:]), True
            elif line.startswith('DA:') and active:
                m = re.fullmatch(r'DA:(\d+),(\d+)(?:,[^,]+)?', line)
                if not m:
                    raise Block('invalid LCOV data')
                record(target, int(m[1]), int(m[2]))
            elif line == 'end_of_record' and active:
                active = False
            elif line.startswith(('SF:', 'DA:', 'end_of_record')):
                raise Block('malformed LCOV record')
        if active:
            raise Block('truncated LCOV report')
    total = 0
    for name, spans in paths.items():
        starts = [span.start for span in spans]
        measured = {n for n in lines[name] if n in spans[bisect.bisect_right(starts, n) - 1]}
        if not measured:
            raise Block(f'{name!r}: no changed lines measured; check instrumentation and repository-relative paths')
        missed = sorted(n for n in measured if not lines[name][n])
        if missed:
            raise Block(f'{name!r}: uncovered changed lines {missed[:20]} (100% required)')
        total += len(measured)
    print(f'megai-ci: 100% of {total} measured changed CLI lines covered')


def receipt(base, head):
    common = git('rev-parse', '--path-format=absolute', '--git-common-dir').rstrip('\n')
    key = hashlib.sha256(os.fsencode(common) + b'\0' + (base + ':' + head).encode()).hexdigest()
    return Path.home() / '.megai/private/cli-coverage-v1' / key


def clean(head):
    if git('rev-parse', '--show-prefix').strip() or commit('HEAD') != head or git('status', '--porcelain', '--untracked-files=no', '--ignore-submodules=none'):
        raise Block('run from the repository root with HEAD committed and no tracked changes')


def run(ref, command):
    base, head = commit(ref), commit('HEAD')
    clean(head)
    check_list(base, head)
    paths = cli_delta(base, head)
    proof = receipt(base, head)
    if paths:
        proof.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix='megai-ci-') as tmp:
        report = Path(tmp) / 'coverage.out'
        result = subprocess.run(command, env={**os.environ, 'MEGAI_COVERAGE': str(report)})
        if result.returncode:
            raise Block(f'test command failed ({result.returncode})')
        clean(head)
        if paths:
            coverage(report, paths)
            proof.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            proof.touch(mode=0o600, exist_ok=False)


def pre_push():
    for line in sys.stdin.buffer:
        _, new, dst, old = line.split()
        if dst not in (b'refs/heads/dev', b'refs/heads/main', b'refs/heads/master'):
            continue
        head, base = new.decode('ascii'), old.decode('ascii')
        if not OID.fullmatch(head) or not OID.fullmatch(base):
            raise Block('invalid Git object IDs')
        if not head.strip('0') or head == base:
            continue
        if not base.strip('0'):
            # A new delivery branch has no prior checks or coverage baseline.
            base = git('hash-object', '-t', 'tree', '--stdin').strip()
        check_list(base, head)
        if cli_delta(base, head) and not receipt(base, head).is_file():
            raise Block(f'CLI changes require 100% coverage. At {head[:12]} run megai-ci run {base} -- <test command writing $MEGAI_COVERAGE>. See ~/.pi/agent/rules/verification.md.')


if __name__ == '__main__':
    try:
        if sys.argv[1:] in (['--help'], ['-h']):
            print(__doc__)
        elif sys.argv[1:] == ['pre-push']:
            pre_push()
        elif len(sys.argv) >= 5 and sys.argv[1] == 'run' and sys.argv[3] == '--':
            run(sys.argv[2], sys.argv[4:])
        else:
            sys.exit(__doc__)
    except Block as error:
        sys.exit(f'megai-ci: {error}')
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, subprocess.SubprocessError) as error:
        sys.exit(f'megai-ci: cannot verify Git range or coverage ({type(error).__name__}); fetch the base and check the report.')
