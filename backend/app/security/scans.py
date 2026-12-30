"""Parsers for scanner output produced by `scripts/security-scan.sh` (Trivy, Semgrep, CycloneDX SBOM).

Only the fields the platform shows are read; unknown structure is rejected rather than guessed.
"""

from dataclasses import dataclass, field

from app.core.errors import AppError

SEVERITIES = {"CRITICAL": "critical", "HIGH": "high", "MEDIUM": "medium", "LOW": "low", "UNKNOWN": "unknown",
              "ERROR": "high", "WARNING": "medium", "INFO": "info"}
MAX_FINDINGS = 5000


@dataclass
class Parsed:
    kind: str
    target: str
    tool_version: str | None
    findings: list[dict] = field(default_factory=list)
    components: list[dict] = field(default_factory=list)


def _cut(value, n: int) -> str | None:
    return None if value is None else str(value)[:n]


def detect_kind(doc: dict) -> str:
    if doc.get("bomFormat") == "CycloneDX":
        return "sbom"
    if "SchemaVersion" in doc and "Results" in doc or "ArtifactName" in doc:
        return "trivy"
    if "results" in doc and isinstance(doc.get("results"), list) and "errors" in doc:
        return "semgrep"
    raise AppError(422, "unknown_report", "Expected a Trivy JSON, Semgrep JSON or CycloneDX SBOM document")


def parse_trivy(doc: dict) -> Parsed:
    out = Parsed("trivy", _cut(doc.get("ArtifactName") or "unknown", 200), _cut(doc.get("Trivy", {}).get("Version"), 40))
    for result in doc.get("Results") or []:
        target = result.get("Target") or ""
        for v in result.get("Vulnerabilities") or []:
            out.findings.append({
                "rule_id": _cut(v.get("VulnerabilityID") or "unknown", 120), "package": _cut(v.get("PkgName"), 200),
                "installed_version": _cut(v.get("InstalledVersion"), 80), "fixed_version": _cut(v.get("FixedVersion"), 200),
                "severity": SEVERITIES.get(str(v.get("Severity", "UNKNOWN")).upper(), "unknown"),
                "title": _cut(v.get("Title") or v.get("VulnerabilityID") or "Vulnerability", 300),
                "location": _cut(target, 300) or "", "owasp": "A06:2021 Vulnerable and Outdated Components"})
        for m in result.get("Misconfigurations") or []:
            out.findings.append({
                "rule_id": _cut(m.get("ID") or "misconfig", 120), "package": None, "installed_version": None,
                "fixed_version": None, "severity": SEVERITIES.get(str(m.get("Severity", "UNKNOWN")).upper(), "unknown"),
                "title": _cut(m.get("Title") or "Misconfiguration", 300), "location": _cut(target, 300) or "",
                "owasp": "A05:2021 Security Misconfiguration"})
        for s in result.get("Secrets") or []:
            out.findings.append({
                "rule_id": _cut(s.get("RuleID") or "secret", 120), "package": None, "installed_version": None,
                "fixed_version": None, "severity": SEVERITIES.get(str(s.get("Severity", "HIGH")).upper(), "high"),
                "title": _cut(s.get("Title") or "Exposed secret", 300),
                "location": _cut(f"{target}:{s.get('StartLine', '')}", 300), "owasp": "A07:2021 Identification and "
                                                                                     "Authentication Failures"})
    return out


def _owasp(meta: dict) -> str | None:
    value = meta.get("owasp")
    if isinstance(value, list) and value:
        value = value[0]
    return _cut(value, 80) if value else None


def parse_semgrep(doc: dict) -> Parsed:
    out = Parsed("semgrep", "repository", _cut(doc.get("version"), 40))
    for r in doc.get("results") or []:
        extra = r.get("extra") or {}
        out.findings.append({
            "rule_id": _cut(r.get("check_id") or "semgrep", 120), "package": None, "installed_version": None,
            "fixed_version": None, "severity": SEVERITIES.get(str(extra.get("severity", "INFO")).upper(), "info"),
            "title": _cut(extra.get("message") or r.get("check_id") or "Finding", 300),
            "location": _cut(f"{r.get('path', '')}:{(r.get('start') or {}).get('line', '')}", 300),
            "owasp": _owasp(extra.get("metadata") or {})})
    return out


def parse_sbom(doc: dict) -> Parsed:
    meta = doc.get("metadata") or {}
    component = meta.get("component") or {}
    tools = meta.get("tools")
    version = None
    if isinstance(tools, dict) and tools.get("components"):
        version = tools["components"][0].get("version")
    elif isinstance(tools, list) and tools:
        version = tools[0].get("version")
    out = Parsed("sbom", _cut(component.get("name") or "unknown", 200), _cut(version, 40))
    for c in doc.get("components") or []:
        licenses = []
        for entry in c.get("licenses") or []:
            lic = entry.get("license") or {}
            if name := lic.get("id") or lic.get("name") or entry.get("expression"):
                licenses.append(str(name)[:80])
        out.components.append({"name": _cut(c.get("name") or "unknown", 200), "version": _cut(c.get("version"), 80),
                               "type": _cut(c.get("type") or "library", 30), "purl": _cut(c.get("purl"), 400),
                               "licenses": licenses[:10]})
    return out


def parse(doc: dict) -> Parsed:
    if not isinstance(doc, dict):
        raise AppError(422, "unknown_report", "Report must be a JSON object")
    parsed = {"trivy": parse_trivy, "semgrep": parse_semgrep, "sbom": parse_sbom}[detect_kind(doc)](doc)
    if len(parsed.findings) > MAX_FINDINGS or len(parsed.components) > MAX_FINDINGS * 4:
        raise AppError(413, "report_too_large", "Report has too many entries")
    return parsed
