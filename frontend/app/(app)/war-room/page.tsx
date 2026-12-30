"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Notice, Select } from "@/components/ui/primitives";
import { ApprovalCard } from "@/features/intel/approval";
import { Loaded, Meter, Page, Severity, State, label, pct, useParam, when } from "@/features/intel/common";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AgentMessage, Evidence, Incident, IncidentDetail, Run, RunDetail } from "@/types/intel";

const AGENTS = ["orchestrator", "observability", "cyber_defense", "predictive", "root_cause", "knowledge", "remediation", "governance", "validation"];

function EvidenceChips({ ids, evidence }: { ids: string[]; evidence: Map<string, Evidence> }) {
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1">
      {ids.map((id) => {
        const item = evidence.get(id);
        return <span key={id} tabIndex={0} title={item ? `${item.tool}: ${item.summary}` : id} className="rounded border border-line px-1 font-mono text-[10px] text-accent">{id}</span>;
      })}
    </span>
  );
}

function Board({ run, incidentId, evidence }: { run: RunDetail; incidentId: string; evidence: Map<string, Evidence> }) {
  const { can } = useAuth();
  const queries = useQueryClient();
  const challenge = useMutation({
    mutationFn: (service: string) => api<Run>(`/incidents/${incidentId}/runs`, { method: "POST", body: {
      mode: "challenge", parent_run_id: run.id, challenged_service: service, prompt: "Challenged from the War Room" } }),
    onSuccess: () => queries.invalidateQueries(),
  });
  const root = [...run.messages].reverse().find((m) => m.agent === "root_cause");
  const by = (agent: string) => run.messages.filter((m) => m.agent === agent);
  return (
    <div className="space-y-4">
      <Card title="Hypotheses">
        {!root && <p className="text-muted">The root cause agent has not reported yet.</p>}
        <ol className="space-y-3">
          {root?.content.hypotheses?.map((h, n) => (
            <li key={h.service + h.cause} className="rounded-lg border border-line bg-raised/50 p-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <p className="font-medium">{n + 1}. {h.cause}</p>
                {can("agents:run") && run.status === "completed" && (
                  <Button size="sm" variant="outline" disabled={challenge.isPending} onClick={() => challenge.mutate(h.service)}>Challenge</Button>
                )}
              </div>
              <div className="my-2 flex items-center gap-2"><Meter value={h.confidence} label="Confidence" /><span className="text-xs tabular-nums text-muted">{pct(h.confidence)}</span></div>
              <p className="text-xs text-muted">{h.rationale}<EvidenceChips ids={h.evidence_ids} evidence={evidence} /></p>
            </li>
          ))}
        </ol>
        {!!root?.content.excluded?.length && <p className="mt-2 text-xs text-warn">Excluded after challenge: {root.content.excluded.join("; ")}</p>}
        {challenge.error && <Notice>{errorMessage(challenge.error)}</Notice>}
      </Card>
      <Card title="Agents">
        <ul className="grid gap-3 lg:grid-cols-2">
          {AGENTS.filter((a) => by(a).length).map((agent) => (
            <li key={agent} className="min-w-0 rounded-lg border border-line p-3">
              <p className="mb-1 flex items-center justify-between text-xs font-semibold capitalize">{label(agent)}
                <span className="font-normal text-muted">{when(by(agent).at(-1)!.created_at)}</span></p>
              {by(agent).map((m: AgentMessage) => (
                <div key={m.id} className="text-xs">
                  <p>{m.summary}</p>
                  {m.content.findings?.map((f) => (
                    <p key={f.title} className="mt-1 text-muted"><span className="text-fg">{f.title}</span> ({pct(f.confidence)}) — {f.detail}<EvidenceChips ids={f.evidence_ids} evidence={evidence} /></p>
                  ))}
                  {m.content.options && <ul className="mt-1 list-inside list-disc text-muted">{m.content.options.map((o) => <li key={o.id}>{o.id === m.content.recommended && <Badge tone="accent">recommended</Badge>} {o.description} ({o.risk} risk)</li>)}</ul>}
                  {m.content.checks && <ul className="mt-1 list-inside list-disc text-muted">{m.content.checks.map((c) => <li key={c}>{c}</li>)}</ul>}
                  {m.content._meta?.provider_fallback && <p className="text-warn">Model unavailable ({m.content._meta.provider_fallback}); rule-based result used.</p>}
                </div>
              ))}
            </li>
          ))}
        </ul>
      </Card>
      <Card title="Tool calls">
        <ul className="max-h-64 space-y-1 overflow-y-auto font-mono text-[11px]">
          {run.tool_calls.map((c) => (
            <li key={c.id} className="flex gap-2"><span className={c.ok ? "text-ok" : "text-bad"}>{c.ok ? "ok" : "failed"}</span>
              <span className="shrink-0 text-muted">{c.agent}</span><span className="shrink-0">{c.tool}</span>
              <span className="min-w-0 flex-1 truncate text-muted">{c.result_summary ?? c.error}</span><span className="tabular-nums text-muted">{Math.round(c.duration_ms)} ms</span></li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

function FollowUp({ incident, run }: { incident: IncidentDetail; run?: RunDetail }) {
  const queries = useQueryClient();
  const [question, setQuestion] = useState("");
  const followups = incident.runs.filter((r) => r.mode === "followup");
  const ask = useMutation({
    mutationFn: () => api(`/incidents/${incident.id}/runs`, { method: "POST", body: { mode: "followup", prompt: question, parent_run_id: run?.id } }),
    onSuccess: () => { setQuestion(""); queries.invalidateQueries(); },
  });
  return (
    <Card title="Ask a follow-up">
      <ul className="mb-3 space-y-2">
        {followups.map((r) => (
          <li key={r.id} className="text-xs"><p className="font-medium">Q: {r.prompt}</p>
            <p className="text-muted">{r.status === "completed" ? String(r.result.answer ?? "") : r.status === "failed" ? `Failed: ${r.error}` : "Working…"}</p></li>
        ))}
      </ul>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask.mutate(); }}>
        <input aria-label="Follow-up question" required minLength={3} maxLength={1000} value={question} onChange={(e) => setQuestion(e.target.value)}
          placeholder="What does the runbook say about this?" className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-bg/60 px-3" />
        <Button type="submit" disabled={ask.isPending}>Ask</Button>
      </form>
      {ask.error && <Notice>{errorMessage(ask.error)}</Notice>}
    </Card>
  );
}

function Room({ id }: { id: string }) {
  const { can } = useAuth();
  const queries = useQueryClient();
  const incident = useQuery({ queryKey: ["incident", id], queryFn: () => api<IncidentDetail>(`/incidents/${id}`), refetchInterval: 5000 });
  const investigations = incident.data?.runs.filter((r) => r.mode !== "followup") ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const runId = chosen ?? investigations.at(-1)?.id;
  const run = useQuery({ queryKey: ["run", runId], queryFn: () => api<RunDetail>(`/runs/${runId}`), enabled: !!runId,
    refetchInterval: (q) => (q.state.data && ["completed", "failed"].includes(q.state.data.status) ? false : 2000) });
  const start = useMutation({
    mutationFn: () => api(`/incidents/${id}/runs`, { method: "POST", body: { mode: "investigate" } }),
    onSuccess: () => { setChosen(null); queries.invalidateQueries(); },
  });
  const evidence = new Map((run.data?.messages ?? []).flatMap((m) => m.content._meta?.evidence ?? []).map((e) => [e.id, e]));

  return (
    <Loaded query={incident}>{(i) => (
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="min-w-0 space-y-4 xl:col-span-2">
          <Card>
            <div className="flex flex-wrap items-center gap-2"><Severity value={i.severity} /><State value={i.status} /><h2 className="font-semibold">#{i.number} {i.title}</h2></div>
            <p className="mt-2 text-xs text-muted">{i.summary}</p>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              {investigations.length > 1 && (
                <Select aria-label="Investigation run" value={runId} onChange={(e) => setChosen(e.target.value)} className="h-7 text-xs">
                  {investigations.map((r, n) => <option key={r.id} value={r.id}>Run {n + 1}: {r.mode}, {when(r.created_at)}</option>)}
                </Select>
              )}
              {run.data && <><State value={run.data.status} /><span className="text-muted">{run.data.provider} / {run.data.model} · {run.data.input_tokens + run.data.output_tokens} tokens
                {run.data.cost_usd != null && ` · $${run.data.cost_usd.toFixed(4)}`}</span></>}
              {can("agents:run") && i.status !== "resolved" && <Button size="sm" disabled={start.isPending} onClick={() => start.mutate()}>{runId ? "Investigate again" : "Start investigation"}</Button>}
            </div>
            {run.data?.error && <Notice>{run.data.error}</Notice>}
            {start.error && <Notice>{errorMessage(start.error)}</Notice>}
          </Card>
          {run.data ? <Board run={run.data} incidentId={id} evidence={evidence} /> : <Card><p className="text-muted">{runId ? "Loading the investigation…" : "No investigation yet."}</p></Card>}
        </div>
        <div className="min-w-0 space-y-4">
          {!!i.approvals.length && <Card title="Approvals"><div className="space-y-3">{[...i.approvals].reverse().map((a) => <ApprovalCard key={a.id} approval={a} />)}</div></Card>}
          {!!run.data?.evaluations.length && (
            <Card title="Automated evaluation">
              <ul className="space-y-1.5 text-xs">{run.data.evaluations.map((e) => <li key={e.metric} className="flex justify-between gap-2"><span>{label(e.metric)}</span><span className={e.passed ? "text-ok" : "text-bad"}>{pct(e.score)}</span></li>)}</ul>
            </Card>
          )}
          <FollowUp incident={i} run={run.data} />
          <Card title="Timeline">
            <ol className="max-h-96 space-y-2 overflow-y-auto border-l border-line pl-3">
              {[...i.events].reverse().map((e) => <li key={e.id} className="text-xs"><p className="text-muted">{when(e.created_at)} · {e.actor}</p><p>{e.message}</p></li>)}
            </ol>
          </Card>
        </div>
      </div>
    )}</Loaded>
  );
}

function WarRoom() {
  const select = useParam("/war-room", "incident");
  const requested = useSearchParams().get("incident");
  const list = useQuery({ queryKey: ["incidents", ""], queryFn: () => api<Incident[]>("/incidents"), refetchInterval: 5000 });
  const id = requested ?? list.data?.find((i) => i.status !== "resolved")?.id ?? list.data?.[0]?.id;
  return (
    <Page title="AI War Room" needsSimulator subtitle="Agents show findings, evidence and confidence. Nothing changes without a human approval."
      actions={!!list.data?.length && (
        <Select aria-label="Incident" value={id} onChange={(e) => select(e.target.value)} className="max-w-full">
          {list.data.map((i) => <option key={i.id} value={i.id}>#{i.number} {i.title} ({i.status})</option>)}
        </Select>
      )}>
      {id ? <Room key={id} id={id} /> : <Card><Loaded query={list} empty="No incidents to investigate. Inject a fault from the Command Center.">{() => null}</Loaded></Card>}
    </Page>
  );
}

export default function Route() {
  return <Suspense><WarRoom /></Suspense>;
}
