import { Menu, ScrollText, Shield, ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { useEffect, useState } from "react";
import { api, size, type AuditLog, type EgressTest, type Status } from "./api";
import { Modal, Tag } from "./ui";

const STATES = {
  verified: { label: "Air-gap verified", icon: ShieldCheck, cls: "bg-success text-accent-ink", text: "Models run on this network and the last egress test was blocked." },
  untested: { label: "Air-gap not tested yet", icon: ShieldQuestion, cls: "bg-paper-3 text-ink", text: "Models run on this network. Run the test to confirm nothing can get out." },
  remote_inference: { label: "Development mode, remote GPU", icon: Shield, cls: "bg-warn-soft text-warn", text: "Prompts are sent to a GPU outside this machine. Use synthetic data only." },
  breach: { label: "Egress detected", icon: ShieldAlert, cls: "bg-error text-accent-ink", text: "An outside connection was seen or the last test got through. Open the test result." },
};

const ISOLATION: Record<string, string> = {
  netns: "Linux network namespace, no network interfaces", docker: "Docker container with no network",
  seccomp: "kernel filter that refuses to open sockets", python: "Python-level block only (weakest, development use)",
};

export function TopBar({ status, model, refresh, onMenu }: { status: Status | null; model: string | null; refresh: () => void; onMenu: () => void }) {
  const [open, setOpen] = useState<"test" | "audit" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const net = status?.network;
  const state = net ? STATES[net.state] : null;
  const outside = net?.sockets.filter((s) => s.role === "EXTERNAL" || s.role === "remote inference").length ?? 0;

  async function test() {
    setBusy(true); setError(""); setOpen("test");
    try { await api<EgressTest>("audit/test-egress", { method: "POST" }); refresh(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return (
    <header className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b border-rule bg-light px-4 py-3 lg:flex-nowrap lg:px-6">
      <button type="button" onClick={onMenu} className="icon-btn lg:hidden" aria-label="Open files and runs"><Menu size={20} /></button>
      <a href="./" className="flex items-center gap-2.5 no-underline"><svg viewBox="0 0 64 64" width="26" height="26" fill="currentColor" aria-hidden><path d="M24 4H40L50.5 32H13.5ZM10.9 39H24.4L16.5 60H3ZM53.1 39H39.6L47.5 60H61Z" /></svg><span className="font-display text-lg tracking-(--tracking-display) whitespace-nowrap">Airgap</span></a>
      <p role="status" title={state?.text} className={`flex items-center gap-2 rounded-pill px-3.5 py-1.5 text-sm font-medium whitespace-nowrap ${state?.cls ?? "live bg-paper-3"}`}>
        {state && <state.icon size={16} aria-hidden />}{state?.label ?? "Connecting"}
      </p>
      <dl className="flex min-w-0 flex-1 flex-wrap justify-end gap-x-7 gap-y-1 max-lg:order-last max-lg:basis-full max-lg:justify-start max-sm:grid max-sm:grid-cols-2">
        <Reading name="Model" value={model ?? "Idle"} />
        <Reading name="Endpoint" value={status ? (status.reachable ? net!.inference_host : "Not reachable") : "Checking"} alarm={!!status && !status.reachable} />
        <Reading name="Outside sockets" value={String(outside)} alarm={net?.state === "breach"} />
        <Reading name={net?.state === "remote_inference" ? "Sent to GPU" : "External egress"} value={net ? size(net.external_bytes) : "Checking"} alarm={net?.state === "breach"} />
      </dl>
      <div className="flex items-center gap-2 max-lg:ml-auto">
        <button type="button" onClick={() => setOpen("audit")} className="btn btn-secondary"><ScrollText size={16} aria-hidden /><span className="max-sm:hidden">Audit log</span></button>
        <button type="button" onClick={test} disabled={busy} className="btn btn-secondary"><ShieldCheck size={16} aria-hidden /><span className="max-sm:hidden">{busy ? "Testing" : "Verify air-gap"}</span></button>
      </div>
      {open === "test" && (
        <Modal title="Air-gap test" onClose={() => setOpen(null)}>
          {busy ? <p>Trying to reach the internet from inside the sandbox. This takes a few seconds.</p>
            : error ? <p role="alert" className="text-error">{error}</p>
            : net?.last_test ? <TestResult test={net.last_test} status={status!} /> : <p>Loading the result.</p>}
        </Modal>
      )}
      {open === "audit" && <AuditModal onClose={() => setOpen(null)} />}
    </header>
  );
}

function Reading({ name, value, alarm }: { name: string; value: string; alarm?: boolean }) {
  return (
    <div className="min-w-0 text-sm leading-tight">
      <dt className="whitespace-nowrap text-muted">{name}</dt>
      <dd className={`max-w-44 truncate font-medium tabular-nums ${alarm ? "text-error" : ""}`} title={value}>{value}</dd>
    </div>
  );
}

function TestResult({ test, status }: { test: EgressTest; status: Status }) {
  const rows = [...test.sandbox.attempts.map((a) => ({ ...a, from: "Sandbox" })), { ...test.server, from: "Workbench server" }];
  return (
    <div className="space-y-6">
      <p className={`text-lg ${test.passed ? "text-success" : "text-error"}`}>
        {test.passed ? "Every attempt to reach the internet was blocked." : "At least one attempt got through or could not run."}
      </p>
      <div className="overflow-x-auto"><table className="data">
        <thead><tr>{["From", "Tried to reach", "Result", "What the system answered"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.from + r.target}>
            <td className="whitespace-nowrap">{r.from}</td><td>{r.target}</td>
            <td><Tag tone={r.blocked ? "ok" : "alarm"}>{r.blocked ? "Blocked" : "Connected"}</Tag></td>
            <td className="font-mono text-xs leading-relaxed [overflow-wrap:anywhere]">{r.error}</td>
          </tr>
        ))}</tbody>
      </table></div>
      {test.sandbox.error && <pre className="overflow-x-auto rounded-inner bg-paper-2 p-4 text-xs">{test.sandbox.error}</pre>}
      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
        <dt className="text-muted">Isolation</dt><dd>{ISOLATION[test.isolation] ?? test.isolation}</dd>
        <dt className="text-muted">Interfaces in sandbox</dt><dd>{test.sandbox.interfaces.join(", ") || "none"}</dd>
        <dt className="text-muted">Tested at</dt><dd>{new Date(test.ts).toLocaleString()}</dd>
        <dt className="text-muted">Audit entry</dt><dd className="font-mono text-xs break-all">{test.audit_hash}</dd>
      </dl>
      {!status.network.inference_local && (
        <p className="rounded-inner bg-warn-soft p-4 text-sm text-warn">Agent code cannot reach the network, but prompts still go to the model server at {status.network.inference_host}. Point OLLAMA_BASE_URL at this machine for a full air-gap.</p>
      )}
      <details>
        <summary className="cursor-pointer font-medium">Live sockets of the workbench ({status.network.sockets.length})</summary>
        <table className="data mt-2">
          <tbody>{status.network.sockets.map((s, i) => (
            <tr key={i}><td>{s.role}</td><td>{s.local}</td><td>{s.remote}</td></tr>
          ))}</tbody>
        </table>
      </details>
    </div>
  );
}

function AuditModal({ onClose }: { onClose: () => void }) {
  const [log, setLog] = useState<AuditLog | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<AuditLog>("audit/log").then(setLog, (e) => setError(e.message)); }, []);
  return (
    <Modal title="Audit log" onClose={onClose}>
      {error && <p role="alert" className="text-error">{error}</p>}
      {!log && !error && <p>Checking the chain.</p>}
      {log && <>
        <p className={`text-lg ${log.chain.intact ? "text-success" : "text-error"}`}>
          {log.chain.intact ? `Chain intact across ${log.chain.entries} entries.` : `Entry ${log.chain.first_bad_entry} was altered or removed.`}
        </p>
        <p className="mt-1 mb-5 text-sm text-muted">Latest hash. Note it elsewhere to prove nothing was cut from the end: <span className="font-mono text-xs break-all">{log.chain.head}</span></p>
        <ol>{log.entries.map((e) => (
          <li key={e.seq} className="border-t border-rule-2">
            <details>
              <summary className="row grid grid-cols-[3rem_1fr] gap-x-4 px-2 py-2 text-sm sm:grid-cols-[3rem_11rem_10rem_1fr]">
                <span className="tabular-nums">{e.seq}</span><span className="tabular-nums">{new Date(e.ts).toLocaleString()}</span>
                <span className="font-medium">{e.kind.replaceAll("_", " ")}</span><span className="truncate font-mono text-xs leading-5 text-muted">{e.hash.slice(0, 24)}</span>
              </summary>
              <pre className="mb-3 max-h-72 overflow-auto rounded-inner bg-paper-2 p-4 font-mono text-xs whitespace-pre-wrap">{JSON.stringify(e.payload, null, 2)}</pre>
            </details>
          </li>
        ))}</ol>
      </>}
    </Modal>
  );
}
