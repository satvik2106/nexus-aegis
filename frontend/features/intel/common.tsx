"use client";

import type { UseQueryResult } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { errorMessage } from "@/components/form";
import { Badge, Notice, type Tone } from "@/components/ui/primitives";
import { SimulationLabel } from "@/features/telemetry/components";
import { ConnectSimulator, useSimulation } from "@/features/telemetry/connect";
import { useLiveTelemetry } from "@/features/telemetry/live";
import { cn } from "@/lib/utils";

export const SEVERITY_TONE: Record<string, Tone> = { critical: "bad", high: "bad", medium: "warn", low: "neutral", info: "neutral", unknown: "neutral" };
export const STATUS_TONE: Record<string, Tone> = {
  open: "bad", investigating: "warn", mitigated: "accent", resolved: "ok",
  queued: "neutral", running: "warn", awaiting_approval: "accent", completed: "ok", failed: "bad",
  pending: "accent", approved: "ok", rejected: "bad",
  tested: "accent", pending_approval: "accent", deployed: "ok", rolled_back: "warn", draft: "neutral",
};

export const label = (value: string) => value.replaceAll("_", " ");
export const when = (iso: string) => new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const pct = (v: number) => `${Math.round(v * 100)}%`;

export const Severity = ({ value }: { value: string }) => <Badge tone={SEVERITY_TONE[value] ?? "neutral"}>{value}</Badge>;
export const State = ({ value }: { value: string }) => <Badge tone={STATUS_TONE[value] ?? "neutral"}>{label(value)}</Badge>;

/** Every data view says whether it is loading, failed or simply empty. */
export function Loaded<T>({ query, empty, children }: {
  query: UseQueryResult<T>; empty?: string; children: (data: T) => React.ReactNode;
}) {
  if (query.error) return <Notice>{errorMessage(query.error)}</Notice>;
  if (query.data === undefined) return <p className="text-muted">Loading…</p>;
  if (empty && Array.isArray(query.data) && query.data.length === 0) return <p className="text-muted">{empty}</p>;
  return <>{children(query.data)}</>;
}

export function Page({ title, subtitle, actions, needsSimulator, children }: {
  title: string; subtitle?: string; actions?: React.ReactNode; needsSimulator?: boolean; children: React.ReactNode;
}) {
  const simulation = useSimulation();
  const connected = !!simulation.data?.connected;
  useLiveTelemetry(connected);
  if (needsSimulator && !simulation.data) return <p className="text-muted">Loading…</p>;
  if (needsSimulator && !connected) return <ConnectSimulator />;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-3"><h1 className="text-lg font-semibold">{title}</h1>{connected && <SimulationLabel />}</div>
          {subtitle && <p className="mt-0.5 max-w-3xl text-xs text-muted">{subtitle}</p>}
        </div>
        {actions}
      </div>
      {children}
    </div>
  );
}

export function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead><tr className="border-b border-line text-muted">{head.map((h) => <th key={h} className="py-2 pr-3 font-medium">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-line">{children}</tbody>
      </table>
    </div>
  );
}

export function Meter({ value, tone = "accent", label: text }: { value: number; tone?: "accent" | "ok" | "warn" | "bad"; label: string }) {
  const color = { accent: "bg-accent", ok: "bg-ok", warn: "bg-warn", bad: "bg-bad" }[tone];
  return (
    <div role="meter" aria-label={text} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)} className="h-1.5 w-full rounded bg-bg">
      <div className={cn("h-1.5 rounded", color)} style={{ width: `${Math.min(100, Math.max(0, value * 100))}%` }} />
    </div>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: readonly T[]; value: T; onChange: (t: T) => void }) {
  return (
    <div role="tablist" className="flex flex-wrap gap-1 border-b border-line">
      {tabs.map((t) => (
        <button key={t} role="tab" aria-selected={value === t} onClick={() => onChange(t)}
          className={cn("-mb-px cursor-pointer border-b-2 px-3 py-2 text-sm capitalize", value === t ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg")}>
          {label(t)}
        </button>
      ))}
    </div>
  );
}

/** Keeps the selected item in the URL so it can be linked and survives a reload. */
export function useParam(path: string, name: string) {
  const router = useRouter();
  return (value: string) => router.replace(`${path}?${name}=${encodeURIComponent(value)}`);
}
