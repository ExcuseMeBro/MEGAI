import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import cp from 'node:child_process'
import { syncBuiltinESMExports } from 'node:module'
import { lookup } from '../pi-config/agent/skills/clew/lookup.mjs'

test('unsupported operations never launch a server; missing Clew suggests fallback', async t => {
  const stub = t.mock.method(cp, 'spawn', () => {
    throw Object.assign(new Error('missing'), { code: 'ENOENT' })
  })
  syncBuiltinESMExports()
  try {
    await assert.rejects(lookup('plugin', 'x'), /Expected outline/)
    await assert.rejects(lookup('search', ' '), /Expected outline/)
    assert.equal(stub.mock.callCount(), 0)
    await assert.rejects(lookup('outline', 'lib/task_runner.py'), /tgrep/)
    assert.equal(stub.mock.callCount(), 2)
  } finally {
    stub.mock.restore()
    syncBuiltinESMExports()
  }
})

const installed = ['/Applications', process.env.HOME + '/Applications']
  .some(dir => existsSync(dir + '/Clew.app/Contents/MacOS/clew-server'))
test('local Clew maps the checkout and locates a caller', { skip: !installed }, async () => {
  assert.match(await lookup('outline', 'lib/task_runner.py'), /cleanup_owned/)
  assert.match(await lookup('search', 'cleanup_owned('), /lib\/task_runner\.py:\d+:.*= cleanup_owned\(/)
})
