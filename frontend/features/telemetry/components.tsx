"use client";

import { CircleAlert, CircleCheck, CircleHelp, CircleX, FlaskConical } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { STATUS, fmt } from "./format";
import { Badge, Card } from "@/components/ui/primitives";
import type { Point, Status } from "@/types/api";

const ICONS = { healthy: CircleCheck, degraded: CircleAlert, down: CircleX, unknown: CircleHelp };

/** Status is never color alone: icon and label travel with it. */
export function StatusBadge({ status }: { status: Status }) {
  const Icon = ICONS[status];
  return <Badge tone={STATUS[status].tone}><Icon className="mr-1 size-3" aria-hidden />{STATUS[status].label}</Badge>;
}

export function SimulationLabel() {
  return (
    <Badge tone="accent">
      <FlaskConical className="mr-1 size-3" aria-hidden />Simulated environment
    </Badge>
  );
}

export function Stat({ label, value, detail }: { label: string; value: string; detail?: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface/80 p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {detail && <div className="mt-1 text-xs text-muted">{detail}</div>}
    </div>
  );
}

/** One measure per chart: different units never share an axis. */
export function TrendChart({ title, data, field, format }: {
  title: string; data: Point[]; field: keyof Point; format: (v: number) => string;
}) {
  const id = `fill-${String(field)}`;
  return (
    <Card title={title}>
      <div className="h-40" role="img" aria-label={`${title} over time`}>
        {data.length < 2 ? (
          <p className="grid h-full place-items-center text-muted">Collecting data…</p>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <defs>
                <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#338ced" stopOpacity={0.35} />
                  <stop offset="100%" stopColor="#338ced" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="#1f2942" vertical={false} />
              <XAxis dataKey="ts" tickFormatter={fmt.time} stroke="#8d98b5" fontSize={10} tickLine={false} axisLine={false} minTickGap={40} />
              <YAxis tickFormatter={(v) => format(v)} stroke="#8d98b5" fontSize={10} tickLine={false} axisLine={false} width={52} />
              <Tooltip
                contentStyle={{ background: "#131a2c", border: "1px solid #1f2942", borderRadius: 8, fontSize: 12 }}
                labelFormatter={(v) => fmt.time(String(v))}
                formatter={(v) => [format(Number(v)), title]}
                cursor={{ stroke: "#8d98b5", strokeDasharray: "3 3" }}
              />
              <Area type="monotone" dataKey={field as string} stroke="#338ced" strokeWidth={2} fill={`url(#${id})`}
                isAnimationActive={false} connectNulls />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
    </Card>
  );
}
