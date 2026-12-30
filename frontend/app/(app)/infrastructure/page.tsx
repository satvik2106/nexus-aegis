"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Notice, Select } from "@/components/ui/primitives";
import { ConnectSimulator, useSimulation } from "@/features/telemetry/connect";
import { SimulationLabel, StatusBadge, TrendChart } from "@/features/telemetry/components";
import { fmt } from "@/features/telemetry/format";
import { useLiveTelemetry } from "@/features/telemetry/live";
import { Topology } from "@/features/telemetry/topology";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { LogEntry, Point, Service, SpanEntry, TraceSummary } from "@/types/api";

const LEVEL = { info: "text-muted", warning: "text-warn", error: "text-bad" };

/** Upstream = what calls this service (affected if it fails). Downstream = what it relies on. */
function relations(services: Service[], key: string) {
  const callers = (k: string) => services.filter((s) => s.depends_on.includes(k)).map((s) => s.key);
  const reach = (start: string, next: (k: string) => string[]) => {
    const seen = new Set<string>(); const stack = next(start);
    while (stack.length) { const k = stack.pop()!; if (!seen.has(k)) { seen.add(k); stack.push(...next(k)); } }
    return [...seen];
  };
  const deps = (k: string) => services.find((s) => s.key === k)?.depends_on ?? [];
  return { upstream: reach(key, callers), downstream: reach(key, deps) };
}

function TraceView({ traceId, names, onClose }: { traceId: string; names: Record<string, string>; onClose: () => void }) {
  const spans = useQuery({ queryKey: ["trace", traceId], queryFn: () => api<SpanEntry[]>(`/traces/${traceId}`) });
  const list = spans.data ?? [];
  const start = Math.min(...list.map((s) => Date.parse(s.ts)));
  const total = Math.max(1, ...list.map((s) => Date.parse(s.ts) - start + s.duration_ms));
  return (
    <Card title={`Trace ${traceId.slice(0, 12)}…`} actions={<Button variant="ghost" size="sm" onClick={onClose}>Close</Button>}>
      {spans.error && <Notice>{errorMessage(spans.error)}</Notice>}
      <ul className="space-y-1.5">
        {list.map((s) => (
          <li key={s.span_id} className="grid grid-cols-[minmax(0,10rem)_1fr_4.5rem] items-center gap-3 text-xs">
            <span className="truncate" title={s.name}>{names[s.service_key] ?? s.service_key}<span className="block truncate text-muted">{s.name}</span></span>
            <div className="relative h-3 rounded bg-bg">
              <div className={cn("absolute h-3 rounded", s.ok ? "bg-accent" : "bg-bad")}
                style={{ left: `${((Date.parse(s.ts) - start) / total) * 100}%`, width: `${Math.max(0.8, (s.duration_ms / total) * 100)}%` }} />
            </div>
            <span className={cn("text-right tabular-nums", !s.ok && "text-bad")}>{fmt.ms(s.duration_ms)}{!s.ok && " ✕"}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Inspector({ services, selected }: { services: Service[]; selected: string }) {
  const service = services.find((s) => s.key === selected)!;
  const names = Object.fromEntries(services.map((s) => [s.key, s.name]));
  const [level, setLevel] = useState("");
  const [failedOnly, setFailedOnly] = useState(false);
  const [trace, setTrace] = useState<string | null>(null);
  const metrics = useQuery({ queryKey: ["metrics", selected], queryFn: () => api<Point[]>(`/metrics?service_key=${selected}&minutes=15`) });
  const logs = useQuery({ queryKey: ["logs", selected, level], queryFn: () => api<LogEntry[]>(`/logs?service_key=${selected}&limit=40${level && `&level=${level}`}`) });
  const traces = useQuery({ queryKey: ["traces", selected, failedOnly], queryFn: () => api<TraceSummary[]>(`/traces?service_key=${selected}&limit=10&failed_only=${failedOnly}`) });
  const { upstream, downstream } = relations(services, selected);
  const m = service.latest;

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><h2 className="text-base font-semibold">{service.name}</h2><p className="text-xs text-muted">{service.kind} · last seen {service.last_seen_at ? fmt.time(service.last_seen_at) : "never"}</p></div>
          <StatusBadge status={service.status} />
        </div>
        <dl className="mt-4 grid grid-cols-3 gap-3 text-xs sm:grid-cols-6">
          {([["CPU", fmt.num(m?.cpu_percent) + "%"], ["Memory", fmt.mb(m?.memory_mb)], ["Requests", fmt.rate(m?.request_rate)],
            ["Errors", fmt.pct(m?.error_rate)], ["p50", fmt.ms(m?.latency_p50_ms)], ["p95", fmt.ms(m?.latency_p95_ms)]] as const).map(([k, v]) => (
            <div key={k}><dt className="text-muted">{k}</dt><dd className="mt-0.5 text-sm font-medium tabular-nums">{v}</dd></div>
          ))}
        </dl>
        <div className="mt-4 grid gap-3 text-xs sm:grid-cols-2">
          <div><p className="mb-1 text-muted">Depends on (downstream)</p><div className="flex flex-wrap gap-1">{downstream.length ? downstream.map((k) => <Badge key={k}>{names[k]}</Badge>) : <span className="text-muted">nothing</span>}</div></div>
          <div><p className="mb-1 text-muted">Affected if it fails (upstream)</p><div className="flex flex-wrap gap-1">{upstream.length ? upstream.map((k) => <Badge key={k} tone="warn">{names[k]}</Badge>) : <span className="text-muted">nothing</span>}</div></div>
        </div>
      </Card>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <TrendChart title="p95 latency" data={metrics.data ?? []} field="latency_p95_ms" format={fmt.ms} />
        <TrendChart title="Error rate" data={metrics.data ?? []} field="error_rate" format={(v) => fmt.pct(v, 0)} />
        <TrendChart title="Memory" data={metrics.data ?? []} field="memory_mb" format={fmt.mb} />
      </div>
      {trace && <TraceView traceId={trace} names={names} onClose={() => setTrace(null)} />}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Logs" actions={
          <Select aria-label="Log level" value={level} onChange={(e) => setLevel(e.target.value)} className="h-7 text-xs">
            <option value="">All levels</option><option value="warning">Warnings</option><option value="error">Errors</option>
          </Select>}>
          {logs.error && <Notice>{errorMessage(logs.error)}</Notice>}
          {logs.data?.length === 0 && <p className="text-muted">No log records in this view.</p>}
          <ol className="max-h-80 space-y-1 overflow-y-auto font-mono text-[11px]">
            {logs.data?.map((l) => (
              <li key={l.id} className="flex gap-2">
                <span className="shrink-0 text-muted">{fmt.time(l.ts)}</span>
                <span className={cn("w-14 shrink-0 uppercase", LEVEL[l.level])}>{l.level}</span>
                <span className="min-w-0 break-words">{l.message}
                  {l.trace_id && <button className="ml-2 cursor-pointer text-accent hover:underline" onClick={() => setTrace(l.trace_id)}>trace</button>}
                </span>
              </li>
            ))}
          </ol>
        </Card>
        <Card title="Recent traces" actions={
          <label className="flex items-center gap-1.5 text-xs text-muted"><input type="checkbox" checked={failedOnly} onChange={(e) => setFailedOnly(e.target.checked)} />Failed only</label>}>
          {traces.error && <Notice>{errorMessage(traces.error)}</Notice>}
          {traces.data?.length === 0 && <p className="text-muted">No traces in the last 15 minutes.</p>}
          <ul className="divide-y divide-line">
            {traces.data?.map((t) => (
              <li key={t.trace_id}>
                <button className="flex w-full cursor-pointer items-center justify-between gap-3 py-1.5 text-left hover:text-accent" onClick={() => setTrace(t.trace_id)}>
                  <span className="font-mono text-xs">{t.trace_id.slice(0, 16)}</span>
                  <span className="flex items-center gap-3 text-xs text-muted">
                    <span>{t.spans} spans</span><span className="tabular-nums">{fmt.ms(t.duration_ms)}</span>
                    {t.ok ? <Badge tone="ok">ok</Badge> : <Badge tone="bad">failed</Badge>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </div>
  );
}

function InfrastructureMap() {
  const params = useSearchParams();
  const router = useRouter();
  const simulation = useSimulation();
  const connected = !!simulation.data?.connected;
  useLiveTelemetry(connected);
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<Service[]>("/services"), enabled: connected });
  const list = services.data ?? [];
  const selected = list.some((s) => s.key === params.get("service")) ? params.get("service")! : list[0]?.key;

  if (!simulation.data) return <p className="text-muted">Loading…</p>;
  if (!connected) return <ConnectSimulator />;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3"><h1 className="text-lg font-semibold">Infrastructure Map</h1><SimulationLabel /></div>
      {services.error && <Notice>{errorMessage(services.error)}</Notice>}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className="min-w-0 xl:col-span-2">
          <Topology services={list} selected={selected} onSelect={(key) => router.replace(`/infrastructure?service=${key}`)} className="h-[360px] xl:h-[640px]" />
        </div>
        <div className="min-w-0 xl:col-span-3">{selected && <Inspector key={selected} services={list} selected={selected} />}</div>
      </div>
    </div>
  );
}

export default function Page() {
  return <Suspense><InfrastructureMap /></Suspense>;
}
