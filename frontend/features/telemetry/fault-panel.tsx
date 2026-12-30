"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Zap } from "lucide-react";
import { useState } from "react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Card, Notice, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import type { Service } from "@/types/api";

const FAULTS: Record<string, { label: string; unit?: string; default?: number }> = {
  unavailable: { label: "Service unavailable" },
  latency: { label: "High latency", unit: "ms added", default: 800 },
  error_rate: { label: "Increased error rate", unit: "% failing", default: 50 },
  memory_pressure: { label: "Memory pressure", unit: "MB/s leaked", default: 3 },
  traffic_spike: { label: "Traffic spike", unit: "× normal load", default: 6 },
  suspicious_logins: { label: "Suspicious logins", unit: "failures/s", default: 8 },
  bad_release: { label: "Buggy release (payment pricing)" },
};

export function FaultPanel({ services, targets }: { services: Service[]; targets: Record<string, string[]> }) {
  const queries = useQueryClient();
  const [type, setType] = useState("unavailable");
  const allowed = services.filter((s) => targets[type]?.includes(s.key));
  const [service, setService] = useState("postgres");
  const target = allowed.some((s) => s.key === service) ? service : allowed[0]?.key;
  const [intensity, setIntensity] = useState<string>("");
  const [duration, setDuration] = useState("60");
  const [done, setDone] = useState<string | null>(null);
  const spec = FAULTS[type];

  const inject = useMutation({
    mutationFn: () => api("/simulation/faults", { method: "POST", body: {
      service_key: target, type, duration_s: Number(duration),
      ...(spec.unit && intensity !== "" && { intensity: Number(intensity) }),
    } }),
    onSuccess: () => { setDone(`Injected ${spec.label.toLowerCase()} into ${services.find((s) => s.key === target)?.name} for ${duration}s.`); queries.invalidateQueries({ queryKey: ["events"] }); },
  });
  const clear = useMutation({
    mutationFn: () => api("/simulation/faults", { method: "DELETE" }),
    onSuccess: () => setDone("All faults cleared. Services recover on their own within a few seconds."),
  });
  const failure = inject.error ?? clear.error;

  return (
    <Card title="Fault injection" actions={<Zap className="size-4 text-warn" aria-hidden />}>
      <div className="space-y-3">
        <label className="block text-xs text-muted">Fault
          <Select className="mt-1 block w-full" value={type} onChange={(e) => { setType(e.target.value); setIntensity(""); }}>
            {Object.entries(FAULTS).map(([k, f]) => <option key={k} value={k}>{f.label}</option>)}
          </Select>
        </label>
        <label className="block text-xs text-muted">Target
          <Select className="mt-1 block w-full" value={target} onChange={(e) => setService(e.target.value)}>
            {allowed.map((s) => <option key={s.key} value={s.key}>{s.name}</option>)}
          </Select>
        </label>
        <div className="grid grid-cols-2 gap-3">
          {spec.unit && (
            <label className="block text-xs text-muted">{spec.unit}
              <input type="number" min={1} className="mt-1 h-9 w-full rounded-lg border border-line bg-bg/60 px-3 text-fg"
                placeholder={String(spec.default)} value={intensity} onChange={(e) => setIntensity(e.target.value)} />
            </label>
          )}
          <label className="block text-xs text-muted">Duration
            <Select className="mt-1 block w-full" value={duration} onChange={(e) => setDuration(e.target.value)}>
              {["30", "60", "120", "300"].map((d) => <option key={d} value={d}>{d} s</option>)}
            </Select>
          </label>
        </div>
        {failure && <Notice>{errorMessage(failure)}</Notice>}
        {done && !failure && <Notice tone="ok">{done}</Notice>}
        <div className="flex gap-2">
          <Button className="flex-1" disabled={inject.isPending || clear.isPending || !target} onClick={() => inject.mutate()}>Inject fault</Button>
          <Button variant="outline" disabled={clear.isPending} onClick={() => clear.mutate()}>Clear all</Button>
        </div>
      </div>
    </Card>
  );
}
