"use client";

import "@xyflow/react/dist/style.css";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { Database, Network, Radio, Server } from "lucide-react";
import { useMemo } from "react";
import { STATUS, fmt } from "./format";
import { cn } from "@/lib/utils";
import type { Service } from "@/types/api";

const KIND_ICON = { gateway: Network, service: Server, database: Database, queue: Radio };
const WIDTH = 190;
const GAP_X = 30;
const GAP_Y = 120;

type ServiceNode = Node<{ service: Service; selected: boolean }, "service">;

function ServiceCard({ data }: NodeProps<ServiceNode>) {
  const { service, selected } = data;
  const Icon = KIND_ICON[service.kind];
  const status = STATUS[service.status];
  return (
    <div className={cn("rounded-lg border bg-raised px-3 py-2 text-left shadow-lg transition", selected ? "border-accent ring-2 ring-accent/40" : "border-line")}
      style={{ width: WIDTH, borderLeft: `4px solid ${status.color}` }}>
      <Handle type="target" position={Position.Top} className="opacity-0" />
      <div className="flex items-center gap-2">
        <Icon className="size-4 shrink-0 text-muted" aria-hidden />
        <span className="truncate text-xs font-medium text-fg">{service.name}</span>
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-muted">
        <span style={{ color: status.color }}>{status.label}</span>
        <span className="tabular-nums">p95 {fmt.ms(service.latest?.latency_p95_ms)}</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="opacity-0" />
    </div>
  );
}

const nodeTypes = { service: ServiceCard };

/** Layered layout: each service sits one row above the deepest thing it depends on. */
export function layout(services: Service[]): Record<string, { x: number; y: number }> {
  const byKey = new Map(services.map((s) => [s.key, s]));
  const depth = new Map<string, number>();
  const visit = (key: string, seen: Set<string>): number => {
    if (depth.has(key)) return depth.get(key)!;
    if (seen.has(key)) return 0; // cycle guard
    seen.add(key);
    const deps = byKey.get(key)?.depends_on.filter((d) => byKey.has(d)) ?? [];
    const value = deps.length ? 1 + Math.max(...deps.map((d) => visit(d, seen))) : 0;
    depth.set(key, value);
    return value;
  };
  services.forEach((s) => visit(s.key, new Set()));
  const max = Math.max(0, ...depth.values());
  const rows = new Map<number, string[]>();
  for (const s of [...services].sort((a, b) => a.key.localeCompare(b.key))) {
    const row = max - depth.get(s.key)!;
    rows.set(row, [...(rows.get(row) ?? []), s.key]);
  }
  const widest = Math.max(...[...rows.values()].map((r) => r.length));
  const positions: Record<string, { x: number; y: number }> = {};
  for (const [row, keys] of rows) {
    const offset = ((widest - keys.length) * (WIDTH + GAP_X)) / 2;
    keys.forEach((key, i) => { positions[key] = { x: offset + i * (WIDTH + GAP_X), y: row * GAP_Y }; });
  }
  return positions;
}

export function Topology({ services, selected, onSelect, className }: {
  services: Service[]; selected?: string | null; onSelect?: (key: string) => void; className?: string;
}) {
  const statusOf = useMemo(() => new Map(services.map((s) => [s.key, s.status])), [services]);
  const positions = useMemo(() => layout(services), [services.map((s) => s.key + s.depends_on.join()).join("|")]); // eslint-disable-line react-hooks/exhaustive-deps
  const nodes: ServiceNode[] = services.map((s) => ({
    id: s.key, type: "service", position: positions[s.key], draggable: false,
    data: { service: s, selected: s.key === selected },
  }));
  const edges: Edge[] = services.flatMap((s) => s.depends_on.map((d) => {
    const broken = statusOf.get(d) === "down" || statusOf.get(d) === "degraded";
    return {
      id: `${s.key}->${d}`, source: s.key, target: d, animated: !broken,
      style: { stroke: broken ? "var(--color-bad)" : "#3a4a70", strokeWidth: broken ? 2 : 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: broken ? "#f87171" : "#3a4a70" },
    };
  }));
  return (
    <div className={cn("h-[420px] rounded-xl border border-line bg-bg/60", className)} aria-label="Service dependency graph">
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView proOptions={{ hideAttribution: true }}
        nodesConnectable={false} onNodeClick={(_, node) => onSelect?.(node.id)} colorMode="dark" minZoom={0.3}>
        <Background color="#1f2942" gap={24} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
