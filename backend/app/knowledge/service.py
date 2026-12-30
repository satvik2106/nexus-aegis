"""Knowledge base: ingestion, hybrid retrieval and dependency-graph expansion.

Retrieval runs three ways and merges them:
1. vector similarity on the local hashing embedding (pgvector, cosine),
2. PostgreSQL full-text search,
3. graph expansion: services named in the query or the top results are followed one hop through the
   service dependency graph to documents about the neighbouring services (multi-hop, GraphRAG-style).

Tenant and document-level access are enforced by row-level security on both tables, using the caller's
role rank bound to the session; retrieval code never filters by rank itself.
"""

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.knowledge.embedding import embed, literal
from app.models import DocumentEntity, KnowledgeDocument, Service, ServiceDependency
from app.simulation.topology import NODES

SEED_DIR = Path(__file__).parent / "seed"
MAX_CHUNK_CHARS = 1200
RRF_K = 60
_ENTITY_PATTERNS = {key: re.compile(rf"\b{re.escape(key)}\b|{re.escape(name)}", re.IGNORECASE)
                    for key, (name, _, _) in NODES.items()}


@dataclass
class Citation:
    document_id: str
    title: str
    kind: str
    chunk_index: int
    heading: str
    snippet: str
    score: float
    retrieval: list[str] = field(default_factory=list)
    path: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def entities_in(text_: str) -> set[str]:
    return {key for key, pattern in _ENTITY_PATTERNS.items() if pattern.search(text_)}


def chunks(content: str) -> list[tuple[str, str]]:
    """Split markdown at `##` headings, then by paragraph to keep chunks under MAX_CHUNK_CHARS."""
    out: list[tuple[str, str]] = []
    for section in re.split(r"(?m)^## ", content):
        if not section.strip():
            continue
        heading, _, body = section.partition("\n")
        current = ""
        for paragraph in body.strip().split("\n\n"):
            if current and len(current) + len(paragraph) > MAX_CHUNK_CHARS:
                out.append((heading.strip(), current.strip()))
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            out.append((heading.strip(), current.strip()))
    return out


async def ingest(session: AsyncSession, org_id: UUID, *, title: str, kind: str, content: str, min_rank: int,
                 source: str, created_by: UUID | None = None) -> KnowledgeDocument:
    document = KnowledgeDocument(organization_id=org_id, title=title, kind=kind, content=content,
                                 min_rank=min_rank, source=source, created_by=created_by)
    session.add(document)
    await session.flush()
    for index, (heading, body) in enumerate(chunks(content)):
        await session.execute(text(
            "INSERT INTO document_embeddings (id, organization_id, document_id, min_rank, chunk_index, heading, "
            "content, embedding) VALUES (:id, :org, :doc, :rank, :i, :heading, :content, "
            "CAST(CAST(:embedding AS text) AS vector))"),
            {"id": uuid4(), "org": org_id, "doc": document.id, "rank": min_rank, "i": index,
             "heading": heading[:200], "content": body, "embedding": literal(embed(f"{title} {heading} {body}"))})
    session.add_all(DocumentEntity(organization_id=org_id, document_id=document.id, entity_type="service",
                                   entity_key=key) for key in sorted(entities_in(f"{title}\n{content}")))
    return document


def parse_seed(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    _, front, body = raw.split("---", 2)
    meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
    return {"title": meta["title"], "kind": meta["kind"], "min_rank": int(meta["min_rank"]),
            "content": body.strip(), "source": f"seed/{path.name}"}


async def seed(session: AsyncSession, org_id: UUID) -> int:
    """Loads the bundled runbooks once. The session must be bound with a rank that can see them all."""
    existing = set(await session.scalars(select(KnowledgeDocument.source)))
    added = 0
    for path in sorted(SEED_DIR.glob("*.md")):
        doc = parse_seed(path)
        if doc["source"] not in existing:
            await ingest(session, org_id, **doc)
            added += 1
    return added


async def remove(session: AsyncSession, document_id: UUID) -> bool:
    result = await session.execute(delete(KnowledgeDocument).where(KnowledgeDocument.id == document_id))
    return result.rowcount > 0


async def _neighbours(session: AsyncSession, keys: set[str]) -> dict[str, list[str]]:
    """service key -> human-readable paths to its one-hop neighbours, in both directions."""
    if not keys:
        return {}
    services = {s.id: s.key for s in await session.scalars(select(Service))}
    by_key = {v: k for k, v in services.items()}
    paths: dict[str, list[str]] = {}
    for edge in await session.scalars(select(ServiceDependency)):
        a, b = services.get(edge.service_id), services.get(edge.depends_on_id)
        if a in keys and b and b not in keys:
            paths.setdefault(b, []).append(f"{a} depends on {b}")
        if b in keys and a and a not in keys:
            paths.setdefault(a, []).append(f"{a} depends on {b}")
    if not by_key:  # simulator not connected: fall back to the static topology
        for key in keys:
            for dep in NODES.get(key, ("", "", []))[2]:
                paths.setdefault(dep, []).append(f"{key} depends on {dep}")
    return paths


def _snippet(content: str, limit: int = 320) -> str:
    content = " ".join(content.split())
    return content if len(content) <= limit else content[:limit].rsplit(" ", 1)[0] + "..."


async def search(session: AsyncSession, query: str, limit: int = 5, expand: bool = True) -> list[Citation]:
    vector = literal(embed(query))
    vector_rows = (await session.execute(text(
        "SELECT e.id, 1 - (e.embedding <=> CAST(CAST(:v AS text) AS vector)) AS score FROM document_embeddings e "
        "ORDER BY e.embedding <=> CAST(CAST(:v AS text) AS vector) LIMIT 20"), {"v": vector})).all()
    text_rows = (await session.execute(text(
        "SELECT e.id, ts_rank(e.tsv, q) AS score FROM document_embeddings e, websearch_to_tsquery('english', :q) q "
        "WHERE e.tsv @@ q ORDER BY score DESC LIMIT 20"), {"q": query})).all()

    fused: dict[UUID, float] = {}
    methods: dict[UUID, list[str]] = {}
    for name, rows in (("vector", vector_rows), ("text", text_rows)):
        for rank, row in enumerate(rows):
            if name == "vector" and row.score <= 0.05:
                continue
            fused[row.id] = fused.get(row.id, 0.0) + 1 / (RRF_K + rank + 1)
            methods.setdefault(row.id, []).append(name)

    ranked = sorted(fused, key=fused.get, reverse=True)[:limit]
    details = await _chunk_details(session, ranked)
    results = [Citation(**details[cid], score=round(fused[cid] * 1000, 2), retrieval=methods[cid])
               for cid in ranked if cid in details]

    if expand:
        seen_docs = {c.document_id for c in results}
        anchors = entities_in(query) | set(await session.scalars(select(DocumentEntity.entity_key).where(
            DocumentEntity.document_id.in_([UUID(d) for d in seen_docs])))) if seen_docs else entities_in(query)
        paths = await _neighbours(session, anchors)
        floor = min((c.score for c in results), default=1.0)
        if paths:
            rows = (await session.execute(text(
                "SELECT DISTINCT ON (d.id) e.id, de.entity_key FROM document_entities de "
                "JOIN knowledge_documents d ON d.id = de.document_id "
                "JOIN document_embeddings e ON e.document_id = d.id "
                "WHERE de.entity_key = ANY(:keys) ORDER BY d.id, e.chunk_index"),
                {"keys": list(paths)})).all()
            extra = await _chunk_details(session, [r.id for r in rows])
            for row in rows:
                info = extra.get(row.id)
                if info and info["document_id"] not in seen_docs and len(results) < limit + 3:
                    seen_docs.add(info["document_id"])
                    results.append(Citation(**info, score=round(floor * 0.5, 2), retrieval=["graph"],
                                            path=paths[row.entity_key][:2]))
    return results


async def _chunk_details(session: AsyncSession, ids: list[UUID]) -> dict[UUID, dict]:
    if not ids:
        return {}
    rows = await session.execute(text(
        "SELECT e.id, e.document_id, d.title, d.kind, e.chunk_index, e.heading, e.content "
        "FROM document_embeddings e JOIN knowledge_documents d ON d.id = e.document_id WHERE e.id = ANY(:ids)"),
        {"ids": ids})
    return {r.id: {"document_id": str(r.document_id), "title": r.title, "kind": r.kind, "chunk_index": r.chunk_index,
                   "heading": r.heading, "snippet": _snippet(r.content)} for r in rows}
