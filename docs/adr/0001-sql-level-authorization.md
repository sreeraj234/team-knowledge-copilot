# ADR 0001: Pre-Retrieval SQL-Level Authorization

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Team Knowledge Copilot Maintainers

---

## Context

Team Knowledge Copilot retrieves document chunks via `pgvector` similarity search and passes them to an LLM to generate grounded answers. Documents are scoped to a Microsoft Entra ID tenant and authorized by user object IDs (`oid`) and security group IDs (`groups`).

We need an authorization mechanism that guarantees unauthorized chunks never reach the LLM context or application memory, even when those chunks have the highest vector similarity to a user's query.

---

## Decision

1. **Enforce ACLs in PostgreSQL `WHERE` clauses prior to vector similarity ranking and `LIMIT`:**
   ```sql
   WHERE d.tenant_id = :tid
     AND (d.allowed_user_ids @> ARRAY[:oid]::uuid[]
      OR d.allowed_group_ids && :groups::uuid[])
   ORDER BY c.embedding <=> :q
   LIMIT 8;
   ```
2. **Enforce fail-closed semantics on identity and group resolution:**
   - The caller's `tenant_id` and `oid` are extracted only from a validated Entra ID JWT.
   - Group memberships are resolved via On-Behalf-Of (OBO) exchange against Microsoft Graph.
   - If token validation or the Graph group lookup fails, the backend aborts the request immediately (HTTP `401`/`403`/`503`) and never executes an unfiltered or fallback query.

---

## Alternatives Considered

### 1. Post-Filtering in Application Code
Fetching top-`k` chunks from `pgvector` first and filtering by ACL in Python:
- **Rejected because:**
  - **Empty/degraded results:** If the top `k` nearest neighbors belong to unauthorized documents, post-filtering returns fewer than `k` (or zero) results even when authorized matches exist.
  - **Expanded blast radius:** Unauthorized chunk text and metadata enter application memory before filtering, increasing risk of accidental logging or leakage on bug/exception paths.

### 2. Prompt-Level Authorization Instructions
Passing document ACL metadata to the LLM and instructing it not to cite or reveal unauthorized chunks:
- **Rejected because:**
  - **Non-deterministic:** LLMs do not provide hard access-control guarantees.
  - **Vulnerable to prompt injection:** Adversarial text inside retrieved chunks can override system instructions and leak restricted data.

---

## Consequences

- **Positive:**
  - Deterministic, database-enforced tenant and ACL isolation before ranking.
  - Consistent top-`k` recall over the user's *authorized* corpus without post-filter truncation.
  - Zero reliance on LLM behavior for access control.
- **Trade-offs:**
  - Every retrieval request requires a valid `groups` list (or explicit empty list when the user has no groups), coupling retrieval availability to Microsoft Graph health unless short-lived, identity-bound caching is introduced in a future ADR.
  - Approximate nearest-neighbor indexes (e.g., HNSW) added in later milestones must be configured/tuned alongside selective `WHERE` filters (e.g., iterative index scans) so pre-filtering does not under-return results.
