# Development roadmap

Each phase ends with: tests run, critical errors fixed, earlier modules re-checked, checklist updated.

| Phase | Scope | Exit criteria |
|---|---|---|
| 1 Foundation | Docs, monorepo, database, auth, RBAC, tenancy, app shell, Compose | Register, log in, reset password, manage members; isolation tests pass; `docker compose up` works from clean |
| 2 Telemetry | Simulator estate, fault injection, collection, live stream, topology, command center | A database outage visibly degrades dependents in the UI using collected data |
| 3 Intelligence | ML detection, incidents, agents on LangGraph, knowledge retrieval, MCP | Injected fault leads to detection, incident and evidence-cited investigation |
| 4 Twin and security | Blast radius, what-if simulation, security detections, scanners, SBOM | Scenarios 3 and 5 reproducible |
| 5 Remediation | Sandbox runner, patches, tests, scans, approvals, rollback | Scenario 4 end to end; unapproved action is rejected |
| 6 Experience | All 14 pages, War Room, governance, responsiveness | No dead controls |
| 7 Quality and deployment | E2E, security scans, performance, Kubernetes, Terraform, CI, docs | Acceptance criteria verified on a clean checkout |

A page appears in navigation in the phase that makes it functional, so the product never contains dead links.

## Dependencies

| Needed | Status on this machine | Plan |
|---|---|---|
| Python 3.12, Node 22, Git, Docker + Compose | Installed | Use directly |
| PostgreSQL, Redis | Not installed | Containers |
| Trivy, Semgrep, OPA | Not installed | Official containers (phases 4–5) |
| Terraform, gh | Not installed | Terraform validated in a container (phase 7); gh not required |
| Kubernetes | `kubectl` present, cluster not running | Validate manifests; a live deploy is optional |
| LLM API key | Not configured for this app | Deterministic provider by default; `NEXUS_LLM_API_KEY` opts in |

## Risks

- **Memory:** about 8 GB is available to Docker. The core stack must stay small; observability is an optional profile.
- **OneDrive:** `node_modules` and build output sit in a synced folder. If builds fail on file locks, pause sync or move the repository.
- **Docker socket:** needed by the sandbox runner; see ARCHITECTURE.md §9.
