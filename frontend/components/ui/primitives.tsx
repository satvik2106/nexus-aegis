import { useId } from "react";
import { cn } from "@/lib/utils";

const control = "h-9 w-full rounded-lg border border-line bg-bg/60 px-3 text-fg placeholder:text-muted/60 focus:border-accent";

export function Field({ label, hint, ...props }: React.InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-xs font-medium text-muted">{label}</label>
      <input id={id} className={control} aria-describedby={hint ? `${id}-hint` : undefined} {...props} />
      {hint && <p id={`${id}-hint`} className="text-xs text-muted/80">{hint}</p>}
    </div>
  );
}

export function Select({ className, ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn(control, "w-auto", className)} {...props} />;
}

export function Card({ title, actions, className, children }: {
  title?: string; actions?: React.ReactNode; className?: string; children: React.ReactNode;
}) {
  return (
    <section className={cn("min-w-0 rounded-xl border border-line bg-surface/80 p-4", className)}>
      {(title || actions) && (
        <header className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold tracking-wide">{title}</h2>
          {actions}
        </header>
      )}
      {children}
    </section>
  );
}

export type Tone = "neutral" | "ok" | "warn" | "bad" | "accent";
const tones: Record<Tone, string> = {
  neutral: "border-line text-muted", ok: "border-ok/40 text-ok", warn: "border-warn/40 text-warn",
  bad: "border-bad/40 text-bad", accent: "border-accent/40 text-accent",
};

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: React.ReactNode }) {
  return <span className={cn("inline-flex items-center rounded-full border px-2 py-0.5 text-xs", tones[tone])}>{children}</span>;
}

export function Notice({ tone = "bad", children }: { tone?: "bad" | "ok" | "accent"; children: React.ReactNode }) {
  return <p role={tone === "bad" ? "alert" : "status"} className={cn("rounded-lg border px-3 py-2 text-sm", tones[tone])}>{children}</p>;
}
