"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, Select } from "@/components/ui/primitives";
import { Loaded, Page, Table, label, pct, when } from "@/features/intel/common";
import { TrendChart } from "@/features/telemetry/components";
import { fmt } from "@/features/telemetry/format";
import { api } from "@/lib/api";
import type { Point, Service } from "@/types/api";
import type { Anomaly, Forecast, ModelInfo } from "@/types/intel";

type Scores = Record<string, { precision?: number; recall?: number; f1?: number; roc_auc?: number }>;

export default function Route() {
  const [service, setService] = useState("api-gateway");
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<Service[]>("/services") });
  const forecasts = useQuery({ queryKey: ["forecasts"], queryFn: () => api<Forecast[]>("/predictions/forecasts"), refetchInterval: 5000 });
  const anomalies = useQuery({ queryKey: ["anomalies"], queryFn: () => api<Anomaly[]>("/predictions/anomalies?minutes=30"), refetchInterval: 10_000 });
  const model = useQuery({ queryKey: ["model"], queryFn: () => api<ModelInfo>("/predictions/model") });
  const metrics = useQuery({ queryKey: ["metrics", service], queryFn: () => api<Point[]>(`/metrics?service_key=${service}&minutes=15`) });

  return (
    <Page title="Predictive Intelligence" needsSimulator subtitle="Anomaly detection and memory-exhaustion forecasts. Forecasts are projections that assume the current trend continues.">
      <Card title="Forecasts">
        <Loaded query={forecasts} empty="No resource is trending towards its limit. Inject memory pressure to see a forecast.">{(rows) => (
          <ul className="grid gap-3 md:grid-cols-2">
            {rows.map((f) => (
              <li key={f.service} className="rounded-lg border border-warn/40 p-3">
                <p className="font-medium">{f.service}: limit of {f.limit_mb} MB in about {Math.round(f.minutes_to_limit)} min <Badge tone="warn">projected</Badge></p>
                <p className="mt-1 text-xs text-muted">Now {Math.round(f.current_mb)} MB, growing {f.slope_mb_per_min} MB/min (R² {f.r2}, fitted over {f.window_s}s). {f.method}.</p>
              </li>
            ))}
          </ul>
        )}</Loaded>
      </Card>
      <div className="flex items-center gap-2"><h2 className="text-sm font-semibold">Signals</h2>
        <Select aria-label="Service" value={service} onChange={(e) => setService(e.target.value)}>
          {services.data?.map((s) => <option key={s.key} value={s.key}>{s.name}</option>)}
        </Select></div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <TrendChart title="p95 latency" data={metrics.data ?? []} field="latency_p95_ms" format={fmt.ms} />
        <TrendChart title="Request rate" data={metrics.data ?? []} field="request_rate" format={fmt.rate} />
        <TrendChart title="Memory" data={metrics.data ?? []} field="memory_mb" format={fmt.mb} />
      </div>
      <Card title="Anomalies (last 30 minutes)">
        <Loaded query={anomalies} empty="No anomalies detected.">{(rows) => (
          <div className="max-h-96 overflow-y-auto">
            <Table head={["Time", "Service", "Detector", "Metric", "Value", "Score"]}>
              {rows.map((a) => <tr key={a.id}><td className="py-1.5 pr-3 text-muted">{when(a.ts)}</td><td>{a.service}</td><td>{label(a.detector)}</td><td>{label(a.metric)}</td><td className="tabular-nums">{a.value ?? "—"}</td><td className="tabular-nums">{a.score}</td></tr>)}
            </Table>
          </div>
        )}</Loaded>
      </Card>
      <Card title="Model">
        <Loaded query={model}>{(m) => (
          <div className="space-y-2 text-xs">
            <p><span className="font-medium">{m.algorithm}</span> · version {m.version} · features: {m.features.map(label).join(", ")}</p>
            <p className="text-warn">Measured on {String(m.metrics.dataset)} — not on production traffic.</p>
            <Table head={["Detector", "Precision", "Recall", "F1"]}>
              {Object.entries(m.metrics as Scores).filter(([, v]) => typeof v === "object" && v?.f1 !== undefined).map(([name, v]) => (
                <tr key={name}><td className="py-1.5">{label(name)}</td><td>{pct(v.precision!)}</td><td>{pct(v.recall!)}</td><td>{pct(v.f1!)}</td></tr>
              ))}
            </Table>
            <p className="break-all text-muted">SHA-256 {m.sha256}, verified before loading.</p>
          </div>
        )}</Loaded>
      </Card>
    </Page>
  );
}
