import { Type } from "@earendil-works/pi-ai";
import { defineTool, truncateHead, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { guardBroadSearch } from "./search-policy.mjs";

export interface SearchParams {
  pattern?: string;
  regex?: boolean;
  path?: string;
  glob?: string;
  paths_only?: boolean;
  per_file?: number;
  index_path?: string;
}
const absolute = (cwd: string, p: string) => p === "~" ? homedir() : p.startsWith("~/") ? join(homedir(), p.slice(2)) : resolve(cwd, p);

function searchArgs(params: SearchParams, scope: string): string[] {
  if (params.pattern === undefined && !params.glob?.trim()) throw new Error("Supply pattern for content search or glob for filename discovery.");
  if (params.pattern === "") throw new Error("Empty patterns are not supported; narrow the search.");
  if (params.paths_only && params.pattern === undefined) throw new Error("paths_only requires a pattern.");
  const args = params.pattern === undefined
    ? ["--files"]
    : ["-nH", "--no-heading", "--color", "never", "--smart-case", "--max-count", String(params.per_file ?? 5), ...(params.regex ? [] : ["-F"])];
  if (params.paths_only) args.push("--files-with-matches");
  if (params.paths_only || params.pattern === undefined) args.push("--null");
  if (params.glob) args.push("--glob", params.glob);
  return [...args, "--", ...(params.pattern === undefined ? [] : [params.pattern]), scope];
}

// Keep the actual search absolute (ignore rules, globs, explicit roots). Only
// replace the redundant cwd at column zero, never a path inside a matching line.
function shortPaths(output: string, cwd: string): string {
  const prefix = resolve(cwd) + "/";
  if (prefix === "//" || prefix.includes("\n")) return output;
  return ("\n" + output).replaceAll("\n" + prefix, "\n./").slice(1);
}

// Frame names before shortening. Drop an incomplete record at the capture
// limit; an unterminated name from an incompatible binary isn't safe to use.
function fileList(output: string, cwd: string, clipped: boolean): string {
  if (output && !output.endsWith("\0") && !clipped) throw new Error("Expected NUL-delimited paths.");
  const prefix = resolve(cwd) + "/";
  const names = output.split("\0", 401);
  const rows: string[] = [];
  for (const name of names.slice(0, -1)) {
    const path = name.startsWith(prefix) ? "./" + name.slice(prefix.length) : name;
    rows.push(/[\x00-\x1f\x7f\u2028\u2029]/.test(path)
      ? JSON.stringify(path).replaceAll("\u2028", "\\u2028").replaceAll("\u2029", "\\u2029") : path);
  }
  return rows.length ? rows.join("\n") + "\n" : "";
}

const SEARCH_TIMEOUT_MS = 30_000;
const MAX_CAPTURE_BYTES = 4 * 1024 * 1024;

interface Result {
  code: number | null;
  output: string;
  diagnostics: string;
  clipped: boolean;
}

// One deadline covers readiness, the search and a possible fallback. Don't invoke
// a shell or concatenate stderr into the middle of a source line.
function invoke(bin: "tgrep" | "rg", args: string[], cwd: string, deadline: number, signal?: AbortSignal): Promise<Result> {
  const left = deadline - performance.now();
  if (signal?.aborted) throw new Error("tgrep cancelled.");
  if (left <= 0) throw new Error("tgrep exceeded the 30 s limit.");
  return new Promise((done, fail) => {
    const child = spawn(bin, args, { cwd, detached: true, stdio: ["ignore", "pipe", "pipe"] });
    const out: Buffer[] = [], err: Buffer[] = [];
    let clipped = false, failure = "";
    const take = (to: Buffer[], limit: number) => {
      let remaining = limit;
      return (chunk: Buffer) => {
        const n = Math.min(chunk.length, remaining);
        if (n) to.push(chunk.subarray(0, n));
        remaining -= n;
        if (n < chunk.length) clipped = true;
      };
    };
    child.stdout.on("data", take(out, MAX_CAPTURE_BYTES));
    child.stderr.on("data", take(err, 16 * 1024));
    const stop = () => {
      if (!child.pid) return;
      try { process.kill(-child.pid, "SIGKILL"); } catch { child.kill("SIGKILL"); }
    };
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; stop(); }, Math.ceil(left));
    signal?.addEventListener("abort", stop, { once: true });
    child.on("error", (error: NodeJS.ErrnoException) => { failure = error.code || "spawn failed"; });
    child.on("close", (code) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", stop);
      if (signal?.aborted) return fail(new Error("tgrep cancelled."));
      if (timedOut || performance.now() >= deadline) return fail(new Error("tgrep exceeded the 30 s limit; narrow the search."));
      done({ code: failure ? null : code, clipped,
        diagnostics: failure || Buffer.concat(err).toString("utf8"), output: Buffer.concat(out).toString("utf8") });
    });
  });
}

async function runSearch(params: SearchParams, scope: string, cwd: string, signal?: AbortSignal) {
  const tail = searchArgs(params, scope);
  const deadline = performance.now() + SEARCH_TIMEOUT_MS;
  const run = (bin: "tgrep" | "rg", args: string[]) => invoke(bin, args, cwd, deadline, signal);
  const notes: string[] = [];
  let shortened = false;
  const diagnostics = (message: string, clipped: boolean) => {
    const view = truncateHead(message.trim(), { maxLines: 12, maxBytes: 2048 });
    if (view.content) notes.push(view.content);
    if (view.truncated || clipped) {
      notes.push("[tgrep] Diagnostics truncated.");
      shortened = true;
    }
  };
  const index = params.index_path ? ["--index-path", absolute(cwd, params.index_path)] : undefined;
  if (index) {
    // Status can echo paths, so don't let a path supply a readiness line.
    if (/[\r\n\u2028\u2029]/.test(index[1] + scope)) throw new Error("Invalid multiline index path or scope.");
    const status = await run("tgrep", [...index, "status", scope]);
    if (status.code !== 0 || status.clipped || !/^[ \t]*Indexing:[ \t]+complete[ \t]*\r?$/m.test(status.output)) {
      notes.push("[tgrep] Explicit index/server not ready; native rg fallback.");
      diagnostics(status.diagnostics + "\n" + status.output, status.clipped);
    }
  }
  let result: Result | undefined;
  if (!notes.length) {
    const live = await run("tgrep", [...(index ?? ["--no-index"]), ...tail]);
    if (live.code === 0 || live.code === 1) {
      notes.push(index ? "[backend=tgrep; mode=explicit-index]" : "[backend=tgrep; mode=live-scan]");
      result = live;
    } else {
      notes.push(live.code === null ? "[tgrep] Executable unavailable or killed; native rg fallback."
        : "[tgrep] Failed with exit " + live.code + "; native rg fallback follows.");
      diagnostics(live.diagnostics, live.clipped);
    }
  }
  const indexed = !!index && !!result;
  if (!result) {
    notes.push("[backend=rg-fallback; max-filesize=64M]");
    result = await run("rg", ["--max-filesize", "64M", ...tail]);
  }
  if (result.clipped) notes.push("[tgrep] Capture truncated; narrow the search.");
  if (result.code === 1) notes.push("[exit=1: no matches in searched coverage; not proof of absence]");
  diagnostics(result.diagnostics, false);
  const output = params.paths_only || params.pattern === undefined
    ? fileList(result.output, cwd, result.clipped) : shortPaths(result.output, cwd);
  return { text: notes.join("\n") + "\n" + output,
    code: result.code === 1 ? 0 : result.code, clipped: shortened || result.clipped, indexed };
}

export default function (pi: ExtensionAPI) {
  // Best-effort Pi tool-call guard, not a shell sandbox or a user command interceptor.
  pi.on("tool_call", (event) => guardBroadSearch(event));
  pi.registerTool(defineTool({
    name: "tgrep",
    label: "tgrep",
    description: "Default local literal/regex code discovery and filename glob search. Smart-case, literal by default. Uses live tgrep scans unless a ready task-owned external index_path is explicitly supplied; no startup indexing or daemon. Errors/unavailable indexes fall back to native rg with diagnostics. Default coverage excludes ignored/hidden/binary and >64MiB files. Not an authoritative absence/completeness check. Filename glob is not fuzzy search. Output capped at 400 lines or 24,000 bytes.",
    promptSnippet: "Default local code discovery via tgrep; filename globs",
    promptGuidelines: [
      "Use tgrep first for code discovery; use glob without pattern for filename discovery and read to inspect source. This user-selected default replaces FSearch.",
      "Keep native rg for exhaustive/current references, absence, excluded files, acceptance/security checks and unsupported semantics. Empty, truncated or indexed results never prove completeness.",
      "Default tgrep tool uses live scans without writes. For repeated searches, explicitly prepare a task-owned external index/server via bash; supply index_path only after verifying its root, options, ownership and readiness. Stop only servers you own; never index the whole home or start indexing at Pi launch.",
    ],
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
    parameters: Type.Object({
      pattern: Type.Optional(Type.String({ minLength: 1, description: "Content pattern; omit for filename glob search." })),
      regex: Type.Optional(Type.Boolean({ description: "Regex instead of literal; default false, smart-case." })),
      path: Type.Optional(Type.String({ description: "Scope; cwd-relative, absolute or ~/. Defaults to cwd." })),
      glob: Type.Optional(Type.String({ minLength: 1, description: "Filename glob/filter, e.g. **/*.ts or *queue*.py. Not fuzzy search." })),
      paths_only: Type.Optional(Type.Boolean({ description: "With pattern: return matching paths only, not lines." })),
      per_file: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, description: "Maximum matching lines per file, default 5. Results may be incomplete." })),
      index_path: Type.Optional(Type.String({ minLength: 1, description: "Optional ready task-owned external index with matching root/options and server. Omit for live scan; never reuse an unknown index." })),
    }),
    async execute(_id, params, signal, _update, ctx) {
      if (signal?.aborted) throw new Error("tgrep cancelled.");
      // A missing scope fails in both tgrep and rg; report it once instead of a fallback.
      const scope = absolute(ctx.cwd, params.path ?? ctx.cwd);
      if (!existsSync(scope)) throw new Error(`tgrep path not found: ${scope}. Check the path or search its parent directory.`);
      const { text, code, clipped, indexed } = await runSearch(params, scope, ctx.cwd, signal);
      if (signal?.aborted) throw new Error("tgrep cancelled.");
      const bounded = truncateHead(text, { maxBytes: 24000, maxLines: 400 });
      const exit = code === 0 ? "" : `\n[tgrep] Search failed (exit ${code ?? "killed"}); this is not a zero-match result.`;
      return {
        content: [{ type: "text", text: `${bounded.content}${bounded.truncated ? "\n[Discovery output truncated; narrow the query or use native bash/rg.]" : ""}${exit}\n[Discovery only: read source; native rg is authoritative for completeness.]` }],
        isError: code !== 0,
        details: { scope, truncated: clipped || bounded.truncated, exitCode: code, indexed },
      };
    },
  }));
}
