"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { errorMessage } from "@/components/form";
import { Card, Notice, Select } from "@/components/ui/primitives";
import { Severity, State } from "@/features/intel/common";
import { ConnectSimulator, useSimulation } from "@/features/telemetry/connect";
import { FaultPanel } from "@/features/telemetry/fault-panel";
import { SimulationLabel, Stat, StatusBadge, TrendChart } from "@/features/telemetry/components";
import { STATUS, fmt } from "@/features/telemetry/format";
import { useLiveTelemetry } from "@/features/telemetry/live";
import { Topology } from "@/features/telemetry/topology";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import type { Overview, PlatformEvent, Service, Status } from "@/types/api";
import type { Incident } from "@/types/intel";

const SEVERITY_TONE = { info: "text-accent", warning: "text-warn", critical: "text-bad" };

function ActiveIncidents() {
  const incidents = useQuery({ queryKey: ["incidents", "active"], queryFn: () => api<Incident[]>("/incidents?status=active"), refetchInterval: 10_000 });
  return (
    <Card title="Active incidents" actions={<Link className="text-xs text-accent hover:underline" href="/incidents">All incidents</Link>}>
      {incidents.error && <Notice>{errorMessage(incidents.error)}</Notice>}
      {incidents.data?.length === 0 && <p className="text-muted">No active incidents.</p>}
      <ul className="divide-y divide-line">
        {incidents.data?.slice(0, 5).map((i) => (
          <li key={i.id}>
            <Link href={`/war-room?incident=${i.id}`} className="flex flex-wrap items-center gap-2 py-2 hover:text-accent">
              <Severity value={i.severity} /><State value={i.status} /><span className="min-w-0 flex-1 truncate">#{i.number} {i.title}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Heatmap({ data, services }: { data: Overview["heatmap"]; services: Service[] }) {
  return (
    <Card title="Health over time" actions={
      <div className="flex gap-3 text-[11px] text-muted">
        {(["healthy", "degraded", "down"] as Status[]).map((s) => (
          <span key={s} className="flex items-center gap-1"><span className="size-2.5 rounded-sm" style={{ background: STATUS[s].color }} />{STATUS[s].label}</span>
        ))}
      </div>
    }>
      <div className="space-y-1.5 overflow-x-auto">
        {services.map((s) => (
          <div key={s.key} className="flex items-center gap-3">
            <span className="w-36 shrink-0 truncate text-xs text-muted">{s.name}</span>
            <div className="flex min-w-0 flex-1 gap-[2px]">
              {(data[s.key] ?? []).map((cell) => (
                <span key={cell.ts} title={`${s.name} · ${fmt.time(cell.ts)} · ${STATUS[cell.status].label}`}
                  className="h-4 min-w-[3px] flex-1 rounded-[2px]" style={{ background: STATUS[cell.status].color, opacity: cell.status === "healthy" ? 0.55 : 1 }} />
              ))}
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

export default function CommandCenter() {
  const { can } = useAuth();
  const router = useRouter();
  const simulation = useSimulation();
  const connected = !!simulation.data?.connected;
  const live = useLiveTelemetry(connected);
  const [minutes, setMinutes] = useState(15);
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<Service[]>("/services"), enabled: connected });
  const overview = useQuery({ queryKey: ["overview", minutes], queryFn: () => api<Overview>(`/overview?minutes=${minutes}`), enabled: connected });
  const events = useQuery({ queryKey: ["events"], queryFn: () => api<PlatformEvent[]>("/events?limit=25"), enabled: connected });

  if (simulation.isError) return <Notice>{errorMessage(simulation.error)}</Notice>;
  if (!simulation.data) return <p className="text-muted">Loading…</p>;
  if (!connected) return <ConnectSimulator />;
  const o = overview.data;
  const list = services.data ?? [];
  const failure = services.error ?? overview.error ?? events.error;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">Command Center</h1>
          <SimulationLabel />
          <span className={cn("flex items-center gap-1.5 text-xs", live === "live" ? "text-ok" : "text-muted")} role="status">
            <span className={cn("size-2 rounded-full", live === "live" ? "animate-pulse bg-ok" : "bg-muted")} />
            {live === "live" ? "Live" : live === "connecting" ? "Connecting" : "Reconnecting"}
          </span>
        </div>
        <label className="flex items-center gap-2 text-xs text-muted">Window
          <Select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
            {[5, 15, 60, 360].map((m) => <option key={m} value={m}>{m < 60 ? `${m} min` : `${m / 60} h`}</option>)}
          </Select>
        </label>
      </div>
      {failure && <Notice>{errorMessage(failure)}</Notice>}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Services" value={`${o?.counts.healthy ?? "—"} / ${list.length || "—"}`} detail={
          <span>{o && (o.counts.degraded + o.counts.down) > 0 ? <span className="text-warn">{o.counts.degraded} degraded · {o.counts.down} down</span> : "all healthy"}</span>} />
        <Stat label={`Availability (${minutes < 60 ? `${minutes} min` : `${minutes / 60} h`})`} value={o?.availability_percent == null ? "—" : `${o.availability_percent.toFixed(2)}%`} detail="share of samples not down" />
        <Stat label="Gateway throughput" value={fmt.rate(o?.request_rate)} detail="last 15 s" />
        <Stat label="Gateway error rate" value={fmt.pct(o?.error_rate)} detail="last 15 s" />
        <Stat label="Gateway p95 latency" value={fmt.ms(o?.latency_p95_ms)} detail="last 15 s" />
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="min-w-0 space-y-4 xl:col-span-2">
          <Card title="Service topology" actions={<span className="text-xs text-muted">Select a service to inspect it</span>}>
            <Topology services={list} onSelect={(key) => router.push(`/infrastructure?service=${key}`)} />
          </Card>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <TrendChart title="Requests / s" data={o?.series ?? []} field="request_rate" format={(v) => v.toFixed(1)} />
            <TrendChart title="Error rate" data={o?.series ?? []} field="error_rate" format={(v) => fmt.pct(v, 0)} />
            <TrendChart title="p95 latency" data={o?.series ?? []} field="latency_p95_ms" format={fmt.ms} />
          </div>
          {o && <Heatmap data={o.heatmap} services={list} />}
        </div>
        <div className="min-w-0 space-y-4">
          {can("incidents:read") && <ActiveIncidents />}
          {can("simulation:operate") && simulation.data.fault_targets && <FaultPanel services={list} targets={simulation.data.fault_targets} />}
          <Card title="Event feed">
            {events.data?.length === 0 && <p className="text-muted">No events yet. Status changes appear here.</p>}
            <ol className="max-h-[520px] space-y-2 overflow-y-auto pr-1" aria-live="polite">
              {events.data?.map((e) => (
                <li key={e.id} className="border-l-2 border-line pl-3">
                  <p className={cn("text-xs font-medium", SEVERITY_TONE[e.severity])}>{e.severity}</p>
                  <p>{e.title}</p>
                  <p className="text-xs text-muted">{fmt.time(e.created_at)}</p>
                </li>
              ))}
            </ol>
          </Card>
          <Card title="Services">
            <ul className="divide-y divide-line">
              {list.map((s) => (
                <li key={s.key} className="flex items-center justify-between gap-2 py-1.5">
                  <span className="truncate">{s.name}</span><StatusBadge status={s.status} />
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
