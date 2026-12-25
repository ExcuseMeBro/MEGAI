import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import registerAgy from "./upstream/index.ts";

export default function (pi: ExtensionAPI) {
  // Upstream cleans its ACP home on startup. Never let distinct Pi processes
  // clean the same directory, even when they use the same checkout.
  const home = mkdtempSync(join(tmpdir(), "pi-agy-acp-"));
  const previous = process.env.PI_AGY_HOME;
  try {
    const state = join(home, "agy");
    mkdirSync(state, { mode: 0o700 });
    writeFileSync(join(state, "settings.json"), '{"useG1Credits":false}\n', { mode: 0o600 });
    copyFileSync(new URL("./catalog.json", import.meta.url), join(home, "catalog.json"));
    // The upstream factory reads this synchronously and keeps it in its config.
    process.env.PI_AGY_HOME = home;
    registerAgy(pi);
  } catch (error) {
    rmSync(home, { recursive: true, force: true });
    throw error;
  } finally {
    if (previous === undefined) delete process.env.PI_AGY_HOME;
    else process.env.PI_AGY_HOME = previous;
  }
  const cleanup = () => rmSync(home, { recursive: true, force: true });
  // Upstream disposes the bridge first. Catalog-only invocations can exit
  // without opening a Pi session, so they also need a process-exit cleanup.
  pi.on("session_shutdown", () => {
    process.off("exit", cleanup);
    cleanup();
  });
  process.once("exit", cleanup);
}
