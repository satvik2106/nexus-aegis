"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Notice, Select } from "@/components/ui/primitives";
import { Loaded, Meter, Page, Table, label, pct, when } from "@/features/intel/common";
import { fmt } from "@/features/telemetry/format";
import { Topology } from "@/features/telemetry/topology";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Service, Status } from "@/types/api";
import type { Simulation, TwinModel, TwinState } from "@/types/intel";

const AS_STATUS: Record<string, Status> = { ok: "healthy", stressed: "degraded", saturated: "down", down: "down" };
const input = "mt-1 block h-9 w-full rounded-lg border border-line bg-bg/60 px-3 text-fg";

/** The real dependency graph, coloured by the projected state. */
function Projected({ services, state, title }: { services: Service[]; state: TwinState; title: string }) {
  const projected = services.map((s) => {
    const node = state.nodes[s.key];
    return { ...s, status: AS_STATUS[node.state], latest: { ...(s.latest ?? {}), latency_p95_ms: node.latency_ms } as Service["latest"] };
  });
  return (
    <Card title={title} actions={<Badge tone="warn">projected</Badge>}>
      <p className="mb-2 text-xs text-muted">{pct(state.success_rate)} of requests succeed · {fmt.ms(state.latency_ms)} · bottleneck {state.bottleneck ?? "none"}</p>
      <Topology services={projected} className="h-[340px]" />
    </Card>
  );
}

function Result({ sim, services }: { sim: Simulation; services: Service[] }) {
  const r = sim.result;
  const stressed = r.during_failure ?? r.surge!;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Projected services={services} state={r.baseline} title="Today" />
        <Projected services={services} state={stressed} title={sim.kind === "failure" ? "During the failure" : "During the surge"} />
      </div>
      <Card title="Recovery strategies" actions={<Badge tone="warn">projected</Badge>}>
        <Table head={["Strategy", sim.kind === "failure" ? "Outage" : "Success rate", sim.kind === "failure" ? "Failed requests" : "Latency", "Notes"]}>
          {r.strategies.map((s) => (
            <tr key={s.id}>
              <td className="py-2 pr-3">{s.label} {s.id === r.recommended && <Badge tone="accent">recommended</Badge>} {!s.executable && <Badge>cannot be executed here</Badge>}</td>
              <td className="tabular-nums">{s.result ? pct(s.result.success_rate) : `${s.outage_s}s`}</td>
              <td className="tabular-nums">{s.result ? fmt.ms(s.result.latency_ms) : s.failed_requests}</td>
              <td className="text-muted">{s.note ?? s.timeline?.steps.map((t) => `${t.step} ${t.seconds}s`).join(" → ")}</td>
            </tr>
          ))}
        </Table>
        {r.blast_radius && <p className="mt-2 text-xs">Blast radius: {r.blast_radius.length ? r.blast_radius.map((b) => `${b.service} (${b.hops} hop${b.hops > 1 ? "s" : ""})`).join(", ") : "no other service depends on it"}</p>}
      </Card>
    </div>
  );
}

export default function Route() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const [kind, setKind] = useState<"failure" | "traffic">("failure");
  const [service, setService] = useState("postgres");
  const [multiplier, setMultiplier] = useState("20");
  const [duration, setDuration] = useState("600");
  const [approval, setApproval] = useState("5");
  const [current, setCurrent] = useState<string | null>(null);
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<Service[]>("/services") });
  const model = useQuery({ queryKey: ["twin-model"], queryFn: () => api<TwinModel>("/twin/model") });
  const history = useQuery({ queryKey: ["simulations"], queryFn: () => api<{ id: string; kind: string; created_at: string; recommended: string; params: { service_key?: string; multiplier?: number } }[]>("/twin/simulations") });
  const shown = current ?? history.data?.[0]?.id;
  const result = useQuery({ queryKey: ["simulation-run", shown], queryFn: () => api<Simulation>(`/twin/simulations/${shown}`), enabled: !!shown });
  const run = useMutation({
    mutationFn: () => api<Simulation>("/twin/simulations", { method: "POST", body: kind === "failure"
      ? { kind, service_key: service, duration_s: Number(duration), approval_minutes: Number(approval) }
      : { kind, multiplier: Number(multiplier), approval_minutes: Number(approval) } }),
    onSuccess: (s) => { queries.invalidateQueries({ queryKey: ["simulations"] }); setCurrent(s.id); },
  });

  return (
    <Page title="Digital Twin" needsSimulator subtitle="What would happen if a service failed or traffic surged. Every number here is a projection from a stated capacity model, not a measurement.">
      <Card title="Run a scenario">
        <form className="grid gap-3 text-xs text-muted sm:grid-cols-4" onSubmit={(e) => { e.preventDefault(); run.mutate(); }}>
          <label>Scenario<Select className="mt-1 block w-full" value={kind} onChange={(e) => setKind(e.target.value as "failure" | "traffic")}><option value="failure">Service failure</option><option value="traffic">Traffic surge</option></Select></label>
          {kind === "failure" ? (
            <>
              <label>Failing service<Select className="mt-1 block w-full" value={service} onChange={(e) => setService(e.target.value)}>{services.data?.map((s) => <option key={s.key} value={s.key}>{s.name}</option>)}</Select></label>
              <label>Fault lasts (s)<input type="number" min={10} max={86400} className={input} value={duration} onChange={(e) => setDuration(e.target.value)} /></label>
            </>
          ) : (
            <label>Traffic multiplier<input type="number" min={1} max={100} className={input} value={multiplier} onChange={(e) => setMultiplier(e.target.value)} /></label>
          )}
          <label>Approval takes (min)<input type="number" min={0} max={240} className={input} value={approval} onChange={(e) => setApproval(e.target.value)} /></label>
          {can("twin:run") ? <Button type="submit" className="self-end" disabled={run.isPending}>{run.isPending ? "Simulating…" : "Simulate"}</Button> : <p className="self-end">Analysts and above can run scenarios.</p>}
        </form>
        {run.error && <Notice>{errorMessage(run.error)}</Notice>}
        {!!history.data?.length && (
          <label className="mt-3 block text-xs text-muted">Previous scenarios
            <Select className="ml-2" value={shown} onChange={(e) => setCurrent(e.target.value)}>
              {history.data.map((h) => <option key={h.id} value={h.id}>{h.kind === "failure" ? `Failure of ${h.params.service_key}` : `Traffic ×${h.params.multiplier}`} · {when(h.created_at)}</option>)}
            </Select></label>
        )}
      </Card>
      {result.data && services.data && <Result sim={result.data} services={services.data} />}
      <Loaded query={model}>{(m) => (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Card title="Structure">
            <p className="text-xs">Single points of failure: {m.analytics.single_points_of_failure.join(", ")}</p>
            <p className="mt-1 text-xs">Slowest path: {m.analytics.critical_path.path.join(" → ")} ({m.analytics.critical_path.base_latency_ms} ms base)</p>
            <p className="mt-1 mb-2 text-xs">Highest safe gateway rate: {m.safe_rate_limit_rps} requests/s (all nodes at or below 80% utilisation)</p>
            <Table head={["If this fails", "Requests that still succeed", "Services affected"]}>
              {m.analytics.failure_impact.map((f) => <tr key={f.service}><td className="py-1">{f.service}</td><td className="w-1/2 pr-3"><Meter value={f.success_rate_if_down} label="Success rate" tone={f.success_rate_if_down < 0.5 ? "bad" : "warn"} /><span className="text-[10px] text-muted">{pct(f.success_rate_if_down)}</span></td><td>{f.blast_radius}</td></tr>)}
            </Table>
          </Card>
          <Card title="Model check against observations">
            <p className="mb-2 text-xs text-muted">Load {m.context.entry_rps} requests/s ({m.context.entry_source}). Investigation time {m.context.investigate_s}s ({m.context.investigate_source}).</p>
            <Table head={["Service", "Model latency", "Observed p50"]}>
              {m.calibration.map((c) => <tr key={c.service}><td className="py-1">{label(c.service)}</td><td>{fmt.ms(c.model_latency_ms)}</td><td>{fmt.ms(c.observed_p50_ms)}</td></tr>)}
            </Table>
            <details className="mt-3 text-xs text-muted"><summary className="cursor-pointer">How the model works</summary><p className="mt-2 whitespace-pre-wrap">{m.method}</p></details>
          </Card>
        </div>
      )}</Loaded>
    </Page>
  );
}
