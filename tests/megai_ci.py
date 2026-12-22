"""Isolated integration tests. Only local bare remotes and generated fixtures."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
GATE = SCRIPTS / 'megai_ci.py'
HOOK = SCRIPTS / 'megai-ci-pre-push'
PI = {'PI_CODING_AGENT': 'true'}
CLAUDE = {'CLAUDECODE': '1'}
NODE = ['sh', '-ec', 'node --test --experimental-test-coverage --test-reporter=lcov --test-reporter-destination="$MEGAI_COVERAGE" cli.test.mjs']


class Gate(unittest.TestCase):
    def cmd(self, *args, agent=None, fail=False):
        result = subprocess.run(args, cwd=self.root, env={**self.env, **(agent or {})},
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, not fail, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def git(self, *args, **opts):
        return self.cmd('git', *args, **opts)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'repo'
        self.root.mkdir()
        home = self.root.parent / 'home'
        (home / '.local/bin').mkdir(parents=True)
        (home / '.local/bin/megai-ci').symlink_to(GATE)
        self.env = dict(HOME=str(home), PATH=os.environ['PATH'], GIT_CONFIG_NOSYSTEM='1',
                        GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0')
        self.git('init', '-q', '-b', 'dev')
        self.git('init', '-q', '--bare', '../remote.git')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        self.git('config', '--global', 'hook.megai-ci.command', str(HOOK))
        self.git('config', '--global', 'hook.megai-ci.event', 'pre-push')
        self.git('remote', 'add', 'origin', '../remote.git')
        self.commit('CHECKS.md', '# Checks\n- preserve this\n')
        self.git('push', 'origin', 'dev', agent=PI)
        self.base = self.git('rev-parse', 'HEAD').strip()

    def commit(self, path, content, msg='change'):
        (self.root / path).write_text(content)
        self.git('add', '--', path)
        self.git('commit', '-qm', msg)

    def push(self, agent, fail=False, ref='HEAD:dev'):
        return self.git('push', 'origin', ref, agent=agent, fail=fail)

    def run_report(self, report, fail=False, base='origin/dev'):
        return self.cmd(GATE, 'run', base, '--', 'sh', '-ec', 'printf "%s" "$1" > "$MEGAI_COVERAGE"',
                        'write', report, fail=fail)

    def test_real_node_coverage_and_agent_pushes(self):
        self.commit('cli.mjs', 'export function inc(n) {\n  if (n < 0) {\n    return 0;\n  }\n  return n+1;\n}\n')
        test = 'import {inc} from "./cli.mjs";\nimport assert from "node:assert/strict";\nassert.equal(inc(1),2);\n'
        self.commit('cli.test.mjs', test)
        for agent in (PI, CLAUDE, {'CLAUDE_CODE_ENTRYPOINT': 'cli'}):
            self.assertIn('require 100%', self.push(agent, fail=True))
        self.assertIn('uncovered changed lines', self.cmd(GATE, 'run', self.base, '--', *NODE, fail=True))
        self.assertEqual(self.git('ls-remote', 'origin', 'dev').split()[0], self.base)
        self.commit('cli.test.mjs', test + 'assert.equal(inc(-2),0);\n')
        self.assertIn('100% of', self.cmd(GATE, 'run', 'origin/dev', '--', *NODE))
        self.push(CLAUDE)
        self.assertEqual(self.git('ls-remote', 'origin', 'dev').split()[0], self.git('rev-parse', 'HEAD').strip())

    def test_bad_reports_and_invalidation(self):
        self.commit('cli.py', 'print(1)\n')
        for bad in ('', 'nonsense', 'SF:cli.py\nDA:1,1\n', 'SF:other.py\nDA:1,1\nend_of_record\n',
                    'SF:cli.py\nDA:1,0\nend_of_record\n', '{}', 'SF:../cli.py\nDA:1,1\nend_of_record\n'):
            self.run_report(bad, fail=True)
        report = json.dumps({'files': {'cli.py': {'executed_lines': [1], 'missing_lines': []}}})
        self.run_report(report)
        self.assertIn('test command failed', self.cmd(GATE, 'run', self.base, '--', 'false', fail=True))
        self.assertIn('require 100%', self.push(PI, fail=True))
        self.run_report(report)
        self.commit('README.md', 'new candidate')
        self.assertIn('require 100%', self.push(CLAUDE, fail=True))
        self.run_report(report)
        self.push(PI)

    def test_dirty_tree_and_base(self):
        self.commit('cli.ts', 'x()\n')
        (self.root / 'cli.ts').write_text('y()\n')
        self.assertIn('tracked changes', self.cmd(GATE, 'run', self.base, '--', 'true', fail=True))
        self.commit('cli.ts', 'y()\n')
        self.run_report('SF:cli.ts\nDA:1,1\nend_of_record\n', base='HEAD~1')
        self.assertIn('require 100%', self.push(PI, fail=True))

    def test_preserve_checks_and_coexist_with_local_hook(self):
        local = self.root / '.git/hooks/pre-push'
        local.write_text('#!/bin/sh\nread -r a b c d && echo "saw $c" >&2\n')
        local.chmod(0o755)
        self.commit('README.md', 'docs only')
        self.assertIn('saw refs/heads/dev', self.push(CLAUDE))
        self.commit('CHECKS.md', '# Checks\n', 'Checks-Change: not a trailer\n\nbody')
        self.assertIn('lost an existing check', self.push(PI, fail=True))
        self.commit('CHECKS.md', '# Checks\n- unrelated\n', 'unrelated\n\nChecks-Change: other reason')
        self.assertIn('lost an existing check', self.push(CLAUDE, fail=True))
        self.commit('CHECKS.md', '# Checks\n- preserve this\n')
        self.commit('CHECKS.md', '# Checks\n- clarified\n', 'clarify\n\nChecks-Change: fixture reason')
        self.push(CLAUDE)

    def test_comments_and_tests_are_not_cli_features(self):
        self.commit('cli.py', '# command help\n\n')
        self.commit('cli.test.js', 'test()\n')
        self.push(PI)
        self.commit('cli.py', '# command help\nrun()\n')
        self.assertIn('require 100%', self.push(CLAUDE, fail=True, ref='HEAD:main'))
        self.assertIn('missing', self.cmd(GATE, 'run', 'origin/dev', '--', 'true', fail=True))

    def test_new_branch_go_profile_and_manual_scope(self):
        self.commit('go.mod', 'module example.invalid/demo\n')
        self.commit('cli.go', 'package demo\nfunc Add() int {return 1}\n')
        self.assertIn('require 100%', self.push(PI, fail=True, ref='HEAD:master'))
        empty = self.git('hash-object', '-t', 'tree', '/dev/null').strip()
        self.run_report('mode: set\nexample.invalid/demo/cli.go:2.16,2.26 1 1\n', base=empty)
        self.push(PI, ref='HEAD:master')
        self.push({}, ref='HEAD:dev')

    def test_only_changed_lines_and_worktrees(self):
        self.commit('cli.py', 'old()\nx()\n')
        self.push({})
        self.commit('cli.py', 'old()\ny()\n')
        self.run_report('SF:cli.py\nDA:1,0\nDA:2,1\nend_of_record\n')
        self.git('worktree', 'add', '--detach', '../other', 'HEAD')
        self.git('-C', '../other', 'push', 'origin', 'HEAD:refs/heads/dev', agent=PI)


if __name__ == '__main__':
    unittest.main(verbosity=2)
