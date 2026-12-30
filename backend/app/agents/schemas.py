"""Structured outputs for each agent. Every conclusion cites evidence IDs collected from tool calls.

These are the public, inspectable outputs shown in the War Room: findings, hypotheses, plans and
verdicts with short rationales. Model reasoning itself is never requested or stored.
"""

from typing import Literal

from pydantic import BaseModel, Field

AgentName = Literal["orchestrator", "observability", "root_cause", "cyber_defense", "predictive",
                    "knowledge", "remediation", "governance", "validation"]
Action = Literal["restart_node", "rate_limit_gateway", "block_source", "apply_code_patch", "no_action", "escalate"]
Confidence = Field(ge=0, le=1)


class Finding(BaseModel):
    title: str = Field(max_length=200)
    detail: str = Field(max_length=600)
    evidence_ids: list[str] = Field(description="IDs of evidence items that support this finding")
    confidence: float = Confidence


class InvestigationPlan(BaseModel):
    objective: str = Field(max_length=300)
    specialists: list[Literal["observability", "cyber_defense", "predictive"]]
    focus_services: list[str]
    rationale: str = Field(max_length=500)


class SpecialistReport(BaseModel):
    findings: list[Finding]
    skipped: bool = False


class Hypothesis(BaseModel):
    service: str
    cause: str = Field(max_length=300)
    confidence: float = Confidence
    evidence_ids: list[str]
    rationale: str = Field(max_length=500, description="Short public justification, not step-by-step reasoning")


class RootCauseReport(BaseModel):
    hypotheses: list[Hypothesis] = Field(description="Ranked, most likely first")
    excluded: list[str] = Field(default_factory=list, description="Hypotheses ruled out, e.g. after a challenge")


class Guidance(BaseModel):
    step: str = Field(max_length=300)
    citation: int = Field(ge=0, description="Index into the citations list")


class KnowledgeReport(BaseModel):
    guidance: list[Guidance]


class RemediationOption(BaseModel):
    id: str
    action: Action
    target: str | None = None
    description: str = Field(max_length=300)
    tradeoffs: list[str]
    risk: Literal["low", "medium", "high"]
    reversible: bool
    expected_recovery_s: int | None = None


class RemediationPlan(BaseModel):
    options: list[RemediationOption]
    recommended: str = Field(description="id of the recommended option")


class PolicyVerdict(BaseModel):
    option_id: str
    allowed: bool
    requires_approval: bool
    checks: list[str]
    violations: list[str]


class ValidationReport(BaseModel):
    executed: bool
    recovered: bool | None
    checks: list[str]
    evidence_ids: list[str] = Field(default_factory=list)


class Answer(BaseModel):
    answer: str = Field(max_length=1200)
    evidence_ids: list[str]
    citations: list[int] = Field(default_factory=list)
