import type { Status } from "@/types/api";

export const fmt = {
  ms: (v: number | null | undefined) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`),
  pct: (v: number | null | undefined, digits = 1) => (v == null ? "—" : `${(v * 100).toFixed(digits)}%`),
  rate: (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)}/s`),
  mb: (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v)} MB`),
  num: (v: number | null | undefined, digits = 1) => (v == null ? "—" : v.toFixed(digits)),
  time: (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
};

export const STATUS: Record<Status, { label: string; color: string; tone: "ok" | "warn" | "bad" | "neutral" }> = {
  healthy: { label: "Healthy", color: "var(--color-ok)", tone: "ok" },
  degraded: { label: "Degraded", color: "var(--color-warn)", tone: "warn" },
  down: { label: "Down", color: "var(--color-bad)", tone: "bad" },
  unknown: { label: "No data", color: "var(--color-muted)", tone: "neutral" },
};
