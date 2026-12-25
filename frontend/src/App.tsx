import { ArrowUp, FileText, Square, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, chat, type Artifact, type Demo, type Ev, type FileInfo, type KbDoc, type Status, type Turn } from "./api";
import Deliverables from "./Deliverables";
import Sidebar, { type RunItem, Upload } from "./Sidebar";
import { TopBar } from "./Sovereignty";
import Trace, { type Run } from "./Trace";

function apply(run: Run, e: Ev): Run {
  if (e.type === "ping") return run;
  if (e.type === "delta") return { ...run, live: run.live + e.text };
  if (e.type === "progress") return { ...run, progress: e.text };
  if (e.type === "step") return { ...run, live: "", progress: "" };
  return { ...run, live: e.type === "routing_decision" ? run.live : "", events: [...run.events, e], running: run.running && e.type !== "done" };
}

function state(r: Run): RunItem["state"] {
  const final = r.events.findLast((e) => e.type === "final");
  if (r.running) return "running";
  if (final?.type !== "final" || r.events.some((e) => e.type === "done" && e.status !== "completed")) return "failed";
  return final.verified ? "done" : "open";
}

export default function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [files, setFiles] = useState<FileInfo[]>([]);
  const [docs, setDocs] = useState<KbDoc[]>([]);
  const [demos, setDemos] = useState<Demo[]>([]);
  const [attached, setAttached] = useState<string[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [shown, setShown] = useState<number | null>(null);  // null is the start screen
  const [menu, setMenu] = useState(false);
  const [followUp, setFollowUp] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const busy = runs.at(-1)?.running ?? false;
  const run = shown === null ? undefined : runs[shown];

  const refreshStatus = useCallback(() => { api<Status>("status").then(setStatus, () => setStatus(null)); }, []);
  const refresh = useCallback(() => {
    api<FileInfo[]>("files").then(setFiles, (e) => setError(e.message));
    api<KbDoc[]>("kb").then(setDocs, (e) => setError(e.message));
  }, []);
  useEffect(() => {
    refresh(); refreshStatus();
    api<Ev[][]>("runs?limit=10").then((past) => {
      const old = past.flatMap((events) => {
        const start = events.find((e) => e.type === "run_start");
        return start?.type === "run_start" ? [{ prompt: start.prompt, files: start.files, events, live: "", progress: "", running: false }] : [];
      });
      setRuns((now) => [...old, ...now]);
      setShown((n) => (n === null ? null : n + old.length));
    }, (e) => setError(e.message));
    api<Demo[]>("demos").then(setDemos, (e) => setError(e.message));
    const t = setInterval(refreshStatus, 4000);
    return () => clearInterval(t);
  }, [refresh, refreshStatus]);

  // Follow the newest step unless the reader has scrolled up. A finished run opens at its result.
  const running = run?.running ?? false;
  useEffect(() => {
    const el = scroller.current;
    if (running && el && el.scrollHeight - el.scrollTop - el.clientHeight < 260) el.scrollTop = el.scrollHeight;
  }, [runs, running]);
  useEffect(() => { if (!running) scroller.current?.scrollTo(0, 0); }, [shown, running]);

  const update = (fn: (r: Run) => Run) => setRuns((rs) => rs.map((r, i) => (i === rs.length - 1 ? fn(r) : r)));

  async function send() {
    const text = prompt.trim();
    if (!text || busy) return;
    const last = run?.events.find((e) => e.type === "final");
    const history: Turn[] = followUp && run && last?.type === "final" ? [{ role: "user", content: run.prompt }, { role: "assistant", content: last.text }] : [];
    const chosen = attached.filter((n) => files.some((f) => f.name === n));
    setRuns((rs) => [...rs, { prompt: text, files: chosen, events: [], live: "", progress: "", running: true }]);
    setShown(runs.length); setFollowUp(false); setPrompt(""); setError("");
    abort.current = new AbortController();
    try { await chat({ prompt: text, files: chosen, history }, abort.current.signal, (e) => update((r) => apply(r, e))); }
    catch (e) {
      const stopped = (e as Error).name === "AbortError";
      update((r) => ({ ...r, events: [...r.events, { type: "error", text: stopped ? "You stopped this run." : `Connection lost: ${(e as Error).message}` }] }));
    } finally { update((r) => ({ ...r, running: false })); refreshStatus(); }
  }

  async function loadDemo(d: Demo) {
    try {
      await api(`demos/${d.id}/load`, { method: "POST" });
      refresh(); setAttached(d.file ? [d.file] : []); setPrompt(d.prompt);
      scroller.current?.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) { setError((e as Error).message); }
  }

  const artifacts = new Map<string, Artifact>();
  for (const e of run?.events ?? []) if (e.type === "artifact") artifacts.set(e.name, e);
  const route = busy ? runs.at(-1)!.events.findLast((e) => e.type === "routing_decision") : undefined;
  const ready = attached.filter((n) => files.some((f) => f.name === n));

  const title = (r: Run) => demos.find((d) => d.prompt === r.prompt)?.title ?? r.prompt;
  const show = (i: number | null) => { setShown(i); setFollowUp(false); setMenu(false); };
  const attach = (names: string[]) => { refresh(); setAttached((a) => [...new Set([...a, ...names])]); };
  const finished = !!run && !run.running && run.events.some((e) => e.type === "final");

  const composer = (
    <form className="rounded-card bg-light p-2 shadow-card outline-focus focus-within:outline-2" onSubmit={(e) => { e.preventDefault(); send(); }}>
      {ready.length > 0 && <ul className="flex flex-wrap gap-2 px-2 pt-2">{ready.map((n) => (
        <li key={n} className="flex max-w-full items-center gap-1.5 rounded-pill bg-accent-soft pl-3 text-sm text-accent-hi"><FileText size={14} aria-hidden /><span className="truncate">{n}</span>
          <button type="button" onClick={() => setAttached((a) => a.filter((x) => x !== n))} aria-label={`Leave out ${n}`} className="icon-btn text-accent-hi"><X size={14} /></button></li>
      ))}</ul>}
      <textarea name="request" aria-label="Request" value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={run ? 2 : 3}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
        placeholder="Describe the work and the file you want back" className="block w-full resize-none bg-transparent px-4 py-3 outline-none placeholder:text-muted" />
      <div className="flex items-center gap-3 px-1 pb-1">
        <Upload label="Upload files" path="files" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.docx,.xlsx,.csv,.txt,.md" done={attach} onError={setError} />
        {finished && <label className="flex items-center gap-2 text-sm text-ink-2"><input type="checkbox" className="size-4 accent-accent" checked={followUp} onChange={(e) => setFollowUp(e.target.checked)} />Follow up on this run</label>}
        {busy
          ? <button type="button" onClick={() => abort.current?.abort()} className="btn btn-stop ml-auto"><Square size={14} aria-hidden />Stop</button>
          : <button type="submit" disabled={!prompt.trim()} className="btn btn-primary ml-auto">Run<ArrowUp size={16} aria-hidden /></button>}
      </div>
    </form>
  );

  return (
    <div className="flex min-h-full flex-col lg:h-full">
      <TopBar status={status} refresh={refreshStatus} model={route?.type === "routing_decision" ? route.model : null} onMenu={() => setMenu((m) => !m)} />
      <div className={`grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] ${run ? "lg:grid-cols-[17rem_minmax(0,1fr)_minmax(22rem,32vw)]" : "lg:grid-cols-[17rem_minmax(0,1fr)]"}`}>
        <nav aria-label="Runs, files and knowledge base" className={`min-h-0 overflow-y-auto border-r border-rule bg-paper-2 ${menu ? "" : "max-lg:hidden"}`}>
          <Sidebar {...{ files, attached, docs, shown, show, refresh }} runs={runs.map((r) => ({ title: title(r), state: state(r) }))} onError={setError}
            toggle={(n) => setAttached((a) => (a.includes(n) ? a.filter((x) => x !== n) : [...a, n]))} />
        </nav>
        <main className="relative flex min-h-[70vh] flex-col lg:min-h-0">
          {error && <p role="alert" className="mx-6 mt-4 flex items-center justify-between gap-3 rounded-inner bg-error-soft py-1 pr-1 pl-4 text-error">{error}<button type="button" onClick={() => setError("")} className="icon-btn text-error" aria-label="Dismiss error"><X size={16} /></button></p>}
          <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
            {run ? <Trace key={shown} run={run} title={title(run)} /> : (
              <div className="mx-auto max-w-[920px] px-6 pt-[max(4vh,2.5rem)] pb-16 lg:px-10">
                <h1 className="max-w-none text-[2.75rem] max-sm:text-3xl">What do you need prepared?</h1>
                <p className="lead mt-4 mb-8 text-ink-2">Add a report, a drawing or a calculation. You get back a finished file, checked against your own SOPs.</p>
                {composer}
                {demos.length > 0 && <section className="mt-14">
                  <h2 className="mb-5 text-xl">Start from a demo task</h2>
                  <ul className="grid gap-5 sm:grid-cols-2">{demos.map((d) => (
                    <li key={d.id}>
                      <button type="button" disabled={busy || !d.ready} onClick={() => loadDemo(d)} title={d.ready ? d.prompt : "Run python -m scripts.seed_demo_data first"}
                        className="group block w-full overflow-hidden rounded-inner bg-light text-left shadow-card transition-transform duration-(--dur-short) ease-out hover:-translate-y-0.5 active:translate-y-0 disabled:opacity-55">
                        <img src={`./tasks/${d.id}.webp`} alt="" width="880" height="440" className="aspect-2/1 w-full object-cover" />
                        <span className="block px-5 py-4 font-medium">{d.title}</span>
                      </button>
                    </li>
                  ))}</ul>
                </section>}
              </div>
            )}
          </div>
          {run && <div className="mx-auto w-full max-w-[860px] px-6 pb-6 lg:px-10">{composer}</div>}
        </main>
        {run && <Deliverables key={shown} items={[...artifacts.values()]} running={run.running} />}
      </div>
    </div>
  );
}
