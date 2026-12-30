# Security

NEXUS AEGIS is a demonstration platform. It has not had an independent security review or penetration test.

## What is being protected

Tenant data (telemetry, incidents, documents), user accounts, the ability to change the running estate, and the
host that runs the remediation sandbox.

## Trust boundaries

| Boundary | Threat | Control |
|---|---|---|
| Browser → edge | Credential stuffing, account enumeration | Per-address and per-account rate limits that fail closed; identical errors for unknown user and wrong password |
| Browser → API | Stolen token, CSRF | 15-minute access token held in memory; single-use rotating refresh cookie (HttpOnly); replay ends the session |
| Tenant → tenant | A query that forgets its filter | PostgreSQL row-level security; the API's database role owns no tables |
| Restricted document → low-rank user or agent | Leak through search or RAG | Row-level security also checks document rank |
| Agent → estate | A wrong or manipulated model proposes a harmful change | Allow-listed actions only, OPA policy that fails closed, human approval, requester cannot approve |
| Logs and documents → model | Prompt injection | Evidence is labelled untrusted data; the model returns a fixed schema and has no tools of its own; citations are checked; changes still need policy and a human |
| Candidate code → host | Hostile or broken generated code | Static guard, then a container with no network, read-only filesystem, no capabilities, memory, CPU, process and time limits; never executed on the host |
| Tested code → deployed code | Deploying something other than what was tested | Only a registry build whose code fingerprint equals the tested patch can be deployed |
| MCP client → platform | Over-privileged automation, DNS rebinding | Expiring hashed tokens, two scopes, the owner's role still applies, host and origin allow-lists, every call recorded. No tool deploys |
| Model artifact → process | Unpickling a tampered file | SHA-256 checked before loading; only bundled artifacts |

## Known risks and limits

- **The sandbox runner holds the Docker socket, which is equivalent to root on the host.** It is the only service
  with it, sits on a network with no route out, accepts a shared-secret token and runs a fixed command in a fixed
  image. Do not expose it. A production deployment should use a separate build host or a microVM sandbox.
- No TLS: every port binds to `127.0.0.1`. Terminate TLS in front of the edge before exposing it, and set
  `NEXUS_WEB_ORIGIN` to the `https` address so cookies are marked Secure.
- No multi-factor authentication or single sign-on.
- Simulator, database and Redis traffic inside the Docker network is not encrypted, and Redis has no password.
- Secrets are environment variables from `.env`, not a secrets manager.
- One simulator is shared by the installation; only one organization can hold it at a time.
- The security detections are simple thresholds over synthetic events. They are not a substitute for a SIEM.

## Using Claude

With `LLM_PROVIDER=anthropic`, incident evidence (log lines, metrics, runbook passages) and, for patch
proposals, the service's source code are sent to the Anthropic API. Server-side fallbacks are enabled, so a
declined request may be answered by another Claude model. The default model requires 30-day data retention.
The default provider is rule-based and sends nothing anywhere.

## Checking

`scripts/security-scan.sh` runs Trivy and Semgrep and writes an SBOM to `security-reports/`; import the files on
the Cyber Defense page. The Attack Surface tab lists every route and its guard, read from the running app, and a
test fails if a public route has not been explicitly reviewed.

## Reporting

This is a portfolio project with no support commitment. Open an issue for anything you find.
