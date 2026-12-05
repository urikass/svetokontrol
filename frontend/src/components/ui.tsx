import type { ReactNode } from "react";

export type Tone = "neutral" | "info" | "ok" | "warn" | "bad";

export function Card({ title, children, right, className = "", pad = true }: { title?: ReactNode; children: ReactNode; right?: ReactNode; className?: string; pad?: boolean }) {
  return (
    <section className={`rounded-xl border border-line bg-panel shadow-[var(--shadow)] ${pad ? "p-5" : ""} ${className}`}>
      {(title || right) && (
        <div className={`flex flex-wrap items-center justify-between gap-2 ${pad ? "mb-4" : "px-5 pt-5 pb-3"}`}>
          <h3 className="text-[15px] font-semibold text-fg">{title}</h3>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

const TONE_TEXT: Record<Tone, string> = { neutral: "text-fg", info: "text-info", ok: "text-ok", warn: "text-warn", bad: "text-bad" };

/** Показатель. Если передан onClick — карточка кликабельная (переход в отфильтрованный список). */
export function Kpi({ label, value, hint, tone = "neutral", onClick }: { label: string; value: ReactNode; hint?: ReactNode; tone?: Tone; onClick?: () => void }) {
  const body = (
    <>
      <div className="text-[13px] text-muted">{label}</div>
      <div className={`num mt-1 text-[28px] font-semibold leading-tight ${TONE_TEXT[tone]}`}>{value}</div>
      {hint && <div className="mt-1 text-xs text-muted">{hint}</div>}
    </>
  );
  const cls = "rounded-xl border border-line bg-panel p-4 text-left shadow-[var(--shadow)]";
  if (!onClick) return <div className={cls}>{body}</div>;
  return (
    <button onClick={onClick} className={`${cls} group transition hover:border-line-strong hover:bg-subtle focus:outline-none focus-visible:ring-2 focus-visible:ring-info`}>
      {body}
      <div className="mt-2 text-xs font-medium text-muted group-hover:text-fg">Открыть список →</div>
    </button>
  );
}

const BADGE: Record<Tone, string> = {
  neutral: "bg-neutral-bg text-neutral border-neutral-line",
  info: "bg-info-bg text-info border-info-line",
  ok: "bg-ok-bg text-ok border-ok-line",
  warn: "bg-warn-bg text-warn border-warn-line",
  bad: "bg-bad-bg text-bad border-bad-line",
};

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: Tone }) {
  return <span className={`inline-flex items-center whitespace-nowrap rounded-md border px-2 py-0.5 text-xs font-medium ${BADGE[tone]}`}>{children}</span>;
}

export function Btn({ children, onClick, tone = "primary", disabled, type = "button", size = "md" }: { children: ReactNode; onClick?: () => void; tone?: "primary" | "ghost" | "danger"; disabled?: boolean; type?: "button" | "submit"; size?: "sm" | "md" }) {
  const c = {
    primary: "bg-primary text-primary-fg hover:bg-primary-hover",
    ghost: "border border-line bg-panel text-fg hover:bg-subtle",
    danger: "border border-bad-line bg-bad-bg text-bad hover:brightness-95",
  }[tone];
  const s = size === "sm" ? "px-2.5 py-1 text-[13px]" : "px-3.5 py-2 text-sm";
  return (
    <button type={type} disabled={disabled} onClick={onClick} className={`inline-flex items-center gap-1.5 rounded-lg font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${s} ${c}`}>
      {children}
    </button>
  );
}

export function Note({ children, tone = "neutral" }: { children: ReactNode; tone?: Tone }) {
  return <div className={`rounded-lg border px-3 py-2 text-[13px] leading-relaxed ${BADGE[tone]}`}>{children}</div>;
}

/** Переключатель-сегменты (фильтры, режимы). */
export function Segmented<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: readonly (readonly [T, ReactNode])[] }) {
  return (
    <div className="inline-flex flex-wrap gap-1 rounded-lg border border-line bg-subtle p-1">
      {options.map(([v, l]) => (
        <button key={v} onClick={() => onChange(v)}
          className={`rounded-md px-3 py-1 text-[13px] font-medium transition ${value === v ? "bg-panel text-fg shadow-[var(--shadow)] ring-1 ring-line" : "text-muted hover:text-fg"}`}>
          {l}
        </button>
      ))}
    </div>
  );
}

/** Свёрнутый по умолчанию блок. */
export function Spoiler({ title, children, defaultOpen = false }: { title: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  return (
    <details open={defaultOpen} className="group rounded-xl border border-line bg-panel">
      <summary className="flex cursor-pointer select-none items-center justify-between px-5 py-3 text-sm font-medium text-muted hover:text-fg">
        {title}
        <span className="transition group-open:rotate-90">›</span>
      </summary>
      <div className="border-t border-line px-5 py-4">{children}</div>
    </details>
  );
}

export const inputCls = "rounded-lg border border-line bg-panel px-2.5 py-1.5 text-sm text-fg outline-none focus:border-line-strong focus:ring-2 focus:ring-info/20";

export function Modal({ open, onClose, children, title }: { open: boolean; onClose: () => void; children: ReactNode; title?: ReactNode }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/50 p-6" onClick={onClose}>
      <div className="w-full max-w-5xl rounded-xl border border-line bg-panel p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between gap-3">
          <h3 className="text-lg font-semibold text-fg">{title}</h3>
          <button onClick={onClose} aria-label="Закрыть" className="rounded-md px-2 text-2xl leading-none text-muted hover:bg-subtle hover:text-fg">×</button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Loading() {
  return <div className="py-10 text-center text-sm text-muted">Загрузка…</div>;
}

export function useErr() {
  return (e: unknown) => alert(e instanceof Error ? e.message : String(e));
}

/* Небольшие иконки (без эмодзи) */
export const Icon = {
  sun: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>,
  moon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></svg>,
  lock: <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>,
  upload: <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M12 16V4M7 9l5-5 5 5" /><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" /></svg>,
};

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="8" fill="var(--primary)" />
      <path d="M11 9h10M16 9v4" stroke="var(--primary-fg)" strokeWidth="2.2" strokeLinecap="round" />
      <path d="M10.5 13h11l-2 4h-7z" fill="var(--brand)" />
      <path d="M16 18v7" stroke="var(--primary-fg)" strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  );
}
