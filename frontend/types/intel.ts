export type Severity = "critical" | "high" | "medium" | "low";
export type IncidentStatus = "open" | "investigating" | "mitigated" | "resolved";

export interface Incident {
  id: string; number: number; title: string; severity: Severity; status: IncidentStatus; source: string;
  service_key: string | null; summary: string; root_cause: string | null; detected_at: string;
  mitigated_at: string | null; resolved_at: string | null; updated_at: string;
}
export interface IncidentEvent { id: string; kind: string; actor: string; message: string; created_at: string }
export interface Run {
  id: string; incident_id: string; parent_run_id: string | null; mode: "investigate" | "challenge" | "followup";
  status: "queued" | "running" | "awaiting_approval" | "completed" | "failed"; provider: string; model: string;
  prompt: string | null; input_tokens: number; output_tokens: number; cost_usd: number | null; error: string | null;
  result: Record<string, unknown>; created_at: string; finished_at: string | null;
}
export interface Approval {
  id: string; incident_id: string; run_id: string | null; action: string; risk: string;
  status: "pending" | "approved" | "rejected" | "expired";
  subject: { description?: string; target?: string | null; tradeoffs?: string[]; reversible?: boolean };
  policy: { checks?: string[]; violations?: string[]; engine?: string };
  reason: string | null; requested_by: string | null; decided_by: string | null; created_at: string; decided_at: string | null;
}
export interface IncidentDetail extends Incident { events: IncidentEvent[]; runs: Run[]; approvals: Approval[] }

export interface Evidence { id: string; tool: string; summary: string }
export interface Hypothesis { service: string; cause: string; confidence: number; evidence_ids: string[]; rationale: string }
export interface Finding { title: string; detail: string; confidence: number; evidence_ids: string[] }
export interface AgentMessage {
  id: string; agent: string; kind: string; summary: string; confidence: number | null; challenged: boolean; created_at: string;
  input_tokens: number; output_tokens: number;
  content: {
    findings?: Finding[]; hypotheses?: Hypothesis[]; excluded?: string[]; checks?: string[]; answer?: string;
    question?: string; rationale?: string; specialists?: string[];
    options?: { id: string; description: string; risk: string; tradeoffs: string[] }[]; recommended?: string;
    citations_detail?: Citation[];
    _meta?: { evidence?: Evidence[]; provider_fallback?: string | null; invented_evidence_ids_removed?: number };
  };
}
export interface ToolCall {
  id: string; run_id?: string | null; agent: string; tool: string; caller?: "agent" | "mcp";
  arguments: Record<string, unknown>; ok: boolean; duration_ms: number; result_summary: string | null;
  error: string | null; created_at: string;
}
export interface Evaluation { metric: string; score: number; passed: boolean }
export interface RunDetail extends Run { messages: AgentMessage[]; tool_calls: ToolCall[]; evaluations: Evaluation[] }

export interface Citation { document_id?: string; title: string; snippet: string; score?: number; path?: string[] | null; kind?: string }
export interface KnowledgeDoc { id: string; title: string; kind: string; source: string; min_role: string; services: string[]; length: number }
export interface GraphData {
  nodes: { id: string; type: "document" | "service"; label: string; kind?: string; status?: string }[];
  edges: { source: string; target: string; type: "mentions" | "depends_on" }[];
}

export interface Anomaly { id: string; ts: string; service: string; detector: string; metric: string; score: number; value: number | null }
export interface Forecast { service: string; slope_mb_per_min: number; r2: number; current_mb: number; limit_mb: number; minutes_to_limit: number; window_s: number; method: string }
export interface ModelInfo {
  version: string; algorithm: string; features: string[]; threshold: number; trained_at: string; sha256: string;
  metrics: Record<string, unknown>;
}

export interface SecurityOverview {
  outcomes: Record<string, number>;
  top_sources: { source_ip: string; events: number; failures: number; accounts: number }[];
  series: { ts: string; failure: number; success: number; blocked: number }[];
  posture: Posture;
}
export interface Posture { score: number; grade: string; method: string; deductions: { category: string; points: number; reason: string }[] }
export interface SecurityAlert {
  id: string; rule: string; source_ip: string; severity: Severity; confidence: number; title: string; detail: string;
  mitre: string | null; last_seen: string; event_count: number; status: "open" | "resolved"; incident_id: string | null;
}
export interface Vulnerability {
  id: string; scanner: string; rule_id: string; package: string | null; installed_version: string | null;
  fixed_version: string | null; severity: string; title: string; location: string; owasp: string | null;
}
export interface Scan { id: string; kind: string; target: string; created_at: string; summary: { findings: number; components: number } }

export interface TwinNode { offered_rps: number; utilisation: number | null; latency_ms: number; path_success: number; state: "ok" | "stressed" | "saturated" | "down" }
export interface TwinState { success_rate: number; latency_ms: number; bottleneck: string | null; nodes: Record<string, TwinNode> }
export interface TwinModel {
  method: string; current: TwinState; safe_rate_limit_rps: number;
  context: { entry_rps: number; entry_source: string; investigate_s: number; investigate_source: string };
  analytics: {
    single_points_of_failure: string[]; critical_path: { path: string[]; base_latency_ms: number };
    failure_impact: { service: string; success_rate_if_down: number; blast_radius: number }[];
  };
  calibration: { service: string; model_latency_ms: number; observed_p50_ms: number | null }[];
}
export interface Brief { success_rate: number; latency_ms: number; failed_rps: number; bottleneck: string | null }
export interface Strategy {
  id: string; label: string; executable: boolean; note?: string; outage_s?: number; failed_requests?: number;
  result?: Brief; timeline?: { steps: { step: string; seconds: number }[]; total_s: number };
}
export interface Simulation {
  id: string; kind: "failure" | "traffic"; created_at: string;
  result: {
    strategies: Strategy[]; recommended: string; baseline: TwinState; during_failure?: TwinState; surge?: TwinState;
    blast_radius?: { service: string; hops: number }[];
  };
}

export interface TestRun { tests?: { passed: number; failed: number; total: number; cases: { name: string; passed: boolean; message: string | null }[] } }
export interface PlanSummary {
  id: string; title: string; status: string; release: string; generator: string; error: string | null;
  incident_id: string | null; approval_id: string | null; deployed_release: string | null; created_at: string;
  tests_before: { passed: number; total: number } | null; tests_after: { passed: number; total: number } | null;
}
export interface Plan extends PlanSummary {
  rationale: string; diff: string; before: TestRun; after: TestRun;
  security: { guard?: string[]; ran?: boolean; issues?: { id: string; severity: string; text: string; line: number }[]; isolation?: Record<string, string | number> };
  tradeoffs: { label: string; pro: string; con: string }[];
}
export interface Execution { id: string; created_at: string; action: string; target: string; status: string; actor: string; message: string; approved_by: string | null }
