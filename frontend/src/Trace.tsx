import { BookOpen, Check, Eye, FileText, FolderOpen, ListChecks, RotateCcw, Route, Ruler, ScanText, ShieldCheck, Terminal, TriangleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Ev } from "./api";
import { Tag, type Tone } from "./ui";

export type Run = { prompt: string; files: string[]; events: Ev[]; live: string; progress: string; running: boolean };
type Of<T extends Ev["type"]> = Extract<Ev, { type: T }>;
type Check = Of<"crosscheck">["rows"][number];

const TOOL: Record<string, [LucideIcon, string]> = {
  ocr_extract_pdf: [ScanText, "Read the document"], vision_inspect_image: [Eye, "Looked at the image"], search_local_kb: [BookOpen, "Searched the knowledge base"],
  run_python_sandbox: [Terminal, "Ran Python in the sandbox"], list_workspace_files: [FolderOpen, "Listed the files"], read_workspace_file: [FileText, "Read a file"],
};
const TASK: Record<string, string> = {
  coding_calc: "coding and calculation", doc_drafting_rag: "document drafting", multimodal_vision: "reading images", kb_research: "knowledge base research",
};
const STATUS: Record<string, [string, Tone]> = { CRITICAL: ["Critical", "alarm"], MAJOR: ["Major", "warn"], ACTION: ["Action required", "warn"], OK: ["Within limit", "ok"] };
const ALLOWED: Record<string, string> = { "<": "at least", "<=": "above", ">": "at most", ">=": "below" };

/** "11.4 - 10.8 = 0.6, which is < 1.0" -> the reading, how it was worked out, and what the clause allows. */
function parts(r: Check) {
  const m = r.working.match(/^(?:([^;]*) = )?([^;,]+), (?:which is|not) ([<>=]+) ([^;]+)/);
  if (!m) return { reading: r.working, sum: "", limit: "" };
  return { reading: m[2], sum: m[1] ?? "", limit: m[3] === "==" ? "none allowed" : `${ALLOWED[m[3]] ?? m[3]} ${m[4]}` };
}

function Checks({ rows }: { rows: Check[] }) {
  return (
    <div className="overflow-x-auto"><table className="data min-w-[36rem]">
      <thead><tr>{["Where", "Reading", "Allowed", "Clause", "Status"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => {
        const p = parts(r);
        return (
          <tr key={i}>
            <td><span className="font-medium whitespace-nowrap">{r.item}</span><span className="block text-muted">{r.location}</span></td>
            <td><span className="text-lg leading-none">{p.reading}</span><span className="mt-1 block text-muted">{p.sum || r.observed}</span></td>
            <td className="whitespace-nowrap">{p.limit}</td>
            <td title={r.requires}>{r.clause}</td>
            <td><Tag tone={STATUS[r.status]?.[1] ?? "quiet"}>{STATUS[r.status]?.[0] ?? r.status}</Tag></td>
          </tr>);
      })}</tbody>
    </table></div>
  );
}

function CrossCheck({ e }: { e: Of<"crosscheck"> }) {
  const failed = e.rows.filter((r) => r.status !== "OK"), fine = e.rows.filter((r) => r.status === "OK");
  return (
    <section className="mt-10">
      <h2 className="text-xl">{!e.rows.length ? "No reading could be compared" : failed.length ? `${failed.length} readings outside their limits` : "Every reading is within its limit"}</h2>
      <p className="mt-2 mb-4 text-muted">{e.rows.length > 0 && `${e.rows.length} comparisons with your SOPs, `}calculated by code and not judged by the model.</p>
      {failed.length > 0 && <Checks rows={failed} />}
      {fine.length > 0 && <More label={`${fine.length} within limits`}><Checks rows={fine} /></More>}
      {!!e.unread?.length && <Points items={e.unread} />}
    </section>
  );
}

function Points({ items }: { items: string[] }) {
  return <ul className="mt-3 list-disc space-y-1 rounded-inner bg-warn-soft py-3 pr-4 pl-8 text-sm text-warn">{items.map((x) => <li key={x}>{x}</li>)}</ul>;
}

function More({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="mt-2">
      <summary className="w-fit rounded-pill py-1 text-sm text-muted hover:text-ink">{label}</summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

const Raw = ({ text }: { text: string }) => <pre className="max-h-80 overflow-auto rounded-inner bg-paper-2 p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap">{text}</pre>;

const NODE: Record<Tone, string> = { ok: "bg-success-soft text-success", warn: "bg-warn-soft text-warn", alarm: "bg-error-soft text-error", accent: "bg-accent-soft text-accent-hi", quiet: "bg-paper-3 text-ink-2" };

function Step({ icon: Icon, tone = "quiet", title, live, children }: { icon: LucideIcon; tone?: Tone; title: ReactNode; live?: boolean; children?: ReactNode }) {
  return (
    <li className="relative grid grid-cols-[36px_minmax(0,1fr)] gap-4 pb-6 before:absolute before:top-10 before:bottom-1 before:left-[17.5px] before:w-px before:bg-rule last:before:hidden">
      <span className={`grid size-9 place-items-center rounded-pill ${NODE[tone]} ${live ? "live" : ""}`}><Icon size={17} aria-hidden /></span>
      <div className="min-w-0 pt-1.5"><p className="font-medium">{title}</p><div className="text-sm text-muted">{children}</div></div>
    </li>
  );
}

function summary(e: Of<"observation">): string {
  const d = e.data;
  if (!e.ok) return e.text.trim().split("\n").pop()!.slice(0, 220);
  if (Array.isArray(d.hits)) return d.hits.length ? `${d.hits.length} passages found` : "Nothing found";
  if (e.tool === "run_python_sandbox") return `Finished in ${(Number(d.duration_ms) / 1000).toFixed(1)} s with no network`;
  if (d.pages) return `${d.pages} page${d.pages === 1 ? "" : "s"} read`;
  return "Done";
}

function ToolStep({ e, obs, progress }: { e: Of<"tool_call">; obs?: Of<"observation">; progress: string }) {
  const [icon, name] = TOOL[e.tool] ?? [Terminal, e.tool];
  const code = typeof e.args?.code === "string" ? e.args.code : null;
  const arg = Array.isArray(e.args?.queries) ? e.args.queries.join(", ") : e.args?.query ?? e.args?.file;
  const hits = Array.isArray(obs?.data.hits) ? (obs.data.hits as { citation: string }[]) : [];
  return (
    <Step icon={icon} tone={!obs ? "accent" : obs.ok ? "quiet" : "alarm"} live={!obs} title={name}>
      {arg ? <p className="text-ink-2 [overflow-wrap:anywhere]">{String(arg)}</p> : null}
      <p className={obs && !obs.ok ? "text-error" : ""}>{obs ? summary(obs) : progress || "Working"}</p>
      {hits.length > 0 && <More label="Passages"><ul className="space-y-1">{hits.map((h) => <li key={h.citation}>{h.citation}</li>)}</ul></More>}
      {code && <More label="Code"><Raw text={code} /></More>}
      {obs && !hits.length && <More label="Output"><Raw text={obs.text} /></More>}
    </Step>
  );
}

function stepFor(e: Ev, run: Run): ReactNode {
  switch (e.type) {
    case "routing_decision": return <Step icon={Route} tone="accent" title={<>Routed to <span className="text-accent-hi">{e.model}</span></>}><p>For {TASK[e.task_type] ?? e.task_type}: {e.reason}. Decided in {e.latency_ms} ms.</p></Step>;
    case "plan": return <Step icon={ListChecks} title="Planned the work"><ol className="list-decimal space-y-0.5 pl-4">{e.steps.map((s, j) => <li key={j}>{s.replace(/^\s*(step\s*)?\d+[.:)]\s*/i, "")}</li>)}</ol></Step>;
    case "tool_call": return <ToolStep e={e} progress={run.progress} obs={run.events.find((o): o is Of<"observation"> => o.type === "observation" && o.step === e.step)} />;
    case "crosscheck": {
      const n = e.rows.filter((r) => r.status !== "OK").length;
      return <Step icon={Ruler} tone={n ? "alarm" : "ok"} title="Compared every reading with its limit"><p>{e.rows.length} comparisons, {n} outside</p></Step>;
    }
    case "self_correction": return <Step icon={RotateCcw} tone="warn" title={`Corrected itself${e.attempt ? `, attempt ${e.attempt} of ${e.of}` : ""}`}><p>{e.text}</p></Step>;
    case "verify": return <Step icon={e.passed ? ShieldCheck : TriangleAlert} tone={e.passed ? "ok" : "alarm"} title={e.passed ? "Opened the files and checked them" : "Sent back for correction"}>
      {e.passed ? <p>{e.files.join(", ") || "No files were requested."}</p> : <ul className="list-disc space-y-1 pl-4">{e.issues.map((x) => <li key={x}>{x}</li>)}</ul>}
    </Step>;
    default: return null;
  }
}

export default function Trace({ run, title }: { run: Run; title: string }) {
  const find = <T extends Ev["type"]>(type: T) => run.events.findLast((e): e is Of<T> => e.type === type);
  const final = find("final"), error = find("error"), done = find("done"), check = find("crosscheck");
  const observed = new Set(run.events.flatMap((e) => (e.type === "observation" ? [e.step] : [])));
  const call = find("tool_call");
  const waiting = !!call && !observed.has(call.step);
  const steps = run.events.map((e, i) => ({ i, node: stepFor(e, run) })).filter((s) => s.node);

  return (
    <article className="mx-auto max-w-[860px] px-6 py-10 lg:px-10">
      <h1 className="max-w-[28ch] text-3xl">{title}</h1>
      {title !== run.prompt && <p className="mt-3 max-w-[68ch] text-ink-2">{run.prompt}</p>}
      {run.files.length > 0 && <p className="mt-3 flex items-center gap-2 text-sm text-muted"><FileText size={15} aria-hidden />{run.files.join(", ")}</p>}

      {error && <p role="alert" className="mt-8 rounded-inner bg-error-soft p-4 text-error">{error.text}</p>}
      {final && (
        <section className="mt-8">
          <div className="mb-4 flex flex-wrap items-center gap-3">
            {final.verified ? <Tag tone="ok"><Check size={15} aria-hidden />Checks passed</Tag> : <Tag tone="warn"><TriangleAlert size={15} aria-hidden />Finished with open points</Tag>}
            {done && <span className="text-sm text-muted tabular-nums">{done.seconds} s</span>}
          </div>
          {!final.verified && <><p className="font-medium">Resolve these before using the files.</p><Points items={final.issues ?? []} /></>}
          <div className="prose mt-4 max-w-[68ch]"><Markdown remarkPlugins={[remarkGfm]}>{final.text}</Markdown></div>
        </section>
      )}
      {check && <CrossCheck e={check} />}

      <section className="mt-10">
        <h2 className="mb-5 text-xl">{run.running ? "Working on it" : "How it was done"}</h2>
        <ol aria-live="polite">
          {steps.map((s) => <Slot key={s.i}>{s.node}</Slot>)}
          {run.running && !waiting && (
            <Step icon={Terminal} tone="accent" live title={run.progress || (/^\s*[{[]/.test(run.live) ? "Planning" : run.live ? "Writing" : "Thinking")}>
              {run.live && !run.progress && !/^\s*[{[]/.test(run.live) && <pre className="mt-1 max-h-56 overflow-hidden font-mono text-xs leading-relaxed whitespace-pre-wrap">{run.live.split("\n").slice(-12).join("\n")}</pre>}
            </Step>
          )}
        </ol>
      </section>
    </article>
  );
}
const Slot = ({ children }: { children: ReactNode }) => <>{children}</>;
