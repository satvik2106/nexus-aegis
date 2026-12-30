from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class FaultIn(BaseModel):
    service_key: str = Field(max_length=60)
    type: Literal["latency", "unavailable", "error_rate", "memory_pressure", "traffic_spike", "suspicious_logins",
                  "bad_release"]
    intensity: float | None = Field(default=None, ge=0, le=5000)
    duration_s: int = Field(default=60, ge=5, le=600)


class MetricValues(BaseModel):
    cpu_percent: float | None = None
    memory_mb: float | None = None
    request_rate: float | None = None
    error_rate: float | None = None
    latency_p50_ms: float | None = None
    latency_p95_ms: float | None = None


class ServiceOut(BaseModel):
    id: UUID
    key: str
    name: str
    kind: str
    status: str
    last_seen_at: datetime | None
    depends_on: list[str]
    latest: MetricValues | None


class EnvironmentOut(BaseModel):
    connected: bool
    available: bool  # false when another organization holds the simulator
    source: str = "simulation"
    fault_targets: dict[str, list[str]]


class Point(MetricValues):
    ts: datetime


class HealthCell(BaseModel):
    ts: datetime
    status: str


class OverviewOut(BaseModel):
    source: str = "simulation"
    window_minutes: int
    counts: dict[str, int]
    availability_percent: float | None
    request_rate: float | None
    error_rate: float | None
    latency_p95_ms: float | None
    series: list[Point]
    heatmap: dict[str, list[HealthCell]]


class LogOut(BaseModel):
    id: int
    ts: datetime
    service_key: str
    level: str
    message: str
    trace_id: str | None
    attributes: dict


class TraceSummary(BaseModel):
    trace_id: str
    started_at: datetime
    duration_ms: float
    spans: int
    ok: bool


class SpanOut(BaseModel):
    span_id: str
    parent_span_id: str | None
    service_key: str
    name: str
    ts: datetime
    duration_ms: float
    ok: bool


class EventOut(BaseModel):
    id: UUID
    created_at: datetime
    severity: str
    title: str
