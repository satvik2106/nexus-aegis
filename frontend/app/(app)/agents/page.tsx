"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Badge, Card, Select } from "@/components/ui/primitives";
import { Loaded, Page, State, Table, label, when } from "@/features/intel/common";
import { api } from "@/lib/api";
import type { ToolCall } from "@/types/intel";

interface RunRow {
  id: string; incident_id: string; mode: string; status: string; provider: string; model: string;
  input_tokens: number; output_tokens: number; cost_usd: number | null; created_at: string; finished_at: string | null;
}

export default function Route() {
  const [caller, setCaller] = useState("");
  const runs = useQuery({ queryKey: ["governance", "runs"], queryFn: () => api<RunRow[]>("/governance/runs"), refetchInterval: 5000 });
  const calls = useQuery({ queryKey: ["governance", "calls", caller], queryFn: () => api<ToolCall[]>(`/governance/tool-calls${caller && `?caller=${caller}`}`), refetchInterval: 5000 });
  return (
    <Page title="Agent Observatory" subtitle="Every agent run and every tool call, from agents and from external MCP clients.">
      <Card title="Runs">
        <Loaded query={runs} empty="No agent runs yet.">{(rows) => (
          <div className="max-h-96 overflow-auto"><Table head={["Started", "Mode", "Status", "Provider", "Tokens", "Cost", "Duration", ""]}>
            {rows.map((r) => (
              <tr key={r.id}><td className="py-1.5 pr-3 text-muted">{when(r.created_at)}</td><td>{r.mode}</td><td><State value={r.status} /></td><td>{r.provider} / {r.model}</td>
                <td className="tabular-nums">{r.input_tokens + r.output_tokens}</td><td className="tabular-nums">{r.cost_usd == null ? "unknown" : `$${r.cost_usd.toFixed(4)}`}</td>
                <td className="tabular-nums">{r.finished_at ? `${((Date.parse(r.finished_at) - Date.parse(r.created_at)) / 1000).toFixed(1)}s` : "—"}</td>
                <td><Link className="text-accent hover:underline" href={`/war-room?incident=${r.incident_id}`}>open</Link></td></tr>
            ))}
          </Table></div>
        )}</Loaded>
      </Card>
      <Card title="Tool calls" actions={<Select aria-label="Caller" value={caller} onChange={(e) => setCaller(e.target.value)} className="h-7 text-xs"><option value="">All callers</option><option value="agent">Agents</option><option value="mcp">MCP clients</option></Select>}>
        <Loaded query={calls} empty="No tool calls recorded.">{(rows) => (
          <div className="max-h-[32rem] overflow-auto"><Table head={["When", "Caller", "Tool", "Result", "Time"]}>
            {rows.map((c) => (
              <tr key={c.id}><td className="py-1.5 pr-3 text-muted">{when(c.created_at)}</td><td>{c.caller === "mcp" ? <Badge tone="accent">MCP</Badge> : label(c.agent)}</td>
                <td className="pr-3 font-mono">{c.tool}</td><td className={c.ok ? "text-muted" : "text-bad"}>{c.result_summary ?? c.error}</td><td className="tabular-nums">{Math.round(c.duration_ms)} ms</td></tr>
            ))}
          </Table></div>
        )}</Loaded>
      </Card>
    </Page>
  );
}
