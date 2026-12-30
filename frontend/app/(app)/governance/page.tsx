"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Card, Select } from "@/components/ui/primitives";
import { ApprovalCard } from "@/features/intel/approval";
import { Loaded, Meter, Page, Table, label, pct } from "@/features/intel/common";
import { Stat } from "@/features/telemetry/components";
import { api } from "@/lib/api";
import type { Approval } from "@/types/intel";

interface Summary {
  runs: { total: number; failed: number; input_tokens: number; output_tokens: number; cost_usd: number; unpriced_runs: number };
  by_provider: { provider: string; model: string; runs: number }[];
  evaluations: { metric: string; average: number; pass_rate: number; samples: number }[];
  tools: { tool: string; caller: string; calls: number; success_rate: number; p95_ms: number | null }[];
  approvals: Record<string, number>;
}

/** For these two, lower is better. */
const LOWER_IS_BETTER = new Set(["hallucination_rate"]);

export default function Route() {
  const [days, setDays] = useState("7");
  const summary = useQuery({ queryKey: ["governance", "summary", days], queryFn: () => api<Summary>(`/governance/summary?days=${days}`), refetchInterval: 10_000 });
  const approvals = useQuery({ queryKey: ["approvals"], queryFn: () => api<Approval[]>("/approvals"), refetchInterval: 5000 });
  return (
    <Page title="AI Governance" subtitle="Agents may read, analyse and propose. Changes need a human with the approvals permission, never the requester, and are checked by a policy engine that fails closed."
      actions={<Select aria-label="Window" value={days} onChange={(e) => setDays(e.target.value)}><option value="1">Last day</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option></Select>}>
      <Loaded query={summary}>{(s) => (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Agent runs" value={String(s.runs.total)} detail={`${s.runs.failed} failed`} />
            <Stat label="Tokens" value={String(s.runs.input_tokens + s.runs.output_tokens)} detail={s.by_provider.map((p) => `${p.provider}/${p.model}: ${p.runs}`).join(" · ")} />
            <Stat label="Model cost" value={`$${s.runs.cost_usd.toFixed(4)}`} detail={s.runs.unpriced_runs ? `${s.runs.unpriced_runs} runs with unknown price` : "the rule-based provider is free"} />
            <Stat label="Approvals" value={String(Object.values(s.approvals).reduce((a, b) => a + b, 0))} detail={Object.entries(s.approvals).map(([k, v]) => `${v} ${k}`).join(" · ") || "none yet"} />
          </div>
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <Card title="Evaluation of agent runs">
              {!s.evaluations.length && <p className="text-muted">No completed investigations in this window.</p>}
              <ul className="space-y-3">{s.evaluations.map((e) => (
                <li key={e.metric} className="text-xs"><p className="mb-1 flex justify-between"><span>{label(e.metric)}{LOWER_IS_BETTER.has(e.metric) && " (lower is better)"}</span><span className="tabular-nums">{pct(e.average)} · pass {pct(e.pass_rate)} · n={e.samples}</span></p>
                  <Meter value={e.average} label={label(e.metric)} tone={LOWER_IS_BETTER.has(e.metric) ? (e.average > 0 ? "bad" : "ok") : e.average >= 0.8 ? "ok" : "warn"} /></li>
              ))}</ul>
              <p className="mt-3 text-[11px] text-muted">Automated checks against the simulator&apos;s own record of injected faults and the collected evidence. They are not a human review.</p>
            </Card>
            <Card title="Tools">
              <Table head={["Tool", "Caller", "Calls", "Success", "p95"]}>
                {s.tools.map((t) => <tr key={t.tool + t.caller}><td className="py-1 font-mono">{t.tool}</td><td>{t.caller}</td><td>{t.calls}</td><td>{pct(t.success_rate)}</td><td>{t.p95_ms == null ? "—" : `${t.p95_ms} ms`}</td></tr>)}
              </Table>
            </Card>
          </div>
        </>
      )}</Loaded>
      <Card title="Approval register">
        <Loaded query={approvals} empty="No approval has been requested yet.">{(rows) => <div className="space-y-3">{rows.slice(0, 20).map((a) => <ApprovalCard key={a.id} approval={a} />)}</div>}</Loaded>
      </Card>
    </Page>
  );
}
