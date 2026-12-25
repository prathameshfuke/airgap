import { ChartLine, Download, FileCode, FileText, Maximize2, Presentation, Sheet, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import { api, artifactUrl, size, type Artifact, type Block, type Cell, type Preview } from "./api";
import { Modal } from "./ui";

const KIND: Record<string, [LucideIcon, string]> = {
  docx: [FileText, "Word"], xlsx: [Sheet, "Excel"], pptx: [Presentation, "PowerPoint"], png: [ChartLine, "Image"], csv: [Sheet, "CSV"], py: [FileCode, "Python"],
};
const ORDER = Object.keys(KIND);
const ext = (n: string) => n.split(".").pop()!.toLowerCase();

export default function Deliverables({ items, running }: { items: Artifact[]; running: boolean }) {
  const sorted = [...items].sort((a, b) => ORDER.indexOf(ext(a.name)) - ORDER.indexOf(ext(b.name)));
  const [picked, setPicked] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const current = sorted.find((a) => a.name === picked) ?? sorted[0];
  return (
    <aside aria-label="Files made by this run" className="flex min-h-0 flex-col border-t border-rule bg-paper-2 lg:border-t-0 lg:border-l">
      <h2 className="px-6 pt-6 pb-3 text-lg">Deliverables</h2>
      {!sorted.length && <p className="px-6 text-muted">{running ? "Files appear here as soon as they are made." : "This run made no files."}</p>}
      <ul className="max-h-[38%] shrink-0 overflow-y-auto px-3">{sorted.map((a) => {
        const [Icon, kind] = KIND[ext(a.name)] ?? [FileText, "File"];
        return (
          <li key={a.name} className="row flex items-center gap-1 pr-2" aria-current={a === current}>
            <button type="button" onClick={() => setPicked(a.name)} aria-pressed={a === current} className="flex min-w-0 flex-1 items-center gap-3 rounded-[10px] px-3 py-2 text-left">
              <Icon size={20} aria-hidden className="shrink-0 text-accent" />
              <span className="min-w-0"><span className="block truncate font-medium">{a.name}</span><span className="text-sm text-muted">{kind}, {size(a.size)}</span></span>
            </button>
            <a href={artifactUrl(a, true)} className="icon-btn" aria-label={`Download ${a.name}`} title="Download"><Download size={17} /></a>
          </li>
        );
      })}</ul>
      {current && <>
        <div className="relative mx-6 mt-4 min-h-[24rem] flex-1 overflow-auto rounded-inner bg-light shadow-card lg:min-h-0"><View key={current.sha256} item={current} /></div>
        <div className="flex items-center justify-between gap-3 px-6 py-4">
          <p className="truncate text-sm text-muted" title={`SHA-256 ${current.sha256}, recorded in the audit log`}>SHA-256 {current.sha256.slice(0, 16)}</p>
          <button type="button" onClick={() => setOpen(true)} className="btn btn-secondary"><Maximize2 size={15} aria-hidden />Full view</button>
        </div>
      </>}
      {open && current && <Modal wide title={current.name} onClose={() => setOpen(false)}><div className="rounded-inner bg-light"><View item={current} /></div></Modal>}
    </aside>
  );
}

function View({ item }: { item: Artifact }) {
  const [p, setP] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Preview>(`artifacts/${item.run_id}/${encodeURIComponent(item.name)}/preview`).then(setP, (e) => setError(e.message)); }, [item]);
  if (error) return <p role="alert" className="p-6 text-error">{error}</p>;
  if (!p) return <div className="space-y-3 p-6" role="status" aria-label={`Opening ${item.name}`}>{[60, 90, 80, 40].map((w) => <div key={w} className="live h-4 rounded-pill bg-paper-3" style={{ width: `${w}%` }} />)}</div>;
  if (p.kind === "image") return <img src={artifactUrl(item)} alt={item.name} className="w-full" />;
  if (p.kind === "none") return <p className="p-6 text-muted">No preview for this type. Download it to open.</p>;
  if (p.kind === "text") return ext(item.name) === "md"
    ? <div className="prose p-6"><Markdown>{p.text}</Markdown></div>
    : <pre className="p-6 font-mono text-xs leading-relaxed whitespace-pre-wrap">{p.text}</pre>;
  if (p.kind === "blocks") return <div className="space-y-3 p-6 text-sm">{p.blocks.map((b, i) => <DocBlock key={i} b={b} />)}</div>;
  return <div className="space-y-8 p-6">{p.sheets.map((s) => (
    <section key={s.name}>
      <h3 className="mb-2">{s.name}</h3>
      <Grid rows={s.rows} />
      {s.rows.flat().some((c) => typeof c === "object") && <p className="mt-2 text-sm text-muted">Shaded cells are live formulas. Hover to read them.</p>}
    </section>
  ))}</div>;
}

function DocBlock({ b }: { b: Block }) {
  if (b.type === "table") return <Grid rows={b.rows} />;
  if (b.type === "heading") return <h3 className="pt-3">{b.text}</h3>;
  if (b.type === "item") return <p className="grid grid-cols-[1rem_1fr] before:content-['–']">{b.text}</p>;
  return <p className="whitespace-pre-wrap">{b.text}</p>;
}

function Grid({ rows }: { rows: Cell[][] }) {
  return (
    <div className="overflow-x-auto"><table className="border-collapse text-sm tabular-nums"><tbody>
      {rows.map((r, i) => <tr key={i}>{r.map((c, j) => (
        <td key={j} title={typeof c === "object" ? c.f : undefined}
          className={`border border-rule px-2.5 py-1.5 align-top whitespace-pre-wrap ${r.length > 3 && typeof c === "string" && c.length > 24 ? "min-w-44" : ""} ${typeof c === "object" ? "bg-accent-soft" : ""}`}>{typeof c === "object" ? c.v : c}</td>
      ))}</tr>)}
    </tbody></table></div>
  );
}
