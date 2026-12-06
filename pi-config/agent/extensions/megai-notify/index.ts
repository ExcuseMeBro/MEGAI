import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

/**
 * megai-notify (megai#1796): 41% of measured session wall time was a finished agent waiting
 * for a user who did not know it had ended. When a run settles in a session a person watches
 * (tui or rpc; never print/json, which are delegates and scripts), this hands the run's
 * duration to `~/.local/bin/megai-notify`, which posts a desktop notification (and Telegram
 * when configured) for turns longer than MEGAI_NOTIFY_MIN_SECONDS (default 180).
 * The CLI owns the threshold, the off switch (MEGAI_NOTIFY=0) and delivery; this extension
 * only measures. It never blocks or fails a run: the child is detached and errors are ignored.
 */
export const WATCHED_MODES = new Set(['tui', 'rpc']);

export function notifyBin(home: string = homedir()): string {
  return join(home, '.local/bin/megai-notify');
}

/** argv for `megai-notify send`, or null when there is nothing to report. */
export function sendArgs(startedAt: number | undefined, now: number, cwd: string | undefined): string[] | null {
  if (startedAt === undefined || now < startedAt) return null;
  const args = ['send', '--agent', 'pi', '--seconds', String(Math.round((now - startedAt) / 1000))];
  if (cwd) args.push('--cwd', cwd);
  return args;
}

export type Launch = (bin: string, args: string[]) => void;

const launch: Launch = (bin, args) => {
  const child = spawn(bin, args, { detached: true, stdio: 'ignore' });
  child.on('error', () => {});
  child.unref();
};

export default function (pi: ExtensionAPI, run: Launch = launch, bin: string = notifyBin()) {
  let watched = false;
  let startedAt: number | undefined;

  pi.on('session_start', async (_event: any, ctx: any) => {
    watched = WATCHED_MODES.has(String(ctx?.mode ?? ''));
    startedAt = undefined;
  });

  // The first start of a request; continuations (retries, keep-going) keep the same start.
  pi.on('before_agent_start', async () => {
    if (watched && startedAt === undefined) startedAt = Date.now();
  });

  pi.on('agent_settled', async (_event: any, ctx: any) => {
    const args = watched ? sendArgs(startedAt, Date.now(), ctx?.cwd ?? process.cwd()) : null;
    startedAt = undefined;
    if (!args) return;
    try {
      if (existsSync(bin)) run(bin, args);
    } catch {
      // a notification never breaks settlement
    }
  });
}
