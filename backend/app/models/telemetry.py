from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.identity import PK, Base


def _org() -> Mapped[UUID]:
    return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))


def _service() -> Mapped[UUID]:
    return mapped_column(ForeignKey("services.id", ondelete="CASCADE"))


class Environment(PK, Base):
    """Which organization is connected to a data source. A registry, so not under row-level security."""

    __tablename__ = "environments"
    organization_id: Mapped[UUID] = _org()
    key: Mapped[str] = mapped_column(String(40), unique=True)
    source: Mapped[str] = mapped_column(String(20))


class Service(PK, Base):
    __tablename__ = "services"
    organization_id: Mapped[UUID] = _org()
    key: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="unknown")
    last_seen_at: Mapped[datetime | None]
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_service_key"),)


class ServiceDependency(PK, Base):
    __tablename__ = "service_dependencies"
    organization_id: Mapped[UUID] = _org()
    service_id: Mapped[UUID] = _service()
    depends_on_id: Mapped[UUID] = _service()


class _Sample:
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[UUID] = _org()
    service_id: Mapped[UUID] = _service()
    ts: Mapped[datetime]


class Metric(_Sample, Base):
    __tablename__ = "metrics"
    status: Mapped[str] = mapped_column(String(12))
    cpu_percent: Mapped[float | None]
    memory_mb: Mapped[float | None]
    request_rate: Mapped[float | None]
    error_rate: Mapped[float | None]
    latency_p50_ms: Mapped[float | None]
    latency_p95_ms: Mapped[float | None]
    __table_args__ = (Index("ix_metrics_org_ts", "organization_id", "ts"),)


class LogRecord(_Sample, Base):
    __tablename__ = "logs"
    level: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String(500))
    trace_id: Mapped[str | None] = mapped_column(String(40))
    attributes: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (Index("ix_logs_org_ts", "organization_id", "ts"),)


class Span(_Sample, Base):
    __tablename__ = "traces"
    trace_id: Mapped[str] = mapped_column(String(40))
    span_id: Mapped[str] = mapped_column(String(20))
    parent_span_id: Mapped[str | None] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    duration_ms: Mapped[float]
    ok: Mapped[bool]
    __table_args__ = (Index("ix_traces_org_ts", "organization_id", "ts"), Index("ix_traces_trace", "trace_id"))


class Notification(PK, Base):
    __tablename__ = "notifications"
    organization_id: Mapped[UUID] = _org()
    service_id: Mapped[UUID | None] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    severity: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    __table_args__ = (Index("ix_notifications_org_created", "organization_id", "created_at"),)
