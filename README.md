# NEXUS AEGIS

*Predict. Investigate. Defend. Recover. Evolve.*

An infrastructure intelligence platform: it watches a live, fault-injectable microservice estate, opens
incidents, has a team of agents investigate them with cited evidence, and fixes them **only after a human
approves**. Everything it observes is a local simulation and is labelled as such.

![AI War Room after a database outage](docs/screenshots/war-room.png)

## Quick start

Requires Docker Desktop (give it about 4 GB of memory) and Python 3 (only to generate secrets).

```powershell
./scripts/start.ps1        # Windows
./scripts/start.sh         # macOS / Linux
```

Open http://localhost:3000, create an organization, and press **Connect simulator**. No API key is needed.

| URL | What |
|---|---|
| http://localhost:3000 | Web app |
| http://localhost:3000/mcp | MCP server (create a token on the Integrations page) |
| http://localhost:8000/api/docs | API documentation (OpenAPI) |
| http://localhost:58025 | Local mailbox: invitations and password resets land here |

Optional demo users: `docker compose exec api python -m app.seed`.

## Try it

Five scenarios, step by step or unattended: [docs/DEMO-SCENARIOS.md](docs/DEMO-SCENARIOS.md).

```sh
pip install httpx
python scripts/demo.py --approve
```

## What is in it

| Page | What it does |
|---|---|
| Command Center, Infrastructure Map | Live health, topology, metrics, logs, traces, fault injection |
| AI War Room, Incidents | Nine agents, hypotheses with confidence and evidence, challenge and follow-up, approvals |
| Predictive Intelligence | Isolation Forest and statistical anomalies, time-to-memory-limit forecasts |
| Cyber Defense | Sign-in attack detection, Trivy/Semgrep/SBOM import, posture, attack surface, OWASP, RBAC |
| Remediation Lab | Reproduce, patch and test a defect in an isolated container; deploy and roll back |
| Digital Twin | Blast radius, traffic surges and recovery strategies, as labelled projections |
| Knowledge Graph | Runbooks linked to services; hybrid and graph retrieval with citations and document access levels |
| Agent Observatory, AI Governance | Every run and tool call, tokens and cost, automated evaluations, approval register |
| Integrations | MCP tokens, agent card, simulator connection |

| Remediation Lab | Digital Twin |
|---|---|
| ![Tested patch with before and after results](docs/screenshots/remediation-lab.png) | ![Projected traffic surge](docs/screenshots/digital-twin.png) |

## How it fits together

```mermaid
flowchart LR
  browser --> edge[edge: nginx]
  edge --> web[web: Next.js]
  edge --> api[api: FastAPI]
  edge --> mcp[mcp server]
  api & mcp --> db[(PostgreSQL + pgvector<br/>row-level security)]
  api & worker --> redis[(Redis: queue and pub/sub)]
  worker[worker: collect, detect, run agents] --> db
  worker -->|pulls every 2 s| sim[8 simulated services]
  sim --> simdb[(their own database and queue<br/>behind fault proxies)]
  worker & api --> opa[OPA policy]
  worker & api --> runner[sandbox runner] --> box[throwaway container<br/>no network]
```

Design detail: [ARCHITECTURE.md](ARCHITECTURE.md) · [data model](docs/DATA-MODEL.md) · [API](docs/API.md) ·
[security](docs/SECURITY.md)

## Using Claude instead of the rules

By default the agents use deterministic rules. To use Claude, add to `.env`:

```sh
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=...
```

and `docker compose up -d`. Incident evidence is then sent to the Anthropic API; see
[docs/SECURITY.md](docs/SECURITY.md#using-claude). This path is covered by no automated test and has not been
run against the live API in this repository.

## Observability

```sh
# .env: OTLP_ENDPOINT=http://otel-collector:4318
docker compose --profile observability up -d
```

Grafana on http://localhost:3030 (user `admin`, password `GRAFANA_PASSWORD` from `.env`): API rates and
latency from Prometheus, agent step and tool metrics, logs in Loki, traces in Tempo.

## Development

```powershell
python scripts/setup_env.py
docker compose up -d --wait postgres redis mailpit opa
python -m venv .venv; .venv/Scripts/pip install -r backend/requirements-dev.txt -r simulator/requirements.txt
cd backend; ../.venv/Scripts/python -m pytest      # uses a separate nexus_test database
cd frontend; npm install; npm test; npm run typecheck
```

Browser tests need the composed stack and a free simulator: `docker compose up -d --build --wait`, then
`cd frontend; npx playwright install chromium; npm run e2e`.
Security scans: `scripts/security-scan.sh`. API and data-model docs: `python scripts/gen_docs.py`.

## Deployment

[Kubernetes](infrastructure/kubernetes/README.md) (manifests validated with kubeconform, not deployed to a
cluster) · [Terraform](infrastructure/terraform/README.md) (never applied) ·
[GitHub Actions](.github/workflows/ci.yml) (passing: lint, tests, browser tests, security scan and infrastructure checks).

## Honest limits

- Telemetry comes only from the bundled simulator. There are no cloud or monitoring connectors.
- Model accuracy figures are measured on synthetic data.
- Retrieval uses a local hashing embedding: lexical, not semantic.
- The A2A agent card is published; the A2A task protocol is not implemented.
- One organization at a time can hold the simulator.
