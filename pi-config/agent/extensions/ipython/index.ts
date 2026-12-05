/**
 * Unharnessed's `ipython` tool for everyday Pi use (local kernel, no containers).
 *
 * Port of Unharnessed's tool (crates/uh-core/src/tools/ipython.rs; kernel protocol v3 from
 * unharnessed-runtime/src/rlm/repl.md, commit in SOURCE). Same bootstrap cell, result text and
 * `[bash-done pid:N exit:M]` completion notices as Unharnessed, and its core.md is a system prompt
 * section (`<unharnessed>`) while the tool is active.
 *
 * Local additions:
 * - every cell first passes megai-action-boundary's classifier over the shell commands visible in
 *   the Python source (gate.mjs); risky ones need a UI confirmation, blocked ones never run;
 * - interactive modes never hold a run open for background jobs: a completion notice that becomes
 *   due while the agent is idle starts a turn (`sendMessage` + `triggerTurn`), like Unharnessed;
 *   print/json mode keeps the batch wait at the settle boundary so one-shot runs see the result;
 * - rpc hosts (T3 Code) only show work done inside a run, and a turn the extension starts later
 *   never reaches them: there core.md's "end the turn" rule becomes "await in the turn", and a run
 *   that tries to settle while a bash() job still runs is continued with a visible reminder
 *   (HOLD_NUDGES_IN_A_ROW in a row without a cell, HOLD_NUDGES_MAX per run), so the host keeps
 *   showing it as working. Only jobs started in the current run hold it: a server deliberately
 *   left running from an earlier request does not hold every later run.
 *   PI_IPYTHON_HOLD_TURN=1/0 forces this on/off in any mode;
 * - tool text is capped at OUTPUT_CAP_CHARS (tail kept). Unharnessed applies no cap.
 *
 * Kernel: PI_IPYTHON_PYTHON or ~/.pi/agent/uh-kernel/venv/bin/python.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { createInterface } from "node:readline";
import { Type } from "typebox";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gateDecision } from "./gate.mjs";

const KERNEL_PYTHON = process.env.PI_IPYTHON_PYTHON ?? join(homedir(), ".pi/agent/uh-kernel/venv/bin/python");
const BOUNDARY_DIR = join(homedir(), ".pi/agent/extensions/megai-action-boundary");
const HERE = dirname(fileURLToPath(import.meta.url));
const OUTPUT_CAP_CHARS = 100_000;
const NOTICE_BATCH_MS = 2 * 60 * 1000;
const INTERRUPT_GRACE_MS = 15_000;
// Nudges in a row with no ipython cell in between; a cell (await/poll) is progress and resets it.
const HOLD_NUDGES_IN_A_ROW = 3;
// Hard ceiling per run, so a job polled forever cannot keep a run open without end.
const HOLD_NUDGES_MAX = 30;
const END_TURN_RULE = /^- .*end the turn and wait for the notification.*$/m;
const HOLD_TURN_RULE =
	"- This host shows only work done inside the turn, and a turn ended with a running job is never resumed visibly. Keep long jobs (tests, builds, lock waits) in the turn: `await handle` in a cell (the user can stop it from the UI), or poll `.poll()`/`.tail()` across cells. Never end the turn while a `bash()` job you started for this request still runs (a long-lived server the user asked to keep is the exception: say so), and never end it with a promise to continue later. Do not use `sleep` loops.";

/** core.md for the session: in hold mode the end-the-turn rule becomes the await-in-the-turn rule. */
export function promptFor(coreMd: string, holdTurn: boolean): string {
	if (!holdTurn) return coreMd;
	if (END_TURN_RULE.test(coreMd)) return coreMd.replace(END_TURN_RULE, HOLD_TURN_RULE);
	// core.md was reworded: drop any bullet that still says to end the turn, then add the rule.
	const kept = coreMd.replace(/^- .*\bend (?:the|your) turn\b.*\n?/gim, "").trimEnd();
	return `${kept}\n\n${HOLD_TURN_RULE}`;
}
const BASH_ACTIVITY_MIME = "application/vnd.unharnessed.bash-activity+json";
const IMAGE_MIME_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];

// Verbatim from crates/uh-core/src/kernel/bootstrap/runtime_code.rs (no Python skills).
const BOOTSTRAP_CODE = `import asyncio
import os as _unharnessed_os

_unharnessed_os.environ["NO_COLOR"] = "1"

try:
    import rlm as _unharnessed_rlm_module
    bash = _unharnessed_rlm_module.bash
    import rlm.mcp as mcp
except Exception as _unharnessed_rlm_error:
    _UNHARNESSED_RLM_IMPORT_ERROR = str(_unharnessed_rlm_error)

    def bash(command):
        raise RuntimeError(
            "unharnessed-runtime is not installed in this kernel. "
            f"Import error: {_UNHARNESSED_RLM_IMPORT_ERROR}"
        )
`;

const KERNEL_RESET_NOTICE =
	"<ipython_kernel_reset>\nThe Python kernel was restarted after a previous interrupted cell kept running. Variables, imports, async tasks, and open resources from before the restart are no longer available; recreate them before using them.\n</ipython_kernel_reset>";

interface CellState {
	id: string;
	stdout: string;
	stderr: string;
	background: string;
	result?: string;
	error?: { ename: string; evalue: string; traceback: string[] };
	attachments: Array<{ mimeType: string; data: string }>;
	status?: "ok" | "error";
	onStream?: (chunk: string) => void;
	resolve: (s: CellState) => void;
	reject: (e: Error) => void;
}

interface Notice {
	pid: number;
	command: string;
	exitCode: number;
	timeoutSeconds?: number;
	at: number;
}

class Kernel {
	private proc?: ChildProcess;
	private starting?: Promise<void>;
	private cells = new Map<string, CellState>();
	private seq = 0;
	private orphanOutput = "";
	private activeCell?: string;
	readonly activities = new Map<string, boolean>();
	onActivityStart?: (id: string) => void;
	notices: Notice[] = [];
	private waiters: Array<() => void> = [];
	restartedSinceLastCall = false;
	everStarted = false;
	stats = { cells: 0, kernelStarts: 0, wakes: 0 };

	private changed() {
		const w = this.waiters;
		this.waiters = [];
		for (const f of w) f();
	}

	private nextChange(ms: number): Promise<void> {
		return new Promise((resolve) => {
			const timer = setTimeout(resolve, Math.max(0, ms));
			this.waiters.push(() => {
				clearTimeout(timer);
				resolve();
			});
		});
	}

	get alive() {
		return !!this.proc && this.proc.exitCode === null && !this.proc.killed;
	}

	private send(obj: unknown) {
		this.proc?.stdin?.write(JSON.stringify(obj) + "\n");
	}

	async ensure(): Promise<void> {
		if (this.alive) return;
		if (!this.starting) {
			this.starting = this.start().finally(() => {
				this.starting = undefined;
			});
		}
		return this.starting;
	}

	cwd = process.cwd();
	onNotice?: () => void;

	private async start(): Promise<void> {
		if (!existsSync(KERNEL_PYTHON)) {
			throw new Error(`ipython kernel not found at ${KERNEL_PYTHON}. Install it (see ~/.pi/agent/extensions/ipython/README.md) or set PI_IPYTHON_PYTHON.`);
		}
		if (this.everStarted) this.restartedSinceLastCall = true;
		this.everStarted = true;
		this.stats.kernelStarts++;
		// Own process group, so a hard kill reaches the kernel's children as well.
		const proc = spawn(KERNEL_PYTHON, ["-m", "rlm.repl"], {
			cwd: this.cwd,
			env: { ...process.env, NO_COLOR: "1" },
			stdio: ["pipe", "pipe", "pipe"],
			detached: true,
		});
		this.proc = proc;
		proc.stdin!.on("error", () => {});
		let stderrTail = "";
		proc.stderr!.on("data", (d) => {
			stderrTail = (stderrTail + d.toString()).slice(-4000);
		});
		const ready = new Promise<void>((resolve, reject) => {
			const timer = setTimeout(() => reject(new Error(`kernel did not become ready: ${stderrTail}`)), 120_000);
			const rl = createInterface({ input: proc.stdout! });
			rl.on("line", (line) => {
				let ev: any;
				try {
					ev = JSON.parse(line);
				} catch {
					return;
				}
				if (ev.event === "ready") {
					clearTimeout(timer);
					resolve();
					return;
				}
				this.onEvent(ev);
			});
			proc.on("exit", (code) => {
				clearTimeout(timer);
				reject(new Error(`kernel exited (${code}): ${stderrTail}`));
				const err = new Error(`Python kernel exited (code ${code}). ${stderrTail.trim()}`);
				for (const c of this.cells.values()) c.reject(err);
				this.cells.clear();
				this.activities.clear();
				this.changed();
			});
		});
		await ready;
		const boot = await this.run(BOOTSTRAP_CODE);
		if (boot.status === "error") {
			throw new Error(`kernel bootstrap failed: ${boot.error?.traceback.join("\n") ?? ""}`);
		}
	}

	private onEvent(ev: any) {
		switch (ev.event) {
			case "stdout":
			case "stderr": {
				const cell = ev.id ? this.cells.get(ev.id) : undefined;
				if (cell) {
					if (ev.event === "stdout") cell.stdout += ev.text;
					else cell.stderr += ev.text;
					cell.onStream?.(ev.text);
				} else {
					const active = this.activeCell ? this.cells.get(this.activeCell) : undefined;
					if (active) active.background += ev.text;
					else this.orphanOutput = (this.orphanOutput + ev.text).slice(-OUTPUT_CAP_CHARS);
				}
				break;
			}
			case "result": {
				const cell = this.cells.get(ev.id);
				if (cell) cell.result = ev.text;
				break;
			}
			case "error": {
				const cell = ev.id ? this.cells.get(ev.id) : undefined;
				if (cell) cell.error = { ename: ev.ename, evalue: ev.evalue, traceback: ev.traceback ?? [] };
				break;
			}
			case "display": {
				const data = ev.data ?? {};
				const activity = data[BASH_ACTIVITY_MIME];
				if (activity && typeof activity.id === "string") {
					if (activity.active && !this.activities.get(activity.id)) this.onActivityStart?.(activity.id);
					this.activities.set(activity.id, !!activity.active);
					if (!activity.active) this.activities.delete(activity.id);
					this.changed();
					this.onNotice?.();
				}
				const cell = ev.id ? this.cells.get(ev.id) : undefined;
				if (cell) {
					for (const mime of IMAGE_MIME_TYPES) {
						if (typeof data[mime] === "string") cell.attachments.push({ mimeType: mime, data: data[mime] });
					}
				}
				break;
			}
			case "host_request": {
				const data = ev.data ?? {};
				if (data.type === "bash.completed") {
					this.notices.push({
						pid: data.pid,
						command: data.command,
						exitCode: data.exitCode,
						timeoutSeconds: data.timeoutSeconds,
						at: Date.now(),
					});
					this.send({ type: "host_reply", id: ev.id, data: { status: "ok", result: {} } });
					this.changed();
					this.onNotice?.();
				} else if (data.type === "bash.consumed") {
					this.notices = this.notices.filter((n) => !(n.pid === data.pid && n.command === data.command));
					this.changed();
				} else {
					this.send({
						type: "host_reply",
						id: ev.id,
						data: { status: "error", error: { message: `unsupported host request ${data.type}` } },
					});
				}
				break;
			}
			case "done": {
				const cell = this.cells.get(ev.id);
				if (cell) {
					cell.status = ev.status;
					this.cells.delete(ev.id);
					if (this.activeCell === ev.id) this.activeCell = undefined;
					cell.resolve(cell);
				}
				break;
			}
		}
	}

	run(code: string, onStream?: (chunk: string) => void): Promise<CellState> {
		const id = `cell-${++this.seq}`;
		return new Promise((resolve, reject) => {
			const cell: CellState = { id, stdout: "", stderr: "", background: "", attachments: [], onStream, resolve, reject };
			cell.background = this.orphanOutput;
			this.orphanOutput = "";
			this.cells.set(id, cell);
			this.activeCell = id;
			this.send({ type: "execute", id, code });
		});
	}

	interrupt(id?: string) {
		this.send(id ? { type: "interrupt", id } : { type: "interrupt" });
	}

	/** Graceful shutdown lets the kernel's atexit hook stop its bash() jobs; then hard-kill the group. */
	kill(): Promise<void> {
		const p = this.proc;
		this.proc = undefined;
		this.notices = [];
		this.activities.clear();
		if (!p || p.exitCode !== null) return Promise.resolve();
		return new Promise((resolve) => {
			const hard = setTimeout(() => {
				try {
					if (p.pid) process.kill(-p.pid, "SIGKILL");
				} catch {}
				resolve();
			}, 5000);
			hard.unref();
			p.once("exit", () => {
				clearTimeout(hard);
				resolve();
			});
			try {
				p.stdin?.end(JSON.stringify({ type: "shutdown" }) + "\n");
			} catch {}
		});
	}

	/** Notices due now: immediately when no command still runs, else after the batch window. */
	takeDue(): Notice[] {
		const oldest = this.notices[0];
		if (!oldest || (this.commandRunning && Date.now() < oldest.at + NOTICE_BATCH_MS)) return [];
		const due = this.notices;
		this.notices = [];
		this.stats.wakes++;
		return due;
	}

	/** Milliseconds until the pending notices become due, or undefined when none are pending. */
	msUntilDue(): number | undefined {
		const oldest = this.notices[0];
		if (!oldest) return undefined;
		return this.commandRunning ? Math.max(0, oldest.at + NOTICE_BATCH_MS - Date.now()) : 0;
	}

	get commandRunning(): boolean {
		for (const active of this.activities.values()) if (active) return true;
		return false;
	}

	/** How many of `ids` are still running. */
	runningOf(ids: Iterable<string>): number {
		let n = 0;
		for (const id of ids) if (this.activities.get(id)) n++;
		return n;
	}

	/**
	 * At the settle boundary: wait until a notice is due (immediately when no command is still
	 * running, otherwise after the 2-minute batch window), or until nothing can wake the session.
	 */
	async takeWake(deadline: number): Promise<Notice[]> {
		for (;;) {
			const now = Date.now();
			const oldest = this.notices[0];
			if (oldest && (!this.commandRunning || now >= oldest.at + NOTICE_BATCH_MS)) {
				const due = this.notices;
				this.notices = [];
				this.stats.wakes++;
				return due;
			}
			if (!oldest && !this.commandRunning) return [];
			if (now >= deadline) return [];
			const until = oldest ? Math.min(deadline, oldest.at + NOTICE_BATCH_MS) : deadline;
			await this.nextChange(until - now);
		}
	}
}

function formatText(c: CellState): string {
	let text = c.stdout;
	const add = (s: string) => {
		text += (text ? "\n" : "") + s;
	};
	if (c.stderr) add(c.stderr);
	if (c.result !== undefined) add(c.result);
	if (c.status === "error" && c.error) add(c.error.traceback.join("\n"));
	if (c.background) add(`[background output (unattributed)]\n${c.background}`);
	return text;
}

function capOutput(text: string): string {
	if (text.length <= OUTPUT_CAP_CHARS) return text;
	const dropped = text.length - OUTPUT_CAP_CHARS;
	return `[Output truncated: the first ${dropped} of ${text.length} characters were dropped. Keep large data in variables and print only what you need.]\n${text.slice(-OUTPUT_CAP_CHARS)}`;
}

export default function (pi: ExtensionAPI) {
	const kernel = new Kernel();
	const deadline = Number(process.env.PI_IPYTHON_DEADLINE_EPOCH_MS ?? Date.now() + 8 * 3600 * 1000);
	const coreMd = readFileSync(join(HERE, "core.md"), "utf8").trim();
	const CORE_SECTION = "unharnessed";
	let lastCtx: any;
	let interactive = false;
	// rpc hosts (T3 Code): keep background work inside the visible run.
	let holdTurn = false;
	let holdNudges = 0;
	let holdTotal = 0;
	let cellsAtNudge = -1;
	// bash() jobs started since the last settled run; only these hold the turn.
	const runJobs = new Set<string>();
	kernel.onActivityStart = (id) => runJobs.add(id);
	let wakeTimer: ReturnType<typeof setTimeout> | undefined;

	// Load the boundary's classifier. No boundary installed: no gate. Installed but unloadable:
	// fail closed, the same way the boundary treats a decision it cannot make.
	let classify: ((e: unknown) => { risk: string; category: string }) | undefined;
	let classifyError: string | undefined;
	let blockReasonFor: ((category: string) => string) | undefined;
	const classifyReady = existsSync(join(BOUNDARY_DIR, "boundary.mjs"))
		? import(pathToFileURL(join(BOUNDARY_DIR, "boundary.mjs")).href).then(
				(m) => {
					classify = m.classify;
					if (typeof m.blockReason === "function") blockReasonFor = m.blockReason;
					if (typeof classify !== "function") classifyError = "boundary.mjs has no classify()";
				},
				(e) => {
					classifyError = String(e?.message ?? e);
				},
			)
		: Promise.resolve();

	const noticeMessage = (notices: Notice[]) => ({
		customType: "async_bash_completion",
		content: notices
			.map((n) => `[bash-done pid:${n.pid} exit:${n.exitCode}]\n\nCommand: ${JSON.stringify(n.command)}`)
			.join("\n\n"),
		display: true,
		details: notices.map((n) => ({ pid: n.pid, command: n.command, exitCode: n.exitCode, timeoutSeconds: n.timeoutSeconds })),
	});

	const holdMessage = (running: number) => ({
		customType: "async_bash_running",
		content: `[bash-running count:${running}]\n\n${running} bash() job(s) started for this request are still running. This host shows only work done inside the turn, so do not end it yet: await the job handle in a cell (or check it with .poll()/.tail()), then report the result. If the job is a long-lived server you meant to keep, stop it or say so explicitly.`,
		display: true,
		details: { running },
	});

	// Interactive wake: deliver due notices to an idle session; a busy one picks them up at settle.
	const scheduleWake = () => {
		if (!interactive) return;
		if (wakeTimer) clearTimeout(wakeTimer);
		wakeTimer = undefined;
		const ms = kernel.msUntilDue();
		if (ms === undefined) return;
		wakeTimer = setTimeout(() => {
			wakeTimer = undefined;
			if (!lastCtx?.isIdle?.()) return;
			const due = kernel.takeDue();
			if (due.length) pi.sendMessage(noticeMessage(due), { triggerTurn: true, deliverAs: "followUp" });
			else scheduleWake();
		}, ms + 50);
		wakeTimer.unref?.();
	};
	kernel.onNotice = scheduleWake;

	pi.on("session_start", async (_event, ctx) => {
		lastCtx = ctx;
		interactive = ctx.mode === "tui" || ctx.mode === "rpc";
		const holdEnv = process.env.PI_IPYTHON_HOLD_TURN;
		holdTurn = holdEnv === "1" ? true : holdEnv === "0" ? false : ctx.mode === "rpc";
		kernel.cwd = ctx.cwd ?? process.cwd();
	});

	pi.on("before_agent_start", async (event: any, ctx) => {
		lastCtx = ctx;
		const opts = event.systemPromptOptions;
		const tools: string[] = opts?.selectedTools ?? pi.getActiveTools();
		if (!tools.includes("ipython") || !coreMd) return;
		const prompt = promptFor(coreMd, holdTurn);
		// Add core.md as a prompt section. Returning `systemPrompt` would freeze the whole
		// prompt (Pi's forceSystemPrompt), and every later extension that edits
		// systemPromptOptions, megai-lean-prompt above all, would silently do nothing.
		if (opts && opts.forceSystemPrompt === undefined) {
			opts.sections = { ...(opts.sections ?? {}), [CORE_SECTION]: prompt };
			return;
		}
		return { systemPrompt: `${event.systemPrompt}\n\n${prompt}` };
	});

	pi.on("tool_call", async (event: any, ctx) => {
		if (event.toolName !== "ipython") return;
		await classifyReady;
		if (classifyError) {
			return { block: true, reason: `ipython blocked: the action boundary could not load (${classifyError}). Fix ~/.pi/agent/extensions/megai-action-boundary first.` };
		}
		if (!classify) return;
		const code = String(event.input?.code ?? "");
		const d = gateDecision(code, classify);
		if (d.risk === "normal") return;
		if (d.risk === "block") {
			const commands = d.commands.join(" | ").slice(0, 300);
			if (blockReasonFor) return { block: true, reason: `${blockReasonFor(d.category)} (${d.category}: ${commands})` };
			return { block: true, reason: `Broad process stop blocked (${d.category}): ${commands}. Stop only the exact blocking process with kill <PID>; do not retry.` };
		}
		const subject = d.commands.join("\n").slice(0, 1024);
		let approved = false;
		if (ctx?.hasUI && typeof ctx.ui?.confirm === "function" && !/[\x00-\x08\x0b-\x1f\x7f]/.test(subject)) {
			try {
				approved = (await ctx.ui.confirm("Approve risky ipython cell?", `${d.category}: ipython\n${subject}`)) === true;
			} catch {}
		}
		if (!approved) {
			return { block: true, reason: `Risky ipython cell not approved (${d.category}): ${subject.slice(0, 300)}. Request explicit interactive approval. No automatic retry.` };
		}
	});

	pi.registerTool({
		name: "ipython",
		label: "ipython",
		description: "Run Python code in the persistent REPL.",
		promptSnippet: "ipython - persistent Python REPL for code, state, and bash() orchestration",
		executionMode: "sequential",
		parameters: Type.Object({
			code: Type.String({ description: "Python code to run." }),
		}),
		async execute(_toolCallId, params, signal, onUpdate, ctx) {
			const code = (params as { code: string }).code;
			if (ctx) lastCtx = ctx;
			await kernel.ensure();
			let restarted = kernel.restartedSinceLastCall;
			kernel.restartedSinceLastCall = false;
			kernel.stats.cells++;
			const started = Date.now();
			const cellPromise = kernel.run(code, (chunk) =>
				onUpdate?.({ content: [{ type: "text", text: chunk }], details: { status: "ok" } }),
			);
			let aborted = false;
			const onAbort = () => {
				aborted = true;
				kernel.interrupt();
				setTimeout(() => {
					if (aborted) kernel.kill();
				}, INTERRUPT_GRACE_MS).unref();
			};
			signal?.addEventListener("abort", onAbort, { once: true });
			let cell: CellState;
			try {
				cell = await cellPromise;
			} catch (e) {
				signal?.removeEventListener("abort", onAbort);
				throw e;
			} finally {
				aborted = false;
			}
			signal?.removeEventListener("abort", onAbort);
			let text = formatText(cell);
			if (restarted) text = text ? `${KERNEL_RESET_NOTICE}\n\n${text}` : KERNEL_RESET_NOTICE;
			const content: any[] = [{ type: "text", text: capOutput(text) }];
			for (const a of cell.attachments) content.push({ type: "image", data: a.data, mimeType: a.mimeType });
			const isError = cell.status === "error";
			const details = {
				status: cell.status ?? "ok",
				kernelRestarted: restarted,
				durationMs: Date.now() - started,
				errorEname: cell.error?.ename,
			};
			if (isError) {
				// Pi marks a tool result as an error when execute throws; keep the full text visible.
				const err = new Error(capOutput(text) || cell.error?.ename || "error");
				(err as any).details = details;
				throw err;
			}
			return { content, details };
		},
	});

	pi.on("agent_before_settle", async (event, ctx) => {
		lastCtx = ctx;
		if (!kernel.everStarted) return;
		// Interactive: take what is due now; later notices wake the idle session (scheduleWake).
		// One-shot print/json runs: wait here, or the process would exit before jobs finish.
		const notices = interactive ? kernel.takeDue() : await kernel.takeWake(deadline);
		if (interactive) scheduleWake();
		if (notices.length > 0) {
			return { entries: [...(event.entries ?? []), { type: "custom_message", ...noticeMessage(notices) }], continue: true };
		}
		if (!holdTurn || event.continue || ctx?.hasPendingMessages?.()) return;
		const running = kernel.runningOf(runJobs);
		if (running === 0) return;
		if (kernel.stats.cells !== cellsAtNudge) holdNudges = 0;
		if (holdNudges >= HOLD_NUDGES_IN_A_ROW || holdTotal >= HOLD_NUDGES_MAX) return;
		holdNudges++;
		holdTotal++;
		cellsAtNudge = kernel.stats.cells;
		return { entries: [...(event.entries ?? []), { type: "custom_message", ...holdMessage(running) }], continue: true };
	});

	pi.on("agent_settled", async () => {
		holdNudges = 0;
		holdTotal = 0;
		cellsAtNudge = -1;
		runJobs.clear();
	});

	pi.on("session_shutdown", async () => {
		if (wakeTimer) clearTimeout(wakeTimer);
		await kernel.kill();
	});
}
