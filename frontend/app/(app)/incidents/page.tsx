"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { ActionForm, errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Card, Field, Notice, Select } from "@/components/ui/primitives";
import { Loaded, Page, Severity, State, label, useParam, when } from "@/features/intel/common";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import type { Incident, IncidentDetail } from "@/types/intel";

const NEXT: Record<string, string[]> = { open: ["investigating", "mitigated", "resolved"], investigating: ["mitigated", "resolved"], mitigated: ["investigating", "resolved"], resolved: [] };

function Detail({ id }: { id: string }) {
  const { can } = useAuth();
  const queries = useQueryClient();
  const incident = useQuery({ queryKey: ["incident", id], queryFn: () => api<IncidentDetail>(`/incidents/${id}`) });
  const change = useMutation({
    mutationFn: (status: string) => api(`/incidents/${id}`, { method: "PATCH", body: { status } }),
    onSuccess: () => queries.invalidateQueries(),
  });
  return (
    <Loaded query={incident}>{(i) => (
      <Card title={`#${i.number} ${i.title}`} actions={<Link className="text-xs text-accent hover:underline" href={`/war-room?incident=${i.id}`}>Open in War Room</Link>}>
        <div className="flex flex-wrap items-center gap-2 text-xs"><Severity value={i.severity} /><State value={i.status} />
          <span className="text-muted">{label(i.source)} · {i.service_key ?? "no single service"} · detected {when(i.detected_at)}</span></div>
        <p className="mt-3">{i.summary}</p>
        {i.root_cause && <p className="mt-2 rounded-lg border border-line bg-raised/60 p-2"><span className="text-muted">Root cause (agent assessment): </span>{i.root_cause}</p>}
        {can("incidents:manage") && !!NEXT[i.status].length && (
          <div className="mt-3 flex flex-wrap gap-2">
            {NEXT[i.status].map((s) => <Button key={s} size="sm" variant="outline" disabled={change.isPending} onClick={() => change.mutate(s)}>Mark {s}</Button>)}
          </div>
        )}
        {change.error && <Notice>{errorMessage(change.error)}</Notice>}
        <h3 className="mt-4 mb-2 text-xs font-semibold text-muted">Timeline</h3>
        <ol className="space-y-2 border-l border-line pl-3">
          {i.events.map((e) => (
            <li key={e.id} className="text-xs"><p className="text-muted">{when(e.created_at)} · {e.actor} · {label(e.kind)}</p><p>{e.message}</p></li>
          ))}
        </ol>
      </Card>
    )}</Loaded>
  );
}

function Incidents() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const select = useParam("/incidents", "id");
  const selected = useSearchParams().get("id");
  const [status, setStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["incidents", status], queryFn: () => api<Incident[]>(`/incidents${status && `?status=${status}`}`), refetchInterval: 10_000 });
  return (
    <Page title="Incident Management" needsSimulator subtitle="Opened automatically by detection, prediction and security rules, or by hand."
      actions={<div className="flex gap-2">
        <Select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option><option value="active">Active</option><option value="resolved">Resolved</option>
        </Select>
        {can("incidents:manage") && <Button variant="outline" onClick={() => setCreating(!creating)}>New incident</Button>}
      </div>}>
      {creating && (
        <Card title="Open an incident">
          <ActionForm submitLabel="Create incident" onSubmit={async (v) => {
            const made = await api<Incident>("/incidents", { method: "POST", body: { title: v.title, severity: v.severity, summary: v.summary } });
            await queries.invalidateQueries({ queryKey: ["incidents"] });
            setCreating(false); select(made.id);
          }}>
            <Field label="Title" name="title" required minLength={3} />
            <Field label="What happened" name="summary" />
            <label className="block text-xs text-muted">Severity
              <Select name="severity" defaultValue="medium" className="mt-1 block"><option>critical</option><option>high</option><option>medium</option><option>low</option></Select>
            </label>
          </ActionForm>
        </Card>
      )}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Incidents">
          <Loaded query={list} empty="No incidents. Inject a fault from the Command Center to create one.">{(rows) => (
            <ul className="divide-y divide-line">
              {rows.map((i) => (
                <li key={i.id}>
                  <button onClick={() => select(i.id)} aria-current={selected === i.id}
                    className={cn("flex w-full cursor-pointer flex-wrap items-center gap-2 py-2 text-left hover:text-accent", selected === i.id && "text-accent")}>
                    <span className="text-muted">#{i.number}</span><Severity value={i.severity} /><State value={i.status} />
                    <span className="min-w-0 flex-1 truncate">{i.title}</span><span className="text-xs text-muted">{when(i.detected_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}</Loaded>
        </Card>
        {selected ? <Detail id={selected} /> : <Card><p className="text-muted">Select an incident to see its timeline.</p></Card>}
      </div>
    </Page>
  );
}

export default function Route() {
  return <Suspense><Incidents /></Suspense>;
}
