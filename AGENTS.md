# Repository Guidelines

## Architecture & Security Invariants
- **Authorization boundary:** Access control is enforced in PostgreSQL `WHERE` clauses (`tenant_id`, `allowed_user_ids`, `allowed_group_ids`) **before** `pgvector` similarity ordering (`<=>`) and `LIMIT`. Never rely on post-filtering or LLM prompts for access control.
- **Fail-closed:** Any Entra ID token validation or Microsoft Graph group lookup failure must abort the request; never fall back to unfiltered retrieval.
- **Secrets:** Never commit `.env` or real credentials. Only placeholder keys belong in `.env.example`.

## Checks & Testing
Run these before opening a PR (matching `.github/workflows/ci.yml`):
- `ruff check backend`
- `ruff format --check backend`
- `pytest backend` (requires PostgreSQL with `pgvector` at `DATABASE_URL`)

## Pull Request Rules
- **Title format:** Conventional Commits (`<type>(<optional-scope>): <description>`).
  Allowed types: `feat`, `fix`, `docs`, `ci`, `refactor`, `test`, `chore`, `build`, `perf`.
  Example: `feat(db): add pgvector schema and SQL ACL query (#8)`
- **Body format:** Follow `.github/pull_request_template.md` (`### Summary`, `### Linked Issue`, `### Verification`).
  Include `Closes #<num>` for linked issues, or `Issue: N/A` if no issue applies (`feat:` and `fix:` PRs require one of these).
