// Run explicitly on configured hosts, never as part of the portable unit suite.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const probe = fileURLToPath(new URL('./prompt-probe.mjs', import.meta.url));
for (const disabled of [false, true]) {
  const args = [probe, '--require', 'mcp_servers'];
  if (disabled) args.push('--', '--no-mcp');
  const run = spawnSync(process.execPath, args, { encoding: 'utf8', timeout: 130000 });
  if (run.error) throw run.error;
  assert.equal(run.status, disabled ? 1 : 0, run.stderr);
  assert.match(run.stdout, /system prompt \(.+\), \d+ model-visible skills/);
  if (disabled) assert.equal(run.stderr.trim(), 'FAIL no <mcp_servers> section');
  else assert.match(run.stdout, /^PASS$/m);
  console.log(disabled ? 'PASS --no-mcp rejected for missing MCP only' : run.stdout.trim());
}
