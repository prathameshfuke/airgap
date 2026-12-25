export type FileInfo = { name: string; size: number; kind: string };
export type KbDoc = { file: string; title: string; chunks: number; pages: number; embedded: number };
export type Demo = { id: string; title: string; prompt: string; file: string | null; ready: boolean };
export type Artifact = { run_id: string; name: string; size: number; sha256: string };
export type Turn = { role: "user" | "assistant"; content: string };

export type Attempt = { target: string; blocked: boolean; error: string; ms?: number };
export type EgressTest = {
  ts: string; isolation: string; passed: boolean; audit_hash: string;
  sandbox: { interfaces: string[]; attempts: Attempt[]; error?: string }; server: Attempt;
};
export type Socket = { pid: number; local: string; remote: string | null; role: string };
export type Status = {
  endpoint: string; reachable: boolean; sandbox: string;
  models: { id: string; capabilities: string[]; installed: boolean }[];
  network: {
    state: "verified" | "untested" | "remote_inference" | "breach";
    inference_host: string; inference_local: boolean; external_bytes: number;
    external_seen: (Socket & { first_seen: string })[]; blocked_by_guard: { ts: string; host: string }[];
    sockets: Socket[]; last_test: EgressTest | null;
  };
};
export type AuditEntry = { seq: number; ts: string; run_id: string; kind: string; payload: Record<string, unknown>; hash: string };
export type AuditLog = { chain: { intact: boolean; entries: number; first_bad_entry: number | null; head: string }; entries: AuditEntry[] };

export type Cell = string | { v: string; f: string };
export type Block = { type: "heading" | "para" | "item"; text: string } | { type: "table"; rows: string[][] };
export type Preview =
  | { kind: "image" } | { kind: "none" } | { kind: "text"; text: string }
  | { kind: "sheets"; sheets: { name: string; rows: Cell[][] }[] } | { kind: "blocks"; blocks: Block[] };

export type Ev =
  | { type: "run_start"; run_id: string; prompt: string; files: string[] }
  | { type: "routing_decision"; task_type: string; model: string; reason: string; latency_ms: number; stage: string }
  | { type: "plan"; steps: string[] }
  | { type: "step"; step: number }
  | { type: "delta"; text: string }
  | { type: "progress"; text: string }
  | { type: "tool_call"; step: number; tool: string; args: Record<string, unknown>; thought: string }
  | { type: "observation"; step: number; tool: string; ok: boolean; text: string; data: Record<string, unknown> }
  | { type: "self_correction"; step: number; text: string; attempt?: number; of?: number }
  | { type: "crosscheck"; step: number; rows: { item: string; observed: string; working: string; clause: string; status: string; location: string; requires: string }[]; unread?: string[] }
  | { type: "verify"; step: number; passed: boolean; issues: string[]; files: string[] }
  | ({ type: "artifact" } & Artifact)
  | { type: "final"; text: string; verified: boolean; issues?: string[] }
  | { type: "error"; text: string }
  | { type: "done"; status: string; seconds: number; artifacts: Artifact[] }
  | { type: "ping" };

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`api/${path}`, init);
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${r.status})`);
  }
  return r.json() as Promise<T>;
}

export function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  return api<T>(path, { method: "POST", body: form });
}

export async function chat(body: { prompt: string; files: string[]; history: Turn[] }, signal: AbortSignal, onEvent: (e: Ev) => void) {
  const r = await fetch("api/chat", { method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok || !r.body) throw new Error((await r.json().catch(() => null))?.detail ?? `Request failed (${r.status})`);
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  for (let buffer = ""; ;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop()!;
    for (const p of parts) if (p.startsWith("data: ")) onEvent(JSON.parse(p.slice(6)));
  }
}

export const artifactUrl = (a: Artifact, download = false) =>
  `api/artifacts/${a.run_id}/${encodeURIComponent(a.name)}${download ? "?download=true" : ""}`;
export const size = (n: number) => (n < 1024 ? `${n} B` : n < 1 << 20 ? `${(n / 1024).toFixed(0)} KB` : `${(n / (1 << 20)).toFixed(1)} MB`);
