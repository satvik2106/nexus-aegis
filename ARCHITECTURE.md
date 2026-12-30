# NEXUS AEGIS — Architecture

*Predict. Investigate. Defend. Recover. Evolve.*

The design as built. [TASK_CHECKLIST.md](TASK_CHECKLIST.md) records how each part was verified.

## 1. Principles

1. **Modular monolith.** One backend codebase with domain modules. Extra processes exist only where isolation or load requires them.
2. **Nothing is presented as real unless it is.** Telemetry comes from running simulator processes and is labelled `simulation`. Projections from the digital twin are labelled `projected`.
3. **Deterministic core, optional LLM.** Detection, correlation, graph analysis, ML and policy work without any model API. An LLM adds reasoning and narrative when explicitly configured.
4. **Agents propose, humans dispose.** No agent holds a credential that can change a non-sandbox environment.
5. **Tenant isolation in two layers.** Application queries are scoped by organization and PostgreSQL row-level security enforces the same rule.

## 2. System context

```mermaid
flowchart LR
  U[Operator browser] -->|HTTPS + WebSocket| WEB[Next.js web]
  WEB -->|/api proxy| API[FastAPI API]
  U -. WebSocket .-> API
  API --> PG[(PostgreSQL + pgvector)]
  API --> RD[(Redis)]
  API --> MAIL[SMTP / Mailpit]
  WK[Worker: collector, detectors, agents] --> PG
  WK --> RD
  WK -->|pull telemetry| SIM
  API -->|fault control| SIM
  subgraph SIM[Simulated estate]
    GW[api-gateway] --> AUTH[auth] & USR[user] & PAY[payment] & INV[inventory]
    PAY --> NOTIF[notification]
    AUTH & USR & PAY & INV --> DBP[db fault proxy] --> SDB[(sim PostgreSQL)]
    PAY & NOTIF --> MQP[queue fault proxy] --> SMQ[(sim Redis)]
  end
  API --> SR[sandbox-runner] -->|no network, resource limits| SBX[ephemeral container]
```

The simulated estate has its **own** database and broker, so a demo database outage cannot take down the platform.

## 3. Processes

| Process | Responsibility | Why separate |
|---|---|---|
| `web` | Next.js UI | Different runtime |
| `api` | REST, WebSocket, auth | Request path |
| `worker` | Telemetry collection, detection, agent workflows | Long-running work must not block requests |
| `sim-*` | Eight nodes (six services, a database and a queue, the last two behind fault proxies), one codebase | They are the system being observed |
| `sandbox-runner` | Starts isolated remediation containers | Sole holder of the Docker socket |
| `mcp` | MCP server for external agents | Separate authentication and exposure |
| `opa` | Evaluates the remediation policy | Policy is reviewable on its own |
| `postgres`, `redis`, `mailpit` | State, pub/sub and rate limits, local mail | Infrastructure |

## 4. Backend layout

```
backend/app/
  api/         HTTP and WebSocket routers, one per domain
  core/        config, database, security, errors, rate limiting, observability
  models/      SQLAlchemy models
  schemas/     Pydantic request and response contracts
  services/    collection, detection, incidents, identity
  agents/      LangGraph graph, tools, providers, output schemas, evaluation
  ml/          features, detectors, bundled model artifacts
  knowledge/   embeddings and hybrid + graph retrieval
  twin/        digital twin capacity model
  security/    detections, posture, scan import, attack surface, OWASP
  remediation/ patcher, sandbox client, policy, deploy, pipeline
  simulation/  topology of the simulated estate
  mcp_server.py, worker.py, main.py
```

## 5. Identity and access

- **Passwords:** Argon2id.
- **Access token:** JWT, 15 minutes, held in browser memory only.
- **Refresh token:** opaque, 256-bit, `HttpOnly` `SameSite=Strict` cookie, stored hashed, rotated on every use. Reuse of a rotated token revokes the whole family.
- **RBAC:** roles `owner`, `admin`, `engineer`, `analyst`, `viewer` map to permissions such as `services:read` or `approvals:decide`. The API checks permissions, never role names. Navigation is filtered for usability only; the API is the control.
- **Tenancy:** the active organization is a claim in the access token and is re-validated against memberships on each request.

### Row-level security

The API connects as `nexus_app`, a role that owns no tables. Each request transaction sets `app.current_org`; policies on tenant tables filter on it. Identity tables (`users`, `organizations`, `memberships`, tokens) are outside RLS because login must read them before an organization is known; their access is confined to the auth and member services. Migrations run as the owner role.

## 6. Data model

The entity diagram and tables are generated from the code: [docs/DATA-MODEL.md](docs/DATA-MODEL.md).
Conventions: UUID primary keys, `timestamptz`, foreign keys, check constraints for enumerations.

## 7. Telemetry

Simulator services do real work: HTTP calls to their dependencies, real SQL against `sim-postgres`, real queue operations. Faults change that behaviour (delays, refused connections, allocated memory, generated traffic), so symptoms propagate on their own.

The worker pulls each service's buffered metrics, log records and spans every few seconds and stores them in PostgreSQL, which is the source of truth for the UI and agents. New data is published on Redis and fanned out over WebSocket. Separately, the platform's own traces and logs can be exported through an OpenTelemetry Collector to Tempo and Loki, with Prometheus and Grafana (the optional `observability` profile).

## 8. Intelligence

- **ML:** Isolation Forest over windowed features plus robust statistics and trend estimation for leaks. Trained on synthetic data; validation metrics describe synthetic data only and are labelled so. Models are versioned files with a metadata record.
- **Agents:** a LangGraph graph with PostgreSQL checkpoints. Orchestrator plans; Observability, Cyber Defense, Predictive and Knowledge agents gather evidence; Root Cause ranks hypotheses; Remediation proposes; Validation tests; Governance gates. Each has its own tools and output schema. Every conclusion references stored evidence IDs.
- **Providers:** `deterministic` (default, rule-based, labelled as such in the UI) or `anthropic`. LLM output is validated against the schema and may only cite evidence IDs that exist.
- **Retrieval:** PostgreSQL full-text plus pgvector similarity over a local hashing embedding (lexical, not semantic), then expansion over the service graph.

## 9. Security boundaries

| Boundary | Control |
|---|---|
| Browser → API | JWT, CORS allow-list, same-site refresh cookie, rate limits |
| Tenant → tenant | Query scoping and RLS |
| Telemetry and documents → LLM | Labelled untrusted data; the model returns a fixed schema; no tool performs a change |
| AI-generated code → host | Never run on the host; ephemeral container, no network, read-only root, dropped capabilities, CPU, memory, PID and time limits |
| Docker socket | Only `sandbox-runner`, which accepts a fixed job shape, not arbitrary container options. This is still a high-privilege component and is documented as the main local risk |
| Sensitive actions | Approval by a permitted user who is not the requester, evaluated by policy (OPA) and audited |

## 10. Decisions

| Decision | Reason |
|---|---|
| PostgreSQL for relationships instead of a graph database | The graph is small; NetworkX handles algorithms |
| One simulator image with a `SERVICE_ROLE` switch | Eight copies of the same plumbing would drift |
| Fault proxies in front of sim database and broker | Outages and latency are real network behaviour, not flags |
| Pull-based telemetry | One direction of trust; a dead service is detected by the failed pull |
| Kubernetes and Terraform as deployment artifacts only | Local development uses Compose |
