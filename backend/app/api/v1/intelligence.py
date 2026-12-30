"""Predictions, knowledge base, governance views and API tokens."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Integer, func, select

from app.api.deps import Principal, Session, client_ip, require
from app.core.errors import AppError
from app.core.security import hash_token
from app.knowledge import service as knowledge
from app.ml.detectors import ModelIntegrityError, detect_latest, load_model
from app.models import (
    AgentEvaluation,
    AgentRun,
    AgentToolCall,
    ApiToken,
    Approval,
    DocumentEntity,
    KnowledgeDocument,
    Metric,
    Service,
    ServiceDependency,
)
from app.services import detection, predictions
from app.services.identity import audit

router = APIRouter()
Telemetry = Annotated[Principal, Depends(require("telemetry:read"))]
KnowledgeRead = Annotated[Principal, Depends(require("knowledge:read"))]
KnowledgeManage = Annotated[Principal, Depends(require("knowledge:manage"))]
Governance = Annotated[Principal, Depends(require("governance:read"))]
Tokens = Annotated[Principal, Depends(require("tokens:manage"))]
Minutes = Annotated[int, Query(ge=1, le=360)]
TOKEN_SCOPES = {"mcp:read": "Read-only MCP tools", "mcp:operate": "Sandbox test runs and remediation plans (never deploys)"}


# ---- predictions ---------------------------------------------------------------------------------------

@router.get("/predictions/model", tags=["predictions"])
async def model_info(principal: Telemetry):
    try:
        metadata = load_model().metadata
    except (OSError, ModelIntegrityError) as exc:
        raise AppError(503, "model_unavailable", "The anomaly model could not be loaded") from exc
    return {key: metadata[key] for key in ("version", "algorithm", "params", "features", "threshold",
                                           "trained_at", "training", "metrics", "sha256")}


@router.get("/predictions/anomalies", tags=["predictions"])
async def list_anomalies(principal: Telemetry, session: Session, minutes: Minutes = 30,
                         service_key: str | None = Query(None, max_length=60)):
    return await predictions.anomalies(session, minutes, service_key)


@router.get("/predictions/forecasts", tags=["predictions"])
async def list_forecasts(principal: Telemetry, session: Session):
    return await predictions.forecasts(session)


class ScoreIn(BaseModel):
    service_key: str = Field(max_length=60)


@router.post("/predictions/score", tags=["predictions"])
async def score(body: ScoreIn, principal: Telemetry, session: Session):
    """Runs the detectors on the service's current window and returns the features and verdicts."""
    service = await session.scalar(select(Service).where(Service.key == body.service_key))
    if not service:
        raise AppError(404, "not_found", "Unknown service")
    now = datetime.now(UTC)
    metrics = list(await session.scalars(select(Metric).where(
        Metric.service_id == service.id, Metric.ts > now - detection.HISTORY).order_by(Metric.ts)))
    baseline = detection.baseline_for(metrics, now)
    if baseline is None:
        raise AppError(409, "insufficient_history", "Not enough healthy history yet to form a baseline")
    model = load_model()
    from app.ml.features import FEATURES, featurize

    rows = detection.rows_for(metrics[-detection.CONTEXT_SAMPLES:])
    vector = featurize(rows, baseline)[-1]
    found = detect_latest(rows, baseline, model)
    return {"service": service.key, "model_version": model.metadata["version"],
            "features": dict(zip(FEATURES, (round(float(v), 4) for v in vector), strict=True)),
            "isolation_forest_score": round(float(-model.model.score_samples(vector.reshape(1, -1))[0]), 4),
            "threshold": round(model.metadata["threshold"], 4),
            "detections": [d.__dict__ for d in found]}


# ---- knowledge -----------------------------------------------------------------------------------------

class DocumentIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    kind: Literal["runbook", "postmortem", "architecture", "policy", "note"]
    content: str = Field(min_length=20, max_length=50_000)
    min_role: Literal["viewer", "analyst", "engineer", "admin", "owner"] = "viewer"


ROLE_RANK = {"viewer": 10, "analyst": 20, "engineer": 30, "admin": 40, "owner": 50}


def _doc(d: KnowledgeDocument, entities: list[str]) -> dict:
    role = next((r for r, rank in ROLE_RANK.items() if rank == d.min_rank), str(d.min_rank))
    return {"id": d.id, "title": d.title, "kind": d.kind, "source": d.source, "min_role": role,
            "services": entities, "created_at": d.created_at, "length": len(d.content)}


async def _entities(session, ids) -> dict:
    out: dict = {}
    for e in await session.scalars(select(DocumentEntity).where(DocumentEntity.document_id.in_(ids))):
        out.setdefault(e.document_id, []).append(e.entity_key)
    return out


@router.get("/knowledge/documents", tags=["knowledge"])
async def list_documents(principal: KnowledgeRead, session: Session):
    docs = list(await session.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.kind, KnowledgeDocument.title)))
    entities = await _entities(session, [d.id for d in docs])
    return [_doc(d, sorted(entities.get(d.id, []))) for d in docs]


@router.get("/knowledge/documents/{document_id}", tags=["knowledge"])
async def get_document(document_id: UUID, principal: KnowledgeRead, session: Session):
    doc = await session.get(KnowledgeDocument, document_id)
    if not doc:  # also when row-level security hides it from this role
        raise AppError(404, "not_found", "Document not found")
    entities = await _entities(session, [doc.id])
    return {**_doc(doc, sorted(entities.get(doc.id, []))), "content": doc.content}


@router.post("/knowledge/documents", status_code=201, tags=["knowledge"])
async def create_document(body: DocumentIn, principal: KnowledgeManage, request: Request, session: Session):
    rank = ROLE_RANK[body.min_role]
    if rank > principal.rank:
        raise AppError(403, "forbidden", "You cannot restrict a document above your own role")
    doc = await knowledge.ingest(session, principal.org_id, title=body.title, kind=body.kind, content=body.content,
                                 min_rank=rank, source="upload", created_by=principal.user.id)
    await audit(session, principal.org_id, principal.user.id, "knowledge.document_created", client_ip(request),
                ("document", str(doc.id)))
    await session.commit()
    entities = await _entities(session, [doc.id])
    return _doc(doc, sorted(entities.get(doc.id, [])))


@router.delete("/knowledge/documents/{document_id}", status_code=204, tags=["knowledge"])
async def delete_document(document_id: UUID, principal: KnowledgeManage, request: Request, session: Session):
    if not await knowledge.remove(session, document_id):
        raise AppError(404, "not_found", "Document not found")
    await audit(session, principal.org_id, principal.user.id, "knowledge.document_deleted", client_ip(request),
                ("document", str(document_id)))
    await session.commit()


@router.get("/knowledge/search", tags=["knowledge"])
async def search(principal: KnowledgeRead, session: Session, q: str = Query(min_length=3, max_length=300),
                 expand: bool = True, limit: Annotated[int, Query(ge=1, le=10)] = 5):
    return {"query": q, "results": [c.as_dict() for c in await knowledge.search(session, q, limit, expand)],
            "embedding": "local hashing embedding (lexical, not semantic) + PostgreSQL full-text + graph expansion"}


@router.get("/knowledge/graph", tags=["knowledge"])
async def graph(principal: KnowledgeRead, session: Session):
    """Documents, services and the links between them, for the knowledge graph view."""
    docs = list(await session.scalars(select(KnowledgeDocument)))
    entities = await _entities(session, [d.id for d in docs])
    services = {s.id: s for s in await session.scalars(select(Service))}
    nodes = [{"id": f"doc:{d.id}", "type": "document", "label": d.title, "kind": d.kind} for d in docs]
    nodes += [{"id": f"svc:{s.key}", "type": "service", "label": s.name, "status": s.status} for s in services.values()]
    edges = [{"source": f"doc:{doc_id}", "target": f"svc:{key}", "type": "mentions"}
             for doc_id, keys in entities.items() for key in keys]
    edges += [{"source": f"svc:{services[e.service_id].key}", "target": f"svc:{services[e.depends_on_id].key}",
               "type": "depends_on"} for e in await session.scalars(select(ServiceDependency))]
    known = {n["id"] for n in nodes}
    return {"nodes": nodes, "edges": [e for e in edges if e["source"] in known and e["target"] in known]}


# ---- governance ----------------------------------------------------------------------------------------

@router.get("/governance/summary", tags=["governance"])
async def governance_summary(principal: Governance, session: Session, days: Annotated[int, Query(ge=1, le=90)] = 7):
    since = datetime.now(UTC) - timedelta(days=days)
    runs = (await session.execute(select(
        func.count(), func.coalesce(func.sum(AgentRun.input_tokens), 0), func.coalesce(func.sum(AgentRun.output_tokens), 0),
        func.sum(AgentRun.cost_usd), func.count().filter(AgentRun.status == "failed"),
        func.count().filter(AgentRun.cost_usd.is_(None))).where(AgentRun.created_at > since))).one()
    by_provider = [{"provider": p, "model": m, "runs": n} for p, m, n in await session.execute(
        select(AgentRun.provider, AgentRun.model, func.count()).where(AgentRun.created_at > since)
        .group_by(AgentRun.provider, AgentRun.model))]
    evaluations = [{"metric": m, "average": round(float(a), 3), "pass_rate": round(float(p), 3), "samples": n}
                   for m, a, p, n in await session.execute(
                       select(AgentEvaluation.metric, func.avg(AgentEvaluation.score),
                              func.avg(func.cast(AgentEvaluation.passed, Integer())), func.count())
                       .where(AgentEvaluation.created_at > since).group_by(AgentEvaluation.metric))]
    tools = [{"tool": t, "caller": c, "calls": n, "success_rate": round(float(ok), 3),
              "p95_ms": round(float(p95), 1) if p95 is not None else None}
             for t, c, n, ok, p95 in await session.execute(
                 select(AgentToolCall.tool, AgentToolCall.caller, func.count(),
                        func.avg(func.cast(AgentToolCall.ok, Integer())),
                        func.percentile_cont(0.95).within_group(AgentToolCall.duration_ms))
                 .where(AgentToolCall.created_at > since).group_by(AgentToolCall.tool, AgentToolCall.caller)
                 .order_by(func.count().desc()))]
    approvals = dict((await session.execute(select(Approval.status, func.count())
                                            .where(Approval.created_at > since).group_by(Approval.status))).all())
    return {"window_days": days,
            "runs": {"total": runs[0], "failed": runs[4], "input_tokens": runs[1], "output_tokens": runs[2],
                     "cost_usd": float(runs[3]) if runs[3] is not None else 0.0, "unpriced_runs": runs[5]},
            "by_provider": by_provider, "evaluations": evaluations, "tools": tools, "approvals": approvals}


@router.get("/governance/runs", tags=["governance"])
async def governance_runs(principal: Governance, session: Session, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    rows = await session.scalars(select(AgentRun).order_by(AgentRun.created_at.desc()).limit(limit))
    return [{"id": r.id, "incident_id": r.incident_id, "mode": r.mode, "status": r.status, "provider": r.provider,
             "model": r.model, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
             "cost_usd": float(r.cost_usd) if r.cost_usd is not None else None, "created_at": r.created_at,
             "finished_at": r.finished_at, "evaluation": (r.result or {}).get("evaluation")} for r in rows]


@router.get("/governance/tool-calls", tags=["governance"])
async def governance_tool_calls(principal: Governance, session: Session,
                                caller: Literal["agent", "mcp"] | None = None,
                                limit: Annotated[int, Query(ge=1, le=200)] = 100):
    query = select(AgentToolCall)
    if caller:
        query = query.where(AgentToolCall.caller == caller)
    rows = await session.scalars(query.order_by(AgentToolCall.created_at.desc()).limit(limit))
    return [{"id": c.id, "run_id": c.run_id, "agent": c.agent, "tool": c.tool, "caller": c.caller,
             "arguments": c.arguments, "ok": c.ok, "duration_ms": c.duration_ms,
             "result_summary": c.result_summary, "error": c.error, "created_at": c.created_at} for c in rows]


# ---- API tokens (for the MCP server) -------------------------------------------------------------------

class TokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    scopes: list[Literal["mcp:read", "mcp:operate"]] = Field(min_length=1)
    expires_days: int = Field(30, ge=1, le=90)


def _token(t: ApiToken) -> dict:
    return {"id": t.id, "name": t.name, "prefix": t.prefix, "scopes": t.scopes, "created_at": t.created_at,
            "expires_at": t.expires_at, "last_used_at": t.last_used_at, "revoked_at": t.revoked_at}


@router.get("/tokens", tags=["tokens"])
async def list_tokens(principal: Tokens, session: Session):
    rows = await session.scalars(select(ApiToken).where(ApiToken.user_id == principal.user.id)
                                 .order_by(ApiToken.created_at.desc()))
    return {"tokens": [_token(t) for t in rows], "scopes": TOKEN_SCOPES}


@router.post("/tokens", status_code=201, tags=["tokens"])
async def create_token(body: TokenIn, principal: Tokens, request: Request, session: Session):
    active = await session.scalar(select(func.count()).select_from(ApiToken).where(
        ApiToken.user_id == principal.user.id, ApiToken.revoked_at.is_(None), ApiToken.expires_at > func.now()))
    if active >= 10:
        raise AppError(409, "too_many_tokens", "Revoke an existing token first (limit 10)")
    raw = "nxa_" + secrets.token_urlsafe(32)
    token = ApiToken(organization_id=principal.org_id, user_id=principal.user.id, name=body.name, prefix=raw[:12],
                     token_hash=hash_token(raw), scopes=sorted(set(body.scopes)),
                     expires_at=datetime.now(UTC) + timedelta(days=body.expires_days))
    session.add(token)
    await session.flush()
    await audit(session, principal.org_id, principal.user.id, "token.created", client_ip(request),
                ("token", str(token.id)), scopes=token.scopes)
    await session.commit()
    return {**_token(token), "token": raw}


@router.delete("/tokens/{token_id}", status_code=204, tags=["tokens"])
async def revoke_token(token_id: UUID, principal: Tokens, request: Request, session: Session):
    token = await session.scalar(select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == principal.user.id))
    if not token or token.revoked_at:
        raise AppError(404, "not_found", "Token not found")
    token.revoked_at = datetime.now(UTC)
    await audit(session, principal.org_id, principal.user.id, "token.revoked", client_ip(request), ("token", str(token.id)))
    await session.commit()


