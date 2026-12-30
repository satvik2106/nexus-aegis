"""Security, scans, digital-twin simulations and remediation plans (migration 0004)."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.identity import PK, Base


def _org() -> Mapped[UUID]:
    return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))


def _optional(table: str) -> Mapped[UUID | None]:
    return mapped_column(ForeignKey(f"{table}.id", ondelete="SET NULL"))


class SecurityEvent(PK, Base):
    __tablename__ = "security_events"
    organization_id: Mapped[UUID] = _org()
    service_id: Mapped[UUID | None] = _optional("services")
    ts: Mapped[datetime]
    kind: Mapped[str] = mapped_column(String(30))
    source_ip: Mapped[str] = mapped_column(String(45))
    username: Mapped[str | None] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(16))
    data: Mapped[dict] = mapped_column(default=dict)


class SecurityAlert(PK, Base):
    __tablename__ = "security_alerts"
    organization_id: Mapped[UUID] = _org()
    incident_id: Mapped[UUID | None] = _optional("incidents")
    rule: Mapped[str] = mapped_column(String(40))
    source_ip: Mapped[str] = mapped_column(String(45))
    severity: Mapped[str] = mapped_column(String(10))
    confidence: Mapped[float]
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text)
    mitre: Mapped[str | None] = mapped_column(String(20))
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    event_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="open")


class SecurityScan(PK, Base):
    __tablename__ = "security_scans"
    organization_id: Mapped[UUID] = _org()
    uploaded_by: Mapped[UUID | None] = _optional("users")
    kind: Mapped[str] = mapped_column(String(10))
    target: Mapped[str] = mapped_column(String(200))
    tool_version: Mapped[str | None] = mapped_column(String(40))
    sha256: Mapped[str] = mapped_column(String(64))
    summary: Mapped[dict] = mapped_column(default=dict)


class Vulnerability(PK, Base):
    __tablename__ = "vulnerabilities"
    organization_id: Mapped[UUID] = _org()
    scan_id: Mapped[UUID] = mapped_column(ForeignKey("security_scans.id", ondelete="CASCADE"))
    scanner: Mapped[str] = mapped_column(String(10))
    rule_id: Mapped[str] = mapped_column(String(120))
    package: Mapped[str | None] = mapped_column(String(200))
    installed_version: Mapped[str | None] = mapped_column(String(80))
    fixed_version: Mapped[str | None] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300))
    location: Mapped[str] = mapped_column(String(300))
    owasp: Mapped[str | None] = mapped_column(String(80))


class SbomComponent(Base):
    __tablename__ = "sbom_components"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = _org()
    scan_id: Mapped[UUID] = mapped_column(ForeignKey("security_scans.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str | None] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(30))
    purl: Mapped[str | None] = mapped_column(String(400))
    licenses: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)


class Simulation(PK, Base):
    __tablename__ = "simulations"
    organization_id: Mapped[UUID] = _org()
    created_by: Mapped[UUID | None] = _optional("users")
    kind: Mapped[str] = mapped_column(String(16))
    params: Mapped[dict] = mapped_column(default=dict)
    result: Mapped[dict] = mapped_column(default=dict)


class RemediationPlan(PK, Base):
    __tablename__ = "remediation_plans"
    organization_id: Mapped[UUID] = _org()
    incident_id: Mapped[UUID | None] = _optional("incidents")
    created_by: Mapped[UUID | None] = _optional("users")
    approval_id: Mapped[UUID | None] = _optional("approvals")
    service_key: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    generator: Mapped[str] = mapped_column(String(40))
    release: Mapped[str] = mapped_column(String(20))
    original_sha256: Mapped[str] = mapped_column(String(64))
    patched_sha256: Mapped[str | None] = mapped_column(String(64))
    rationale: Mapped[str] = mapped_column(Text, default="")
    diff: Mapped[str] = mapped_column(Text, default="")
    patched_source: Mapped[str | None] = mapped_column(Text)
    before: Mapped[dict] = mapped_column(default=dict)
    after: Mapped[dict] = mapped_column(default=dict)
    security: Mapped[dict] = mapped_column(default=dict)
    tradeoffs: Mapped[dict] = mapped_column(default=dict)
    deployed_release: Mapped[str | None] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime]


class RemediationExecution(PK, Base):
    __tablename__ = "remediation_executions"
    organization_id: Mapped[UUID] = _org()
    plan_id: Mapped[UUID | None] = _optional("remediation_plans")
    approval_id: Mapped[UUID | None] = _optional("approvals")
    action: Mapped[str] = mapped_column(String(30))
    target: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(10))
    actor: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(default=dict)


__all__ = ["RemediationExecution", "RemediationPlan", "SbomComponent", "SecurityAlert", "SecurityEvent",
           "SecurityScan", "Simulation", "Vulnerability"]
