export type Role = "owner" | "admin" | "engineer" | "analyst" | "viewer";

export interface Organization { id: string; name: string; slug: string; role: Role }
export interface Session {
  user: { id: string; email: string; full_name: string };
  organization: Organization;
  organizations: Organization[];
  permissions: string[];
}
export interface TokenResponse extends Session { access_token: string; expires_in: number }
export interface Member { user_id: string; email: string; full_name: string; role: Role; joined_at: string }
export interface Invitation { id: string; email: string; role: Role; created_at: string; expires_at: string }
export interface AuditEntry {
  id: string; created_at: string; action: string; actor_email: string | null;
  target_type: string | null; ip_address: string | null;
}
export interface Page<T> { items: T[]; total: number; limit: number; offset: number }

export type Status = "healthy" | "degraded" | "down" | "unknown";
export interface MetricValues {
  cpu_percent: number | null; memory_mb: number | null; request_rate: number | null;
  error_rate: number | null; latency_p50_ms: number | null; latency_p95_ms: number | null;
}
export interface Service {
  id: string; key: string; name: string; kind: "gateway" | "service" | "database" | "queue";
  status: Status; last_seen_at: string | null; depends_on: string[]; latest: MetricValues | null;
}
export interface SimulationState { connected: boolean; available: boolean; source: string; fault_targets: Record<string, string[]> }
export interface Point extends Partial<MetricValues> { ts: string }
export interface Overview {
  source: string; window_minutes: number; counts: Record<Status, number>; availability_percent: number | null;
  request_rate: number | null; error_rate: number | null; latency_p95_ms: number | null;
  series: Point[]; heatmap: Record<string, { ts: string; status: Status }[]>;
}
export interface LogEntry { id: number; ts: string; service_key: string; level: "info" | "warning" | "error"; message: string; trace_id: string | null; attributes: Record<string, unknown> }
export interface TraceSummary { trace_id: string; started_at: string; duration_ms: number; spans: number; ok: boolean }
export interface SpanEntry { span_id: string; parent_span_id: string | null; service_key: string; name: string; ts: string; duration_ms: number; ok: boolean }
export interface PlatformEvent { id: string; created_at: string; severity: "info" | "warning" | "critical"; title: string }
