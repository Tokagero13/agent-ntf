// AgentBoard: reports this omp session's state to the desk board (http://agentboard.local).
// Install: copy to ~/.omp/agent/extensions/agentboard/index.ts
import { lookup } from "node:dns/promises";
import { basename } from "node:path";

// The slice of omp's extension API this file uses.
type Ctx = { agent?: { kind?: string }; cwd: string; sessionManager: { getSessionId(): string } };
type Ev = { toolName?: string; approvalId?: string };
type Pi = { on(event: string, handler: (event: Ev, ctx: Ctx) => Promise<void>): void };

const BASE = process.env.AGENTBOARD_URL ?? "http://agentboard.local";
// pc/bridge.py forwards over the USB cable; both paths get every event and the board drops the duplicate
const BRIDGE = process.env.AGENTBOARD_BRIDGE ?? "http://127.0.0.1:8765";
// Module state is shared by the main session and its subagents (the factory is rebound per session).
const pending = new Set<string>(); // approval ids waiting for the user
let main: { id: string; project: string } | undefined;

// agentboard.local answers mDNS A queries only; a dual-stack lookup stalls ~2.8 s waiting for AAAA, so resolve IPv4 ourselves.
async function boardOrigin(): Promise<string> {
	const url = new URL(BASE);
	url.hostname = (await lookup(url.hostname, { family: 4 })).address;
	return url.origin;
}

function send(state: string, timeoutMs = 3000, to = main): Promise<unknown> {
	if (!to) return Promise.resolve();
	const q = new URLSearchParams({ a: "omp", s: state, id: to.id, p: basename(to.project), t: String(Date.now()) });
	const get = (origin: string) => fetch(`${origin}/e?${q}`, { signal: AbortSignal.timeout(timeoutMs) });
	return Promise.allSettled([
		boardOrigin().then(get),
		BRIDGE ? get(BRIDGE) : Promise.resolve(),
	]);
}

export default function (pi: Pi) {
	// Remember the main session; subagent events report against it, because the user sits in front of the main one.
	const isMain = (ctx: Ctx): boolean => {
		if (ctx?.agent?.kind !== "main") return false;
		main = { id: ctx.sessionManager.getSessionId(), project: ctx.cwd };
		return true;
	};

	pi.on("agent_start", async (_e, ctx) => {
		if (isMain(ctx)) void send("working");
	});
	pi.on("tool_call", async (e, ctx) => {
		if (isMain(ctx) && e.toolName === "ask") void send("blocked");
	});
	pi.on("tool_result", async (_e, ctx) => {
		if (isMain(ctx) && pending.size === 0) void send("working");
	});
	pi.on("tool_approval_requested", async (e, ctx) => {
		isMain(ctx);
		pending.add(String(e.approvalId));
		void send("blocked");
	});
	pi.on("tool_approval_resolved", async (e, ctx) => {
		isMain(ctx);
		pending.delete(String(e.approvalId));
		if (pending.size === 0) void send("working");
	});
	pi.on("agent_end", async (_e, ctx) => {
		if (!isMain(ctx)) return;
		pending.clear();
		void send("done");
	});
	// /new and /resume switch sessions without a shutdown: end the abandoned session's row
	pi.on("session_switch", async (_e, ctx) => {
		if (ctx?.agent?.kind !== "main" || !main) return;
		const old = main;
		pending.clear();
		isMain(ctx);
		if (old.id !== main?.id) void send("end", 3000, old);
	});
	pi.on("session_shutdown", async (_e, ctx) => {
		// awaited (within omp's 2 s shutdown budget) so the request leaves before the process exits
		if (ctx?.agent?.kind === "main" && main) await send("end", 1500);
	});
}
