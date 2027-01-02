# Entra ID OBO Token Exchange & Authorization Sequence

Verified against [`backend/app/auth.py`](../../backend/app/auth.py), [`backend/app/config.py`](../../backend/app/config.py), and [`backend/app/db.py`](../../backend/app/db.py).

```mermaid
sequenceDiagram
    autonumber
    participant U as User (Luke or Leia)
    participant C as Client (SPA or CLI)
    participant E as Entra ID (v2.0)
    participant B as FastAPI (team-copilot-api)
    participant G as Microsoft Graph
    participant DB as PostgreSQL (pgvector)

    U->>C: Sign in (interactive or device code + MFA)
    C->>E: Request scope api://{API_CLIENT_ID}/access_as_user
    E-->>C: Access Token 1 (RS256, aud=API_CLIENT_ID, scp=access_as_user, oid, tid)

    C->>B: Request with Authorization Bearer Token 1
    B->>E: Fetch public signing keys (/discovery/v2.0/keys, cached)
    Note over B: validate_token() checks RS256 sig, iss, aud, exp, scp=access_as_user, oid (not sub), tid

    B->>E: MSAL OBO (Token 1 + API_CLIENT_ID + API_CLIENT_SECRET) for User.Read
    E-->>B: Access Token 2 (delegated Microsoft Graph token)

    B->>G: GET /v1.0/me/transitiveMemberOf (Bearer Token 2, paginated)
    G-->>B: Directory group IDs (team-a or team-b)

    Note over B: Fail-closed — any validation, OBO, or Graph error returns HTTP 401
    B->>DB: SELECT chunks WHERE tenant_id AND (oid OR groups) ORDER BY <=> LIMIT 8
    DB-->>B: Only authorized document chunks
```

See also the interactive standalone diagram at [`azure-scopes-diagram.html`](./azure-scopes-diagram.html).
