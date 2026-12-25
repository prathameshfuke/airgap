import { X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

export function Modal({ title, wide, onClose, children }: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => ref.current?.showModal(), []);
  return (
    <dialog ref={ref} onClose={onClose} onClick={(e) => e.target === ref.current && ref.current.close()} aria-label={title}
      className={`m-auto max-h-[90vh] overflow-hidden rounded-card bg-paper text-ink shadow-cast ${wide ? "w-[min(1120px,94vw)]" : "w-[min(880px,94vw)]"}`}>
      <div className="flex max-h-[90vh] flex-col">
        <div className="flex items-center justify-between gap-4 py-5 pr-5 pl-8">
          <h2 className="truncate text-xl">{title}</h2>
          <button type="button" onClick={() => ref.current?.close()} className="icon-btn" aria-label="Close"><X size={18} /></button>
        </div>
        <div className="min-h-0 overflow-y-auto px-8 pb-8">{children}</div>
      </div>
    </dialog>
  );
}

const TONES = {
  ok: "bg-success-soft text-success", warn: "bg-warn-soft text-warn", alarm: "bg-error-soft text-error",
  accent: "bg-accent-soft text-accent-hi", quiet: "bg-paper-3 text-ink-2",
};
export type Tone = keyof typeof TONES;

export function Tag({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`inline-flex items-center gap-1.5 rounded-pill px-2.5 py-0.5 text-sm font-medium whitespace-nowrap ${TONES[tone]}`}>{children}</span>;
}
