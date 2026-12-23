import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';
import { blockReason, checkPush, checkRegression, checkReviewed, checkSize, diffLimit, findDevPushes, gatedCommandProblem, guardEnabled, regressionGate, regressionReason, reviewGate, reviewReason, sizeReason, toolCommands } from './guard.mjs';

// Blocks a `git push` to dev whose commits weaken tests, unless a commit carries a
// `Test-Change:` trailer, and a push larger than an active diff budget (a Factory routine's
// maxDiffLines or MEGAI_DIFF_LIMIT), and, while Factory's independent review gate is active, a
// dev push whose change the reviewer did not approve (matched by patch-id), and, while Factory
// works on a task the user sent back, a dev push without a regression test or recorded exemption. Codemode scripts reach bash through nested tool calls,
// which pass through this hook too; `ipython` cells are checked through the shell commands
// visible in their source (bash('…'), os.system, subprocess argv lists). It reads Git only;
// it never edits, retries or pushes.
export default function (pi: ExtensionAPI) {
  pi.on('tool_call', (event: any, ctx: any) => {
    try {
      if (!guardEnabled()) return;
      const calls = toolCommands(event);
      // In-memory gates cannot be inherited by the delivery subprocess.
      if ((reviewGate() || regressionGate() || diffLimit({})) &&
          (event.toolName === 'codemode' ? [JSON.stringify(event.input)] : calls).some(command =>
            /\b(?:megai(?:-deliver|_deliver\.py|-captain)|captain\/(?:current\/)?(?:main|consume)\.mjs|ursa\.mjs)\b/.test(command))) {
        return { block: true, reason: 'megai-test-guard: delivery wrapper cannot prove the active session gate. Use its guarded delivery route.' };
      }
      const commands = calls.filter(command => /\bpush\b/.test(command));
      if (!commands.length) return;
      const cwd = ctx?.cwd ?? process.cwd();
      const gate = reviewGate();
      const regression = regressionGate();
      const refused = gate || regression ? gatedCommandProblem(event, cwd) : undefined;
      if (refused) return { block: true, reason: gate ? reviewReason([`${gate.label}: ${refused}`]) : regressionReason([`${regression!.label}: ${refused}`]) };
      const pushes = commands.flatMap(command => findDevPushes(command, cwd));
      const findings = pushes.flatMap(checkPush);
      if (findings.length) return { block: true, reason: blockReason(findings) };
      const unreviewed = gate ? pushes.flatMap(push => checkReviewed(push, gate)) : [];
      if (unreviewed.length) return { block: true, reason: reviewReason(unreviewed) };
      const untested = regression ? pushes.flatMap(push => checkRegression(push, regression)) : [];
      if (untested.length) return { block: true, reason: regressionReason(untested) };
      const limit = diffLimit();
      const oversize = limit ? pushes.flatMap(push => checkSize(push, limit)) : [];
      if (oversize.length) return { block: true, reason: sizeReason(oversize) };
    } catch {
      // Fail open: a guard error never blocks ordinary work.
    }
  });
}
