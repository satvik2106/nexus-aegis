"""Detections, incidents, agent activity, approvals, knowledge and API tokens (migration 0003)."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ARRAY, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.identity import PK, Base


def _org() -> Mapped[UUID]:
    return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))


class Anomaly(PK, Base):
    __tablename__ = "anomalies"
    organization_id: Mapped[UUID] = _org()
    service_id: Mapped[UUID] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    ts: Mapped[datetime]
    detector: Mapped[str] = mapped_column(String(30))
    metric: Mapped[str] = mapped_column(String(40))
    score: Mapped[float]
    value: Mapped[float | None]
    model_version: Mapped[str | None] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(default=dict)


class Incident(PK, Base):
    __tablename__ = "incidents"
    organization_id: Mapped[UUID] = _org()
    number: Mapped[int]
    title: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(16), default="open")
    source: Mapped[str] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(String(120))
    service_id: Mapped[UUID | None] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"))
    summary: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str | None] = mapped_column(Text)
    detected_at: Mapped[datetime]
    mitigated_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    updated_at: Mapped[datetime]


class IncidentEvent(PK, Base):
    __tablename__ = "incident_events"
    organization_id: Mapped[UUID] = _org()
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    actor: Mapped[str] = mapped_column(String(80))
    message: Mapped[str] = mapped_column(String(500))
    data: Mapped[dict] = mapped_column(default=dict)


class AgentRun(PK, Base):
    __tablename__ = "agent_runs"
    organization_id: Mapped[UUID] = _org()
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    parent_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(60))
    prompt: Mapped[str | None] = mapped_column(String(1000))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    error: Mapped[str | None] = mapped_column(String(500))
    result: Mapped[dict] = mapped_column(default=dict)
    finished_at: Mapped[datetime | None]


class AgentMessage(PK, Base):
    __tablename__ = "agent_messages"
    organization_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    agent: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(String(500))
    confidence: Mapped[float | None]
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    challenged: Mapped[bool] = mapped_column(default=False)
    content: Mapped[dict] = mapped_column(default=dict)


class AgentToolCall(PK, Base):
    __tablename__ = "agent_tool_calls"
    organization_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    agent: Mapped[str] = mapped_column(String(30))
    tool: Mapped[str] = mapped_column(String(60))
    caller: Mapped[str] = mapped_column(String(10))
    arguments: Mapped[dict] = mapped_column(default=dict)
    ok: Mapped[bool]
    duration_ms: Mapped[float]
    result_summary: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(String(300))


class AgentEvaluation(PK, Base):
    __tablename__ = "agent_evaluations"
    organization_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    metric: Mapped[str] = mapped_column(String(40))
    score: Mapped[float]
    passed: Mapped[bool]
    details: Mapped[dict] = mapped_column(default=dict)


class Approval(PK, Base):
    __tablename__ = "approvals"
    organization_id: Mapped[UUID] = _org()
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40))
    risk: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default="pending")
    subject: Mapped[dict] = mapped_column(default=dict)
    policy: Mapped[dict] = mapped_column(default=dict)
    reason: Mapped[str | None] = mapped_column(String(500))
    decided_at: Mapped[datetime | None]


class KnowledgeDocument(PK, Base):
    __tablename__ = "knowledge_documents"
    organization_id: Mapped[UUID] = _org()
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(200))
    min_rank: Mapped[int]
    content: Mapped[str] = mapped_column(Text)


class DocumentEntity(PK, Base):
    __tablename__ = "document_entities"
    organization_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"))
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_key: Mapped[str] = mapped_column(String(80))


class ApiToken(PK, Base):
    __tablename__ = "api_tokens"
    organization_id: Mapped[UUID] = _org()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(30)))
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
