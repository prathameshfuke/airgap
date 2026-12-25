import { FileText, Image, Plus, Sheet, Trash2, Upload as UploadIcon } from "lucide-react";
import { useRef, useState } from "react";
import { api, size, upload, type FileInfo, type KbDoc } from "./api";

export type RunItem = { title: string; state: "running" | "done" | "open" | "failed" };
type Props = {
  files: FileInfo[]; attached: string[]; docs: KbDoc[]; runs: RunItem[]; shown: number | null; show: (i: number | null) => void;
  toggle: (name: string) => void; refresh: () => void; onError: (m: string) => void;
};
const KIND: Record<string, string> = { image: "Image", scanned_pdf: "Scanned PDF", text_pdf: "PDF", sheet: "Spreadsheet", document: "Document", unreadable: "Cannot be read" };
const STATE = { running: ["Running", "text-accent"], done: ["Checked", "text-success"], open: ["Has open points", "text-warn"], failed: ["Not completed", "text-error"] } as const;

export default function Sidebar({ files, attached, docs, runs, shown, show, toggle, refresh, onError }: Props) {
  async function remove(path: string, name: string) {
    if (!confirm(`Remove ${name}? This cannot be undone.`)) return;
    try { await api(path, { method: "DELETE" }); refresh(); } catch (e) { onError((e as Error).message); }
  }
  return (
    <div className="flex flex-col gap-8 p-4">
      <button type="button" onClick={() => show(null)} className="btn btn-secondary w-full"><Plus size={18} aria-hidden />New request</button>

      {runs.length > 0 && <section>
        <h2 className="mb-1 px-3 text-title">Runs</h2>
        <ul>{runs.map((r, i) => (
          <li key={i}>
            <button type="button" onClick={() => show(i)} aria-current={shown === i} className="row w-full px-3 py-2 text-left">
              <span className="line-clamp-2 text-sm leading-snug font-medium">{r.title}</span>
              <span className={`text-sm ${STATE[r.state][1]}`}>{STATE[r.state][0]}</span>
            </button>
          </li>
        )).reverse()}</ul>
      </section>}

      <section>
        <Head title="Files"><Upload label="Upload files" path="files" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.docx,.xlsx,.csv,.txt,.md"
          done={(names) => { refresh(); names.forEach((n) => !attached.includes(n) && toggle(n)); }} onError={onError} /></Head>
        {files.length ? <ul>{files.map((f) => (
          <li key={f.name} className="row group flex items-start gap-2 py-2 pr-1 pl-3">
            <input id={`f-${f.name}`} type="checkbox" className="mt-0.5 size-4 accent-accent" checked={attached.includes(f.name)} onChange={() => toggle(f.name)} />
            <label htmlFor={`f-${f.name}`} className="min-w-0 flex-1 cursor-pointer text-sm">
              <span className="block truncate font-medium" title={f.name}>{f.name}</span>
              <span className="flex items-center gap-1.5 text-muted"><KindIcon kind={f.kind} />{KIND[f.kind] ?? f.kind}, {size(f.size)}</span>
            </label>
            <Remove label={`Delete ${f.name}`} onClick={() => remove(`files/${encodeURIComponent(f.name)}`, f.name)} />
          </li>
        ))}</ul> : <p className="px-3 text-sm text-muted">Upload a report, drawing or spreadsheet, then tick it to use it in a request.</p>}
      </section>

      <section>
        <Head title="Knowledge base"><Upload label="Add an SOP or manual" path="kb" accept=".pdf,.docx,.txt,.md" done={refresh} onError={onError} /></Head>
        {docs.length ? <ul>{docs.map((d) => (
          <li key={d.file} className="row group flex items-start gap-2 py-2 pr-1 pl-3">
            <a href={`api/kb/${encodeURIComponent(d.file)}/file`} target="_blank" rel="noreferrer" className="min-w-0 flex-1 text-sm no-underline">
              <span className="line-clamp-2 leading-snug font-medium">{d.title}</span>
              <span className="text-muted">{d.chunks} passages{d.embedded < d.chunks ? ", keyword search only" : ""}</span>
            </a>
            <Remove label={`Remove ${d.title}`} onClick={() => remove(`kb/${encodeURIComponent(d.file)}`, d.title)} />
          </li>
        ))}</ul> : <p className="px-3 text-sm text-muted">Add SOPs and manuals so answers can cite them.</p>}
      </section>
    </div>
  );
}

function KindIcon({ kind }: { kind: string }) {
  const Icon = kind === "image" ? Image : kind === "sheet" ? Sheet : FileText;
  return <Icon size={14} aria-hidden className="shrink-0" />;
}

function Head({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="mb-1 flex items-center justify-between pr-1 pl-3"><h2 className="text-title">{title}</h2>{children}</div>;
}

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return <button type="button" onClick={onClick} aria-label={label} title={label} className="icon-btn opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"><Trash2 size={15} /></button>;
}

export function Upload({ label, path, accept, done, onError }: { label: string; path: string; accept: string; done: (names: string[]) => void; onError: (m: string) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  async function send(list: FileList | null) {
    if (!list?.length) return;
    setBusy(true);
    const ok: string[] = [];
    for (const f of list) {
      try { await upload(path, f); ok.push(f.name); } catch (e) { onError(`${f.name}: ${(e as Error).message}`); }
    }
    if (ref.current) ref.current.value = "";
    setBusy(false);
    done(ok);
  }
  return <>
    <input ref={ref} type="file" multiple hidden accept={accept} onChange={(e) => send(e.target.files)} />
    <button type="button" disabled={busy} onClick={() => ref.current?.click()} aria-label={busy ? "Reading the file" : label} title={label} className={`icon-btn ${busy ? "live" : ""}`}><UploadIcon size={16} /></button>
  </>;
}
