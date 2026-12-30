"use client";

import "@xyflow/react/dist/style.css";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Background, Controls, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { useState } from "react";
import { ActionForm, errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Field, Notice, Select } from "@/components/ui/primitives";
import { Loaded, Page, label } from "@/features/intel/common";
import { layout } from "@/features/telemetry/topology";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Service } from "@/types/api";
import type { Citation, GraphData, KnowledgeDoc } from "@/types/intel";

const box = (accent: boolean) => ({ background: "#131a2c", color: "#e6eaf5", border: `1px solid ${accent ? "#4f8cff" : "#1f2942"}`, borderRadius: 8, fontSize: 11, width: 170 });

function Graph({ data, selected, onSelect }: { data: GraphData; selected: string | null; onSelect: (docId: string | null) => void }) {
  const services = data.nodes.filter((n) => n.type === "service");
  const documents = data.nodes.filter((n) => n.type === "document");
  const positions = layout(services.map((s) => ({ key: s.id, depends_on: data.edges.filter((e) => e.type === "depends_on" && e.source === s.id).map((e) => e.target) }) as unknown as Service));
  const nodes: Node[] = [
    ...services.map((s) => ({ id: s.id, position: positions[s.id], data: { label: s.label }, style: box(true), draggable: false })),
    ...documents.map((d, n) => ({ id: d.id, position: { x: (n % 5) * 200, y: 430 + Math.floor(n / 5) * 70 }, data: { label: d.label }, style: box(d.id === `doc:${selected}`), draggable: false })),
  ];
  const edges: Edge[] = data.edges.map((e) => {
    const active = e.source === `doc:${selected}`;
    // Documents sit below the services, so a mention is drawn downwards from the service (handles are top and bottom).
    const [source, target] = e.type === "mentions" ? [e.target, e.source] : [e.source, e.target];
    return { id: `${e.source}>${e.target}`, source, target, animated: active,
      style: { stroke: e.type === "depends_on" ? "#4a5c8a" : active ? "#8b5cf6" : "#232c45", strokeDasharray: e.type === "mentions" ? "4 4" : undefined } };
  });
  return (
    <div className="h-[520px] rounded-xl border border-line bg-bg/60" aria-label="Knowledge graph of documents and services">
      <ReactFlow nodes={nodes} edges={edges} fitView minZoom={0.2} nodesConnectable={false} colorMode="dark" proOptions={{ hideAttribution: true }}
        onNodeClick={(_, n) => onSelect(n.id.startsWith("doc:") ? n.id.slice(4) : null)}>
        <Background color="#1f2942" gap={24} /><Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

export default function Route() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const [query, setQuery] = useState("");
  const [asked, setAsked] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const graph = useQuery({ queryKey: ["graph"], queryFn: () => api<GraphData>("/knowledge/graph") });
  const docs = useQuery({ queryKey: ["documents"], queryFn: () => api<KnowledgeDoc[]>("/knowledge/documents") });
  const search = useQuery({ queryKey: ["search", asked], queryFn: () => api<{ results: Citation[]; embedding: string }>(`/knowledge/search?q=${encodeURIComponent(asked)}`), enabled: asked.length >= 3 });
  const doc = useQuery({ queryKey: ["document", selected], queryFn: () => api<KnowledgeDoc & { content: string }>(`/knowledge/documents/${selected}`), enabled: !!selected });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/knowledge/documents/${id}`, { method: "DELETE" }),
    onSuccess: () => { setSelected(null); queries.invalidateQueries(); },
  });
  return (
    <Page title="Knowledge Graph" needsSimulator subtitle="Runbooks, postmortems and policies linked to the services they describe. You only see documents your role may read.">
      <Card title="Search">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); setAsked(query); }}>
          <input aria-label="Search knowledge" value={query} minLength={3} required onChange={(e) => setQuery(e.target.value)} placeholder="payment errors after a database outage"
            className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-bg/60 px-3" />
          <Button type="submit">Search</Button>
        </form>
        {asked && <Loaded query={search}>{(s) => (
          <div className="mt-3 space-y-2">
            {!s.results.length && <p className="text-muted">No passages matched.</p>}
            {s.results.map((r, n) => (
              <button key={n} className="block w-full cursor-pointer rounded-lg border border-line p-3 text-left hover:border-accent" onClick={() => r.document_id && setSelected(r.document_id)}>
                <p className="font-medium">[{n + 1}] {r.title}</p><p className="text-xs text-muted">{r.snippet}</p>
                {!!r.path?.length && <p className="mt-1 text-[11px] text-accent">Reached through {r.path.join(" → ")}</p>}
              </button>
            ))}
            <p className="text-[11px] text-muted">Retrieval: {s.embedding}.</p>
          </div>
        )}</Loaded>}
      </Card>
      <Loaded query={graph}>{(g) => <Graph data={g} selected={selected} onSelect={setSelected} />}</Loaded>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Documents">
          <Loaded query={docs} empty="No documents.">{(rows) => (
            <ul className="divide-y divide-line">{rows.map((d) => (
              <li key={d.id}><button onClick={() => setSelected(d.id)} className="flex w-full cursor-pointer flex-wrap items-center gap-2 py-2 text-left hover:text-accent">
                <span className="flex-1">{d.title}</span><Badge>{d.kind}</Badge><Badge tone={d.min_role === "viewer" ? "neutral" : "warn"}>{d.min_role}+</Badge></button></li>
            ))}</ul>
          )}</Loaded>
        </Card>
        <div className="space-y-4">
          {selected && (
            <Card title={doc.data?.title ?? "Document"} actions={can("knowledge:manage") && <Button size="sm" variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(selected)}>Delete</Button>}>
              <Loaded query={doc}>{(d) => <><p className="mb-2 text-xs text-muted">{label(d.kind)} · {d.source} · mentions {d.services.join(", ") || "no services"}</p><pre className="max-h-80 overflow-y-auto font-sans text-xs whitespace-pre-wrap">{d.content}</pre></>}</Loaded>
              {remove.error && <Notice>{errorMessage(remove.error)}</Notice>}
            </Card>
          )}
          {can("knowledge:manage") && (
            <Card title="Add a document">
              <ActionForm submitLabel="Add document" success="Document added and indexed." onSubmit={async (v, form) => {
                await api("/knowledge/documents", { method: "POST", body: { title: v.title, kind: v.kind, content: v.content, min_role: v.min_role } });
                form.reset(); await queries.invalidateQueries();
              }}>
                <Field label="Title" name="title" required minLength={3} />
                <label className="block text-xs text-muted">Content (Markdown)
                  <textarea name="content" required minLength={20} rows={6} className="mt-1 w-full rounded-lg border border-line bg-bg/60 p-2 text-fg" /></label>
                <div className="flex flex-wrap gap-3 text-xs text-muted">
                  <label>Kind <Select name="kind" defaultValue="note"><option>runbook</option><option>postmortem</option><option>architecture</option><option>policy</option><option>note</option></Select></label>
                  <label>Readable by <Select name="min_role" defaultValue="viewer"><option value="viewer">everyone</option><option value="analyst">analyst+</option><option value="engineer">engineer+</option><option value="admin">admin+</option></Select></label>
                </div>
              </ActionForm>
            </Card>
          )}
        </div>
      </div>
    </Page>
  );
}
