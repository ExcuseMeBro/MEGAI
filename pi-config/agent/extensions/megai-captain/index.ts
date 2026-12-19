import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { diffLimit, regressionGate, reviewGate } from "../megai-test-guard/guard.mjs";
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";

async function run(ctx: ExtensionContext, line: string) {
  const root = join(homedir(), "PROJECTS", "MEGAI");
  const child = spawn("python3", ["-I", "-B", join(root, "lib/captain_direct.py")],
    {cwd: root, stdio: ["pipe", "pipe", "ignore"]});
  const done = new Promise<boolean>(resolve => {
    child.once("error", () => resolve(false));
    child.once("close", code => resolve(code === 0));
  });
  child.stdin.on("error", () => child.stdin.destroy());
  const messages = createInterface({input: child.stdout});
  child.stdin.write(JSON.stringify(line) + "\n");
  try {
    for await (const data of messages) {
      const msg = JSON.parse(data);
      if (typeof msg.text !== "string") throw Error();
      if (msg.options) {
        // Never use confirm: host "always allow" must not approve a later push.
        let value = await ctx.ui.select(msg.text, msg.options);
        // Factory cannot inherit this Pi process's in-memory checks.
        if (msg.delivery && value === msg.options.at(-1) && (reviewGate() || regressionGate() || diffLimit())) {
          ctx.ui.notify("megai-test-guard: faol sessiya tekshiruvi bor. Yuborilmadi.", "error");
          value = undefined;
        }
        child.stdin.write(JSON.stringify({id: msg.id, value: value ?? null}) + "\n");
      } else {
        ctx.ui.notify(msg.text, msg.error ? "error" : "info");
      }
    }
  } finally {
    child.stdin.end();
  }
  if (!(await done)) throw Error();
}

export default function captain(pi: ExtensionAPI) {
  let busy = false;
  pi.on("input", async (event, ctx) => {
    if (!/^\/captain(?:\s|$)/.test(event.text)) return;
    const handled = {action: "handled"} as const;
    if (!ctx.hasUI) return handled;
    if (busy || event.streamingBehavior || !["interactive", "rpc"].includes(event.source)) {
      ctx.ui.notify("Captain bajarilmadi. Alohida xabar yuboring.", "warning");
      return handled;
    }
    busy = true;
    try {
      let line = event.text.slice("/captain".length).replace(/^ /, "");
      if (!line && !event.images?.length) {
        const input = await ctx.ui.input("Captain · start <maqsad> — ijro, plan <maqsad> — faqat reja, karta raqami yoki status");
        if (!input) return handled;
        line = input;
      }
      if (event.images?.length || line.length > 12000 || /[\r\n]/.test(line)) {
        ctx.ui.notify("Bitta qisqa matn qatorini yuboring.", "warning");
      } else {
        await run(ctx, line);
      }
    } catch {
      ctx.ui.notify("Captain uzildi. Qayta boshlashdan oldin /captain status orqali tekshiring.", "error");
    } finally {
      busy = false;
    }
    return handled;
  });
}
