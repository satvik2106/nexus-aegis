# Task checklist

`[x]` = built **and** verified by the test or check named. `[ ]` = not started.
Last full verification: 2026-12-30. 64 backend tests, 7 frontend unit tests, 4 browser tests, the five demo scenarios, backend lint and frontend type-check all pass.

## Phase 1 — Foundation ✅

- [x] Architecture, roadmap and checklist documents
- [x] Monorepo: `backend/`, `frontend/`, `simulator/`, `infrastructure/`, `scripts/`, `docs/`
- [x] PostgreSQL (pgvector image), Redis, Alembic migrations, Mailpit for local mail
- [x] Registration with organization creation, login, logout — `test_auth.py`, `e2e/identity.spec.ts`
- [x] Argon2id passwords; login failures indistinguishable for unknown vs. wrong — `test_login_failures_are_indistinguishable`
- [x] Short-lived JWT in memory + rotating HttpOnly refresh cookie; reuse revokes the session — `test_refresh_rotates_and_reuse_kills_the_session`
- [x] Forgot / reset password by emailed single-use link; resets end all sessions — `test_password_reset_flow`, browser test reads the real email
- [x] Organization onboarding by emailed invitation, including existing accounts — `test_tenancy.py`
- [x] RBAC (owner, admin, engineer, analyst, viewer) checked by permission; no granting above your own rank; last owner protected
- [x] Tenant isolation in queries **and** PostgreSQL row-level security — `test_row_level_security_holds_without_application_filters`
- [x] Append-only audit log for the application role — `test_audit_log_is_append_only_for_the_application`
- [x] Rate limits on login, registration, reset and invitations (fail closed)
- [x] Consistent error shape with request IDs; validation errors never echo input
- [x] Client address in audit log cannot be forged — `e2e`: forged `X-Forwarded-For` test
- [x] Pages: login, register, forgot/reset password, accept invitation, User Management, Settings (profile, password, organization, audit log)
- [x] Role-based navigation; responsive layout checked at 390 px
- [x] One-command start (`scripts/start.ps1` / `start.sh`); secrets generated, never committed

## Phase 2 — Telemetry ✅

- [x] Simulator: 8 nodes from one image (gateway, auth, user, payment, inventory, notification, database, queue)
- [x] Services do real work: SQL against their own PostgreSQL, queue publish/consume, HTTP calls between services
- [x] Fault proxies in front of the simulated database and queue (outages and latency are real network behaviour)
- [x] Faults: unavailable, latency, error rate, memory pressure (real allocation), traffic spike, suspicious logins
- [x] Collector worker: metrics, logs and spans stored per tenant, status derived, retention pruning
- [x] Status flapping prevented (idle windows keep state; recovery needs 2 healthy readings) — `test_recovery_needs_consecutive_healthy_readings`, live check
- [x] WebSocket live updates; token sent as first message, closes on expiry, origin checked
- [x] Simulator connection owned by one organization; other tenants see nothing — `test_simulator_and_its_data_belong_to_one_organization`
- [x] Command Center: KPIs, live topology, request/error/latency charts, health heatmap, event feed, fault controls
- [x] Infrastructure Map: dependency graph, upstream/downstream impact, per-service metrics, logs, trace waterfall
- [x] Live cascade verified: database outage degrades exactly its dependents — `scripts/verify_outage.py`, `e2e/command-center.spec.ts`

## Phase 3 — Intelligence ✅

- [x] Isolation Forest trained on synthetic data, versioned, tamper-checked — `test_bundled_model_loads_and_flags_a_latency_spike`, `test_tampered_model_is_refused`
- [x] Memory exhaustion forecast, labelled as a projection — `test_memory_forecast_is_a_labelled_projection`
- [x] Detections correlate into incidents; a recurrence is investigated again — `test_degradations_correlate_into_one_incident`
- [x] LangGraph agent workflow with PostgreSQL checkpoints, human approval and validation; deterministic provider by default — `test_investigation_finds_root_cause_waits_for_approval_and_validates`
- [x] Challenge and follow-up; invented evidence removed — `test_challenge_excludes_the_rejected_hypothesis`, `test_invented_evidence_is_removed_and_counted`
- [x] Hybrid + graph retrieval with citations and document access control — `test_retrieval_is_hybrid_cited_and_respects_document_access`
- [x] MCP server with scoped tokens and logged tools; agent card — `test_mcp_requires_a_scoped_token_and_runs_tools`, `test_agent_card_lists_skills_and_tools`

## Phase 4 — Digital Twin and security ✅

- [x] Blast radius and what-if projections — `test_twin_*`
- [x] Brute-force, spraying and compromise detection — `test_defense.py`
- [x] Trivy, Semgrep and SBOM import, OWASP view, posture score, RBAC matrix — `test_scans_import_into_vulnerabilities_sbom_owasp_and_posture`

## Phase 5 — Remediation ✅

- [x] Isolated sandbox runner; patch guard; before/after tests — `test_sandbox_runner_fixes_isolation_and_rejects_unsafe_input`, `test_guard_rejects_dangerous_patches`
- [x] Second-person approval, deploy and rollback; unvetted patches never deployed — `test_remediation.py`
- [x] OPA policy agrees with the Python policy — `test_rego_policy_agrees_with_the_python_policy`

## Phase 6 — Experience ✅

- [x] War Room, Incidents, Predictive, Cyber Defense, Remediation Lab, Knowledge Graph, Digital Twin, Agent Observatory, AI Governance, Integrations — `e2e/platform.spec.ts`

## Phase 7 — Quality and deployment

- [x] OpenTelemetry with Prometheus, Loki, Tempo, Grafana (`--profile observability`) — metrics, logs and traces seen arriving
- [x] Kubernetes manifests — 52 resources pass kubeconform; no HIGH or CRITICAL Trivy findings
- [x] Terraform — `validate` and `fmt -check` pass
- [x] Security scan — no vulnerabilities, secrets or Semgrep findings (one Semgrep rule timed out on `agents/graph.py`)
- [x] `scripts/demo.py` runs all five scenarios
- [x] API, data model, security, demo, resume and interview documents
- [x] CI on GitHub Actions: all 5 jobs pass (2026-12-30)
- [ ] Kubernetes deployment to a cluster (never applied)
- [ ] `terraform apply` (never applied)
- [ ] Claude provider against the live API (no automated test, never run)
- [ ] Grafana dashboard checked visually

## Known limitations
- One simulator per installation; only one organization can connect it at a time.
- The sandbox runner needs a Docker socket and is not deployed on Kubernetes, so code patches are unavailable there.
- `next dev` does not proxy WebSockets; use the composed stack for live updates.
