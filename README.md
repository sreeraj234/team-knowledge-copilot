# Team Knowledge Copilot

A permission-aware AI knowledge assistant that uses retrieval-augmented generation (RAG) and agent workflows to answer questions over shared documents with grounded, access-controlled responses.

## Security Model
- **Identity & Group Resolution:** Callers authenticate with Microsoft Entra ID; the backend resolves user group memberships via On-Behalf-Of (OBO) exchange against Microsoft Graph with fail-closed semantics.
- **Pre-Retrieval SQL Authorization:** Tenant, user (`oid`), and group (`groups`) ACLs are enforced in PostgreSQL `WHERE` clauses *before* `pgvector` cosine similarity ranking and `LIMIT`, ensuring unauthorized chunks never enter application memory or LLM context.

## Repository Structure
- `backend/` — FastAPI application (`app/`), SQL migrations (`migrations/`), and `pytest` suite (`tests/`).
- `frontend/` — Frontend application workspace.
- `evals/` — Evaluation datasets and harnesses.
- `docs/` — Architecture Decision Records (ADRs) and security documentation.
- `scripts/` — Helper and smoke-test scripts.
- `.devcontainer/` — Dev Container configuration with Python 3.12 and `pgvector/pgvector:pg16`.

## Local Development

### Option 1: Dev Container (Recommended)
Open the repository in VS Code / Dev Containers. It provisions Python 3.12 and a `pgvector/pgvector:pg16` database service automatically.

The dev container configures `DATABASE_URL=postgresql://copilot_user:dev_password@db:5432/copilot_db`.
If you use Entra ID identities from `.env`, regenerate the synthetic seed with those principals before applying migrations:

```bash
python scripts/generate_synthetic_docs.py --from-settings
```

Apply the schema and seed migrations from the backend directory:

```bash
cd backend
python -c "from app.db import apply_migrations, get_connection; conn = get_connection(register_pgvector=False); print(apply_migrations(conn)); conn.close()"
```

### Option 2: Local Python Environment
1. Copy `.env.example` to `.env` and fill in your Entra ID and `DATABASE_URL` values:
   ```bash
   cp .env.example .env
   ```
2. Install backend development dependencies (Python 3.12+):
   ```bash
   pip install -r backend/requirements-dev.txt
   ```
3. Start a PostgreSQL database with the `pgvector/pgvector:pg16` image and set `DATABASE_URL` to its connection URL. To use the repository's synthetic document data with Entra ID principals from `.env`, run:
   ```bash
   python scripts/generate_synthetic_docs.py --from-settings
   ```
4. Apply `backend/migrations/001_schema.sql` and `backend/migrations/002_seed.sql`:
   ```bash
   cd backend
   python -c "from app.db import apply_migrations, get_connection; conn = get_connection(register_pgvector=False); print(apply_migrations(conn)); conn.close()"
   ```
5. Run the API server from `backend/`:
   ```bash
   uvicorn app.main:app --reload
   ```
   Verify liveness at `GET /health`.

## LLM Providers

The backend supports stub, Gemini, and local Ollama providers
through a common LLM adapter.

See the [LLM Adapter documentation](docs/llm-adapter.md)
for configuration, usage, testing, and data privacy requirements.

## Linting & Tests
CI (`.github/workflows/ci.yml`) runs Ruff, Pytest against `pgvector/pgvector:pg16`, and TruffleHog secret scanning:

```bash
ruff check backend
ruff format --check backend
pytest backend
```

## Contributing & PR Standards
- Read `AGENTS.md` (and `CLAUDE.md` for Claude Code) before making changes.
- PR titles must follow **Conventional Commits** (e.g., `feat(db): ...`, `fix(auth): ...`, `docs: ...`), enforced by `.github/workflows/pr-lint.yml`.
- Fill out `.github/pull_request_template.md` (`### Summary`, `### Linked Issue`, `### Verification`).
