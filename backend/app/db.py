"""PostgreSQL + pgvector access and pre-retrieval SQL ACL enforcement.

All vector similarity queries filter by tenant_id, allowed_user_ids, and
allowed_group_ids inside PostgreSQL WHERE clauses before similarity ordering
and LIMIT, ensuring unauthorized chunks never enter application memory.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector

from app.auth import UserIdentity
from app.config import get_settings

EMBEDDING_DIMENSION = 768
MAX_RETRIEVAL_LIMIT = 8
_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

ACL_SEARCH_SQL = """
SELECT
    c.id AS chunk_id,
    c.document_id,
    d.title,
    c.ord,
    c.content,
    (c.embedding <=> %s::vector) AS distance
FROM chunks AS c
INNER JOIN documents AS d ON d.id = c.document_id
WHERE d.tenant_id = %s::uuid
  AND (
      d.allowed_user_ids @> ARRAY[%s]::uuid[]
      OR d.allowed_group_ids && %s::uuid[]
  )
ORDER BY c.embedding <=> %s::vector
LIMIT %s;
"""


@dataclass(frozen=True)
class RetrievedChunk:
    """Authorized document chunk returned from pgvector similarity search."""

    chunk_id: UUID
    document_id: UUID
    title: str
    ord: int
    content: str
    distance: float


def _parse_uuid(value: str | UUID, field_name: str) -> UUID:
    """Validate and normalize a UUID value, failing closed on empty/invalid input."""
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            try:
                return UUID(cleaned)
            except ValueError as exc:
                raise ValueError(f"{field_name} must be a valid UUID") from exc
    raise ValueError(f"{field_name} must be a valid non-empty UUID")


def _validate_group_ids(group_ids: Sequence[str | UUID] | None) -> list[UUID]:
    """Validate and deduplicate group UUIDs, rejecting None or string inputs."""
    if group_ids is None or isinstance(group_ids, (str, bytes)):
        raise ValueError("group_ids must be a sequence of UUIDs (not None or string)")

    normalized: list[UUID] = []
    seen: set[UUID] = set()
    for raw_gid in group_ids:
        gid = _parse_uuid(raw_gid, "group_ids[]")
        if gid not in seen:
            seen.add(gid)
            normalized.append(gid)
    return normalized


def _validate_embedding(query_embedding: Sequence[float]) -> list[float]:
    """Validate a 768-d finite non-zero embedding vector for cosine distance."""
    if isinstance(query_embedding, (str, bytes)):
        raise ValueError("query_embedding must be a numeric sequence")
    if len(query_embedding) != EMBEDDING_DIMENSION:
        raise ValueError(
            f"query_embedding must have dimension {EMBEDDING_DIMENSION}, "
            f"got {len(query_embedding)}"
        )

    validated: list[float] = []
    squared_norm = 0.0
    for item in query_embedding:
        if isinstance(item, bool):
            raise ValueError("query_embedding elements must be numbers, not bool")
        val = float(item)
        if not math.isfinite(val):
            raise ValueError("query_embedding elements must be finite floats")
        validated.append(val)
        squared_norm += val * val

    if squared_norm <= 0.0:
        raise ValueError("query_embedding must have a non-zero norm")
    return validated


def get_connection(
    database_url: str | None = None,
    *,
    register_pgvector: bool = True,
) -> psycopg.Connection:
    """Open a PostgreSQL connection and optionally register pgvector adapters."""
    raw_url = database_url if database_url is not None else get_settings().database_url
    url = raw_url.strip()
    if not url:
        raise ValueError("DATABASE_URL is required to connect to PostgreSQL")

    conn = psycopg.connect(url)
    if register_pgvector:
        register_vector(conn)
    return conn


def apply_migrations(
    conn: psycopg.Connection,
    migrations_dir: Path | None = None,
) -> list[str]:
    """Apply sorted SQL migration files idempotently and register pgvector."""
    target_dir = migrations_dir or _MIGRATIONS_DIR
    sql_files = sorted(target_dir.glob("*.sql"))
    applied: list[str] = []

    for sql_file in sql_files:
        sql_text = sql_file.read_text(encoding="utf-8").strip()
        if not sql_text:
            continue
        conn.execute(sql_text)
        if not conn.autocommit:
            conn.commit()
        applied.append(sql_file.name)

    register_vector(conn)
    if not conn.autocommit:
        conn.commit()
    return applied


def search_authorized_chunks(
    conn: psycopg.Connection,
    *,
    tenant_id: str | UUID,
    user_oid: str | UUID,
    group_ids: Sequence[str | UUID] | None,
    query_embedding: Sequence[float],
    limit: int = MAX_RETRIEVAL_LIMIT,
) -> list[RetrievedChunk]:
    """Retrieve top-k chunks filtered by tenant, user OID, and group ACLs in SQL."""
    validated_tenant = _parse_uuid(tenant_id, "tenant_id")
    validated_oid = _parse_uuid(user_oid, "user_oid")
    validated_groups = _validate_group_ids(group_ids)
    validated_embedding = _validate_embedding(query_embedding)

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if not (1 <= limit <= MAX_RETRIEVAL_LIMIT):
        raise ValueError(f"limit must be between 1 and {MAX_RETRIEVAL_LIMIT}")

    query_vec = Vector(validated_embedding)
    params = (
        query_vec,
        validated_tenant,
        validated_oid,
        validated_groups,
        query_vec,
        limit,
    )

    with conn.cursor() as cur:
        cur.execute(ACL_SEARCH_SQL, params)
        rows = cur.fetchall()

    return [
        RetrievedChunk(
            chunk_id=row[0] if isinstance(row[0], UUID) else UUID(str(row[0])),
            document_id=row[1] if isinstance(row[1], UUID) else UUID(str(row[1])),
            title=str(row[2]),
            ord=int(row[3]),
            content=str(row[4]),
            distance=float(row[5]),
        )
        for row in rows
    ]


def search_authorized_chunks_for_identity(
    conn: psycopg.Connection,
    identity: UserIdentity,
    query_embedding: Sequence[float],
    *,
    limit: int = MAX_RETRIEVAL_LIMIT,
) -> list[RetrievedChunk]:
    """Convenience wrapper binding UserIdentity to search_authorized_chunks."""
    return search_authorized_chunks(
        conn,
        tenant_id=identity.tenant_id,
        user_oid=identity.oid,
        group_ids=identity.groups,
        query_embedding=query_embedding,
        limit=limit,
    )
