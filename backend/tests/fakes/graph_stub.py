"""In-memory stubs for MSAL OBO exchange and Microsoft Graph group lookup.

Exercises the real ``app.auth.exchange_obo_token()`` and
``app.auth.resolve_user_groups()`` code paths (including bearer header checks,
``@odata.nextLink`` pagination, directory-role filtering, and fail-closed error
handling) with zero network access.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt


@dataclass(frozen=True)
class StubResponse:
    """Minimal httpx.Response-compatible object returned by StubGraphClient."""

    status_code: int
    payload: dict[str, Any] | str

    @property
    def text(self) -> str:
        if isinstance(self.payload, str):
            return self.payload
        return json.dumps(self.payload)

    def json(self) -> dict[str, Any]:
        if isinstance(self.payload, str):
            return json.loads(self.payload)
        return self.payload


class StubOBOApp:
    """Drop-in test fake for ``msal.ConfidentialClientApplication``.

    Produces deterministic per-OID Graph access tokens so ``StubGraphClient``
    resolves memberships for the exact user identified by the validated assertion.
    """

    TOKEN_PREFIX = "stub-graph-token:"

    def __init__(self, *, known_tokens: dict[str, str] | None = None) -> None:
        self._known_tokens = known_tokens if known_tokens is not None else {}
        self._failure: dict[str, str] | None = None
        self.calls: list[dict[str, Any]] = []

    def fail_with(
        self,
        *,
        error: str = "invalid_grant",
        error_description: str = "Stubbed OBO exchange failure",
    ) -> None:
        """Configure subsequent OBO calls to fail closed."""
        self._failure = {
            "error": error,
            "error_description": error_description,
        }

    def clear_failure(self) -> None:
        """Restore normal stubbed OBO behavior."""
        self._failure = None

    def acquire_token_on_behalf_of(
        self,
        user_assertion: str,
        scopes: list[str],
    ) -> dict[str, Any]:
        """Simulate MSAL OBO exchange without making network calls."""
        self.calls.append({"user_assertion": user_assertion, "scopes": list(scopes)})
        if self._failure is not None:
            return dict(self._failure)

        claims = jwt.decode(user_assertion, options={"verify_signature": False})
        oid = claims.get("oid")
        if not oid or not isinstance(oid, str):
            return {
                "error": "invalid_grant",
                "error_description": "Assertion missing oid claim",
            }

        graph_token = f"{self.TOKEN_PREFIX}{oid}"
        self._known_tokens[graph_token] = oid
        return {
            "access_token": graph_token,
            "token_type": "Bearer",
            "scope": " ".join(scopes),
        }


class StubGraphClient:
    """In-memory fake for ``httpx.Client`` serving Graph transitiveMemberOf."""

    BASE_URL = "https://graph.microsoft.com/v1.0/me/transitiveMemberOf"

    def __init__(
        self,
        *,
        token_to_oid: dict[str, str] | None = None,
        page_size: int | None = None,
        group_names: dict[str, str] | None = None,
        include_directory_role: bool = False,
    ) -> None:
        self._token_to_oid = token_to_oid if token_to_oid is not None else {}
        self._groups_by_oid: dict[str, list[dict[str, Any]]] = {}
        self._group_names = group_names or {}
        self._page_size = page_size
        self._include_directory_role = include_directory_role
        self._failure_status: tuple[int, str] | None = None
        self._failure_exc: Exception | None = None
        self.requests: list[str] = []

    def __enter__(self) -> StubGraphClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def set_user_groups(
        self,
        oid: str,
        group_ids: list[str],
        *,
        display_names: dict[str, str] | None = None,
    ) -> None:
        """Configure the directory groups returned for a given user OID."""
        names = {**self._group_names, **(display_names or {})}
        entries: list[dict[str, Any]] = [
            {
                "@odata.type": "#microsoft.graph.group",
                "id": gid,
                "displayName": names.get(gid, gid),
            }
            for gid in group_ids
        ]
        if self._include_directory_role:
            entries.append(
                {
                    "@odata.type": "#microsoft.graph.directoryRole",
                    "id": "stub-directory-role-id",
                    "displayName": "Directory Readers",
                }
            )
        self._groups_by_oid[oid] = entries

    def get_user_groups(self, oid: str) -> list[str]:
        """Return configured group IDs for an OID (excluding non-group objects)."""
        return [
            item["id"]
            for item in self._groups_by_oid.get(oid, [])
            if item.get("@odata.type") == "#microsoft.graph.group"
        ]

    def fail_with(self, *, status_code: int = 503, text: str = "Service Unavailable"):
        """Configure Graph calls to return an HTTP error status."""
        self._failure_exc = None
        self._failure_status = (status_code, text)

    def fail_with_exception(self, exc: Exception) -> None:
        """Configure Graph calls to raise a network/transport exception."""
        self._failure_status = None
        self._failure_exc = exc

    def clear_failure(self) -> None:
        """Restore normal stubbed Graph behavior."""
        self._failure_status = None
        self._failure_exc = None

    def get(self, url: str, headers: dict[str, str] | None = None) -> StubResponse:
        """Serve paginated transitiveMemberOf responses or simulated errors."""
        self.requests.append(url)

        if self._failure_exc is not None:
            raise self._failure_exc
        if self._failure_status is not None:
            code, text = self._failure_status
            return StubResponse(status_code=code, payload=text)

        auth_header = (headers or {}).get("Authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return StubResponse(
                status_code=401,
                payload={"error": {"code": "InvalidAuthenticationToken"}},
            )
        token = auth_header[7:].strip()
        oid = self._token_to_oid.get(token)
        if oid is None:
            return StubResponse(
                status_code=401,
                payload={"error": {"code": "InvalidAuthenticationToken"}},
            )

        all_items = self._groups_by_oid.get(oid, [])
        if self._page_size is None or self._page_size <= 0:
            return StubResponse(status_code=200, payload={"value": all_items})

        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        offset = int(query.get("offset", ["0"])[0])
        page = all_items[offset : offset + self._page_size]
        body: dict[str, Any] = {"value": page}
        next_offset = offset + self._page_size
        if next_offset < len(all_items):
            body["@odata.nextLink"] = f"{self.BASE_URL}?offset={next_offset}"
        return StubResponse(status_code=200, payload=body)


def make_connect_error(message: str = "Network disabled in hermetic test") -> Exception:
    """Create a realistic httpx.ConnectError for Graph network failure tests."""
    return httpx.ConnectError(message)
