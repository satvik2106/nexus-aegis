"""OWASP Top 10 (2021) self-assessment: the control in this codebase for each risk, and where it lives.

A self-assessment, not an audit. Statuses are 'implemented', 'partial' or 'not applicable'.
"""

CONTROLS = [
    ("A01:2021 Broken Access Control", "implemented",
     "RBAC permissions per route, PostgreSQL row-level security per tenant and document rank, approvers cannot "
     "approve their own changes.", ["backend/app/api/deps.py", "backend/migrations/versions/0003_intelligence.py"]),
    ("A02:2021 Cryptographic Failures", "implemented",
     "Argon2 password hashes, SHA-256 digests for refresh/reset/API tokens, secrets from environment only.",
     ["backend/app/core/security.py"]),
    ("A03:2021 Injection", "implemented",
     "SQLAlchemy bound parameters throughout; pydantic validation on every input; tool arguments validated "
     "against schemas before execution.", ["backend/app/agents/tools.py"]),
    ("A04:2021 Insecure Design", "partial",
     "Human approval for every state-changing remediation, policy engine fails closed, AI-generated code only "
     "runs in a network-less sandbox. Threat model documented in docs/SECURITY.md.",
     ["backend/app/remediation/policy.py", "docs/SECURITY.md"]),
    ("A05:2021 Security Misconfiguration", "partial",
     "No default secrets (the JWT secret is required and must be 32+ characters); containers run as non-root; "
     "the edge sets security headers; services bind to loopback. Import Trivy misconfiguration results for "
     "infrastructure checks.", ["backend/app/core/config.py", "infrastructure/docker/edge.conf"]),
    ("A06:2021 Vulnerable and Outdated Components", "implemented",
     "Pinned dependencies, Trivy filesystem scan and CycloneDX SBOM imported into this module.",
     ["scripts/security-scan.sh"]),
    ("A07:2021 Identification and Authentication Failures", "implemented",
     "Login rate limiting, refresh-token rotation with reuse detection, short-lived access tokens.",
     ["backend/app/api/v1/auth.py"]),
    ("A08:2021 Software and Data Integrity Failures", "implemented",
     "ML artifacts verified by SHA-256 before loading; patches deploy only when their hash matches a vetted "
     "release.", ["backend/app/ml/detectors.py", "backend/app/remediation/deploy.py"]),
    ("A09:2021 Security Logging and Monitoring Failures", "implemented",
     "Audit log for security-relevant actions, every agent and MCP tool call recorded, security detections.",
     ["backend/app/services/identity.py", "backend/app/security/detection.py"]),
    ("A10:2021 Server-Side Request Forgery", "implemented",
     "Outbound calls only to configured internal hosts (simulator template, OPA URL, sandbox runner); no "
     "user-supplied URLs are fetched.", ["backend/app/core/config.py"]),
]


def assessment(vulns_by_owasp: dict[str, int]) -> list[dict]:
    return [{"risk": risk, "status": status, "control": control, "evidence": files,
             "open_findings": sum(n for key, n in vulns_by_owasp.items() if key and key.startswith(risk[:3]))}
            for risk, status, control, files in CONTROLS]
