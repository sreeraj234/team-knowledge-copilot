"""Unit and PostgreSQL/pgvector integration tests for pre-retrieval SQL ACLs."""

from __future__ import annotations

import math
import os
import uuid
from unittest.mock import MagicMock

import psycopg
import pytest
from app.auth import UserIdentity
from app.config import get_settings
from app.db import (
    EMBEDDING_DIMENSION,
    MAX_RETRIEVAL_LIMIT,
    apply_migrations,
    get_connection,
    search_authorized_chunks,
    search_authorized_chunks_for_identity,
)
from pgvector import Vector

_FIXTURE_NAMESPACE = uuid.UUID("7f3d9a10-4b2e-4c8d-9e1a-2b3c4d5e6f70")
SEED_TENANT_ID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "tenant:kestrel-cloud"))
LUKE_OID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "user:luke"))
LEIA_OID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "user:leia"))
TEAM_A_GROUP_ID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "group:team-a"))
TEAM_B_GROUP_ID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "group:team-b"))


def _basis_vector(
    primary_idx: int,
    *,
    secondary_idx: int | None = None,
    secondary_weight: float = 0.0,
) -> list[float]:
    """Build a deterministic unit-normalized 768-dimensional embedding vector."""
    vec = [0.0] * EMBEDDING_DIMENSION
    vec[primary_idx] = 1.0
    if secondary_idx is not None and secondary_weight != 0.0:
        vec[secondary_idx] = secondary_weight
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def _resolve_database_url() -> str:
    """Resolve DATABASE_URL from env or settings, returning empty string if unset."""
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if env_url:
        return env_url
    return get_settings().database_url.strip()


def _insert_document(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    title: str,
    allowed_user_ids: list[str],
    allowed_group_ids: list[str],
) -> uuid.UUID:
    """Insert a synthetic document row inside the active test transaction."""
    doc_id = uuid.uuid4()
    conn.execute(
        """
        INSERT INTO documents (
            id, tenant_id, title, allowed_user_ids, allowed_group_ids
        )
        VALUES (%s::uuid, %s::uuid, %s, %s::uuid[], %s::uuid[]);
        """,
        (doc_id, tenant_id, title, allowed_user_ids, allowed_group_ids),
    )
    return doc_id


def _insert_chunk(
    conn: psycopg.Connection,
    *,
    document_id: uuid.UUID,
    ord_idx: int,
    content: str,
    embedding: list[float],
) -> uuid.UUID:
    """Insert a chunk row with a 768-d embedding inside the active test transaction."""
    chunk_id = uuid.uuid4()
    conn.execute(
        """
        INSERT INTO chunks (id, document_id, ord, content, embedding)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s::vector);
        """,
        (chunk_id, document_id, ord_idx, content, Vector(embedding)),
    )
    return chunk_id


# ---------------------------------------------------------------------------
# Fail-Closed Input Validation Unit Tests (No DB Required)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tenant_id", "user_oid"),
    [
        ("", LUKE_OID),
        ("not-a-uuid", LUKE_OID),
        (SEED_TENANT_ID, ""),
        (SEED_TENANT_ID, "invalid-oid"),
    ],
)
def test_search_rejects_invalid_identity_uuids(
    tenant_id: str,
    user_oid: str,
) -> None:
    """Fail closed when tenant_id or user_oid is empty or malformed."""
    conn = MagicMock(spec=psycopg.Connection)
    with pytest.raises(ValueError):
        search_authorized_chunks(
            conn,
            tenant_id=tenant_id,
            user_oid=user_oid,
            group_ids=[TEAM_A_GROUP_ID],
            query_embedding=_basis_vector(0),
        )
    conn.cursor.assert_not_called()


@pytest.mark.parametrize(
    "bad_groups",
    [
        None,
        TEAM_A_GROUP_ID,
        ["not-a-group-uuid"],
    ],
)
def test_search_rejects_invalid_group_ids(bad_groups: object) -> None:
    """Fail closed when group_ids is None, a bare string, or contains bad UUIDs."""
    conn = MagicMock(spec=psycopg.Connection)
    with pytest.raises(ValueError):
        search_authorized_chunks(
            conn,
            tenant_id=SEED_TENANT_ID,
            user_oid=LUKE_OID,
            group_ids=bad_groups,  # type: ignore[arg-type]
            query_embedding=_basis_vector(0),
        )
    conn.cursor.assert_not_called()


@pytest.mark.parametrize(
    "bad_embedding",
    [
        [1.0, 0.0],
        [0.0] * EMBEDDING_DIMENSION,
        [float("nan")] + [0.0] * (EMBEDDING_DIMENSION - 1),
        [float("inf")] + [0.0] * (EMBEDDING_DIMENSION - 1),
        [True] + [0.0] * (EMBEDDING_DIMENSION - 1),
    ],
)
def test_search_rejects_invalid_embeddings(bad_embedding: list[float]) -> None:
    """Fail closed on wrong embedding dimension, NaN/Inf, bool, or zero-norm vectors."""
    conn = MagicMock(spec=psycopg.Connection)
    with pytest.raises(ValueError):
        search_authorized_chunks(
            conn,
            tenant_id=SEED_TENANT_ID,
            user_oid=LUKE_OID,
            group_ids=[TEAM_A_GROUP_ID],
            query_embedding=bad_embedding,
        )
    conn.cursor.assert_not_called()


@pytest.mark.parametrize("bad_limit", [0, -1, MAX_RETRIEVAL_LIMIT + 1, True])
def test_search_rejects_invalid_limit(bad_limit: int | bool) -> None:
    """Enforce bounded retrieval limits (1..8)."""
    conn = MagicMock(spec=psycopg.Connection)
    with pytest.raises(ValueError):
        search_authorized_chunks(
            conn,
            tenant_id=SEED_TENANT_ID,
            user_oid=LUKE_OID,
            group_ids=[TEAM_A_GROUP_ID],
            query_embedding=_basis_vector(0),
            limit=bad_limit,  # type: ignore[arg-type]
        )
    conn.cursor.assert_not_called()


def test_get_connection_fails_closed_when_database_url_missing() -> None:
    """Refuse to connect when database_url is empty."""
    with pytest.raises(ValueError, match="DATABASE_URL"):
        get_connection("")


def test_search_for_identity_delegates_user_identity_fields() -> None:
    """Bind UserIdentity tenant_id, oid, and groups directly to SQL params."""
    chunk_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    cursor = MagicMock()
    cursor.fetchall.return_value = [
        (chunk_id, doc_id, "Ledger Spec", 0, "authorized text", 0.125)
    ]
    conn = MagicMock(spec=psycopg.Connection)
    conn.cursor.return_value.__enter__.return_value = cursor

    identity = UserIdentity(
        oid=LUKE_OID,
        tenant_id=SEED_TENANT_ID,
        groups=[TEAM_A_GROUP_ID],
    )
    results = search_authorized_chunks_for_identity(conn, identity, _basis_vector(0))

    assert len(results) == 1
    assert results[0].chunk_id == chunk_id
    assert results[0].document_id == doc_id
    assert results[0].title == "Ledger Spec"
    assert results[0].distance == pytest.approx(0.125)


# ---------------------------------------------------------------------------
# Live PostgreSQL + pgvector Integration Tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def migrated_database_url() -> str:
    """Apply SQL migrations idempotently to the configured pgvector database."""
    database_url = _resolve_database_url()
    if not database_url:
        pytest.skip("DATABASE_URL is not set; skipping pgvector ACL integration tests")

    conn = get_connection(database_url, register_pgvector=False)
    try:
        applied_first = apply_migrations(conn)
        applied_second = apply_migrations(conn)
        assert "001_schema.sql" in applied_first
        assert "002_seed.sql" in applied_first
        assert applied_first == applied_second

        ext_row = conn.execute(
            "SELECT extname FROM pg_extension WHERE extname = 'vector';"
        ).fetchone()
        assert ext_row == ("vector",)

        count_row = conn.execute("SELECT COUNT(*) FROM documents;").fetchone()
        assert count_row is not None and count_row[0] >= 42
    finally:
        conn.close()

    return database_url


@pytest.fixture
def db_conn(migrated_database_url: str):
    """Yield an isolated transaction that rolls back after each test."""
    conn = get_connection(migrated_database_url)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _find_seeded_doc_id(
    conn: psycopg.Connection,
    *,
    title: str,
    group_id: str | None = None,
    user_oid: str | None = None,
) -> uuid.UUID:
    """Look up a seeded document UUID from 002_seed.sql by title and principal."""
    if group_id is not None:
        row = conn.execute(
            """
            SELECT id FROM documents
            WHERE tenant_id = %s::uuid
              AND title = %s
              AND allowed_group_ids @> ARRAY[%s]::uuid[]
            LIMIT 1;
            """,
            (SEED_TENANT_ID, title, group_id),
        ).fetchone()
    else:
        assert user_oid is not None
        row = conn.execute(
            """
            SELECT id FROM documents
            WHERE tenant_id = %s::uuid
              AND title = %s
              AND allowed_user_ids @> ARRAY[%s]::uuid[]
            LIMIT 1;
            """,
            (SEED_TENANT_ID, title, user_oid),
        ).fetchone()
    assert row is not None, f"Seeded document not found: {title!r}"
    return row[0]


def test_negative_acl_isolation_under_exact_vector_match(
    db_conn: psycopg.Connection,
) -> None:
    """Luke must never retrieve team-b or Leia-private chunks, even at distance 0."""
    query_vec = _basis_vector(0)
    authorized_vec = _basis_vector(0, secondary_idx=1, secondary_weight=1.0)

    team_a_doc = _find_seeded_doc_id(
        db_conn, title="Ledger Service Architecture", group_id=TEAM_A_GROUP_ID
    )
    team_b_doc = _find_seeded_doc_id(
        db_conn, title="Search Indexer Sharding Architecture", group_id=TEAM_B_GROUP_ID
    )
    shared_doc = _find_seeded_doc_id(
        db_conn, title="Engineering Onboarding Guide", group_id=TEAM_A_GROUP_ID
    )
    luke_private_doc = _find_seeded_doc_id(
        db_conn, title="Luke 1:1 Notes - Q4 Career Growth", user_oid=LUKE_OID
    )
    leia_private_doc = _find_seeded_doc_id(
        db_conn, title="Leia 1:1 Notes - Staff Eng Scope", user_oid=LEIA_OID
    )

    team_a_chunk = _insert_chunk(
        db_conn,
        document_id=team_a_doc,
        ord_idx=0,
        content="Team-A ledger architecture chunk",
        embedding=authorized_vec,
    )
    shared_chunk = _insert_chunk(
        db_conn,
        document_id=shared_doc,
        ord_idx=0,
        content="Shared engineering onboarding chunk",
        embedding=authorized_vec,
    )
    luke_chunk = _insert_chunk(
        db_conn,
        document_id=luke_private_doc,
        ord_idx=0,
        content="Luke private career notes chunk",
        embedding=authorized_vec,
    )
    team_b_chunk = _insert_chunk(
        db_conn,
        document_id=team_b_doc,
        ord_idx=0,
        content="Team-B restricted sharding secret",
        embedding=query_vec,
    )
    leia_chunk = _insert_chunk(
        db_conn,
        document_id=leia_private_doc,
        ord_idx=0,
        content="Leia private staff scope secret",
        embedding=query_vec,
    )

    luke_results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LUKE_OID,
        group_ids=[TEAM_A_GROUP_ID],
        query_embedding=query_vec,
    )
    luke_chunk_ids = {r.chunk_id for r in luke_results}

    assert {team_a_chunk, shared_chunk, luke_chunk}.issubset(luke_chunk_ids)
    assert team_b_chunk not in luke_chunk_ids
    assert leia_chunk not in luke_chunk_ids

    leia_results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LEIA_OID,
        group_ids=[TEAM_B_GROUP_ID],
        query_embedding=query_vec,
    )
    leia_chunk_ids = {r.chunk_id for r in leia_results}

    assert {team_b_chunk, shared_chunk, leia_chunk}.issubset(leia_chunk_ids)
    assert team_a_chunk not in leia_chunk_ids
    assert luke_chunk not in leia_chunk_ids


def test_top_k_saturation_does_not_starve_authorized_results(
    db_conn: psycopg.Connection,
) -> None:
    """Pre-retrieval WHERE runs before ORDER BY/LIMIT so >8 closer unauthorized chunks
    never crowd out authorized results."""
    query_vec = _basis_vector(0)
    far_authorized_vec = _basis_vector(1)

    team_b_doc = _find_seeded_doc_id(
        db_conn, title="Team-B Q4 Roadmap & OKRs", group_id=TEAM_B_GROUP_ID
    )
    team_a_doc = _find_seeded_doc_id(
        db_conn, title="Team-A Q4 Roadmap & OKRs", group_id=TEAM_A_GROUP_ID
    )

    unauthorized_ids: set[uuid.UUID] = set()
    for idx in range(10):
        unauthorized_ids.add(
            _insert_chunk(
                db_conn,
                document_id=team_b_doc,
                ord_idx=idx,
                content=f"Unauthorized team-b exact match #{idx}",
                embedding=query_vec,
            )
        )

    authorized_ids: set[uuid.UUID] = set()
    for idx in range(8):
        authorized_ids.add(
            _insert_chunk(
                db_conn,
                document_id=team_a_doc,
                ord_idx=idx,
                content=f"Authorized team-a chunk #{idx}",
                embedding=far_authorized_vec,
            )
        )

    results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LUKE_OID,
        group_ids=[TEAM_A_GROUP_ID],
        query_embedding=query_vec,
        limit=8,
    )

    returned_ids = {r.chunk_id for r in results}
    assert len(results) == 8
    assert returned_ids == authorized_ids
    assert returned_ids.isdisjoint(unauthorized_ids)


def test_cross_tenant_isolation_even_with_matching_principals(
    db_conn: psycopg.Connection,
) -> None:
    """Matching user/group UUIDs in another tenant must never be retrieved."""
    query_vec = _basis_vector(2)
    other_tenant_id = str(uuid.uuid4())
    foreign_doc = _insert_document(
        db_conn,
        tenant_id=other_tenant_id,
        title="Foreign Tenant Confidential Doc",
        allowed_user_ids=[LUKE_OID],
        allowed_group_ids=[TEAM_A_GROUP_ID],
    )
    foreign_chunk = _insert_chunk(
        db_conn,
        document_id=foreign_doc,
        ord_idx=0,
        content="Foreign tenant secret",
        embedding=query_vec,
    )

    results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LUKE_OID,
        group_ids=[TEAM_A_GROUP_ID],
        query_embedding=query_vec,
    )
    assert foreign_chunk not in {r.chunk_id for r in results}


def test_empty_group_list_only_grants_direct_user_acl_docs(
    db_conn: psycopg.Connection,
) -> None:
    """Empty group_ids=[] must fail closed on group docs and allow direct user docs."""
    query_vec = _basis_vector(3)
    team_a_doc = _find_seeded_doc_id(
        db_conn, title="Refund State Machine Specification", group_id=TEAM_A_GROUP_ID
    )
    shared_doc = _find_seeded_doc_id(
        db_conn, title="Code Review & PR Checklist", group_id=TEAM_A_GROUP_ID
    )
    luke_doc = _find_seeded_doc_id(
        db_conn, title="Luke Personal Sprint Retro - Week 45", user_oid=LUKE_OID
    )
    empty_acl_doc = _insert_document(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        title="Unassigned Fail-Closed Doc",
        allowed_user_ids=[],
        allowed_group_ids=[],
    )

    team_a_chunk = _insert_chunk(
        db_conn,
        document_id=team_a_doc,
        ord_idx=0,
        content="Team-A only refund spec",
        embedding=query_vec,
    )
    shared_chunk = _insert_chunk(
        db_conn,
        document_id=shared_doc,
        ord_idx=0,
        content="Shared checklist",
        embedding=query_vec,
    )
    empty_acl_chunk = _insert_chunk(
        db_conn,
        document_id=empty_acl_doc,
        ord_idx=0,
        content="Unassigned doc content",
        embedding=query_vec,
    )
    luke_chunk = _insert_chunk(
        db_conn,
        document_id=luke_doc,
        ord_idx=0,
        content="Luke personal retro",
        embedding=_basis_vector(3, secondary_idx=4, secondary_weight=0.5),
    )

    results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LUKE_OID,
        group_ids=[],
        query_embedding=query_vec,
    )
    returned_ids = {r.chunk_id for r in results}

    assert luke_chunk in returned_ids
    assert team_a_chunk not in returned_ids
    assert shared_chunk not in returned_ids
    assert empty_acl_chunk not in returned_ids


def test_near_duplicate_titles_disambiguated_by_acl(
    db_conn: psycopg.Connection,
) -> None:
    """Identical titles across team-a and team-b resolve only to the authorized doc."""
    query_vec = _basis_vector(5)
    team_a_dup = _find_seeded_doc_id(
        db_conn, title="Database Migration Checklist", group_id=TEAM_A_GROUP_ID
    )
    team_b_dup = _find_seeded_doc_id(
        db_conn, title="Database Migration Checklist", group_id=TEAM_B_GROUP_ID
    )
    assert team_a_dup != team_b_dup

    chunk_a = _insert_chunk(
        db_conn,
        document_id=team_a_dup,
        ord_idx=0,
        content="Team-A billing migration steps",
        embedding=query_vec,
    )
    chunk_b = _insert_chunk(
        db_conn,
        document_id=team_b_dup,
        ord_idx=0,
        content="Team-B search index migration steps",
        embedding=query_vec,
    )

    luke_results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LUKE_OID,
        group_ids=[TEAM_A_GROUP_ID],
        query_embedding=query_vec,
    )
    leia_results = search_authorized_chunks(
        db_conn,
        tenant_id=SEED_TENANT_ID,
        user_oid=LEIA_OID,
        group_ids=[TEAM_B_GROUP_ID],
        query_embedding=query_vec,
    )

    assert {r.chunk_id for r in luke_results} == {chunk_a}
    assert {r.chunk_id for r in leia_results} == {chunk_b}
