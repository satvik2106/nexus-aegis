# Resume description

## One line
Built NEXUS AEGIS, an AI operations platform that detects, investigates and remediates failures in a
fault-injectable microservice estate, with human approval on every change.

## Bullets (pick three or four)
- Designed a nine-agent LangGraph workflow with PostgreSQL checkpoints, structured outputs, evidence citations
  and a human approval gate checkpointed in the database; runs rule-based by default or with Claude.
- Built multi-tenant FastAPI and Next.js services with RBAC and PostgreSQL row-level security, rotating refresh
  tokens and an append-only audit log, covered by tests that query without application filters.
- Implemented a remediation pipeline that reproduces a code defect, patches it and tests it in a network-less,
  resource-limited container, and deploys only a build identical to what was tested.
- Added anomaly detection (Isolation Forest plus statistical rules), memory-exhaustion forecasting, a
  queueing-model digital twin and hybrid + graph retrieval over runbooks in pgvector.
- Exposed the platform through an authenticated MCP server (12 tools, scoped expiring tokens, full call log).
- Delivered Docker Compose, Kubernetes, Terraform, CI and an OpenTelemetry, Prometheus, Loki, Tempo and
  Grafana profile.

## Say it accurately
The telemetry is from a local simulator, not production. Model metrics are measured on synthetic data.
Terraform has not been applied to a cloud account. No users or business impact should be claimed.
