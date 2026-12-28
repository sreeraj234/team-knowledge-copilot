"""Shared pytest fixtures for hermetic authentication and Graph stubbing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from app.config import Settings
from tests.fakes import (
    DEFAULT_API_CLIENT_ID,
    DEFAULT_API_CLIENT_SECRET,
    DEFAULT_GROUP_IDS,
    DEFAULT_TENANT_ID,
    DEFAULT_TEST_CLIENT_ID,
    DEFAULT_USERS,
    FakeTokenIssuer,
    StubGraphClient,
    StubOBOApp,
)


@dataclass
class HermeticAuth:
    """Bundled fake token issuer, settings, OBO stub, and Graph stub."""

    settings: Settings
    issuer: FakeTokenIssuer
    obo_app: StubOBOApp
    graph_client: StubGraphClient

    def as_user(
        self,
        name: str,
        *,
        groups: list[str] | None = None,
        **token_kwargs: Any,
    ) -> str:
        """Configure stubbed Graph groups for ``name`` and return a valid JWT.

        Supports ``"alice"`` / ``"luke"`` (team-a) and ``"bob"`` / ``"leia"``
        (team-b) out of the box.
        """
        key = name.strip().lower()
        if key not in DEFAULT_USERS:
            supported = ", ".join(sorted(DEFAULT_USERS))
            raise ValueError(
                f"Unknown test user '{name}'. Expected one of: {supported}"
            )

        spec = DEFAULT_USERS[key]
        target_groups = list(spec.default_groups) if groups is None else list(groups)
        self.graph_client.set_user_groups(spec.oid, target_groups)

        return self.issuer.mint_token(
            oid=token_kwargs.pop("oid", spec.oid),
            upn=token_kwargs.pop("upn", spec.upn),
            name=token_kwargs.pop("name", spec.name),
            **token_kwargs,
        )


@pytest.fixture(scope="session")
def fake_token_issuer() -> FakeTokenIssuer:
    """Session-scoped ephemeral RSA token issuer backed by a static JWKS."""
    return FakeTokenIssuer(
        tenant_id=DEFAULT_TENANT_ID,
        api_client_id=DEFAULT_API_CLIENT_ID,
    )


@pytest.fixture
def hermetic_auth(
    fake_token_issuer: FakeTokenIssuer,
    monkeypatch: pytest.MonkeyPatch,
) -> HermeticAuth:
    """Wire fake JWKS, stub OBO, and stub Graph into ``app.auth`` with no network.

    Exercises the real ``validate_token()``, ``exchange_obo_token()``,
    ``resolve_user_groups()``, ``authenticate_and_resolve()``, and
    ``get_current_user()`` implementations end to end.
    """
    settings = Settings(
        TENANT_ID=fake_token_issuer.tenant_id,
        API_CLIENT_ID=fake_token_issuer.api_client_id,
        API_CLIENT_SECRET=DEFAULT_API_CLIENT_SECRET,
        TEST_CLIENT_ID=DEFAULT_TEST_CLIENT_ID,
        LUKE_OID=DEFAULT_USERS["luke"].oid,
        LEIA_OID=DEFAULT_USERS["leia"].oid,
        TEAM_A_GROUP_ID=DEFAULT_GROUP_IDS["team-a"],
        TEAM_B_GROUP_ID=DEFAULT_GROUP_IDS["team-b"],
    )
    token_to_oid: dict[str, str] = {}
    obo_app = StubOBOApp(known_tokens=token_to_oid)
    group_names = {gid: name for name, gid in DEFAULT_GROUP_IDS.items()}
    graph_client = StubGraphClient(
        token_to_oid=token_to_oid,
        group_names=group_names,
    )

    monkeypatch.setattr("app.auth.get_settings", lambda: settings)
    monkeypatch.setattr(
        "app.auth.get_jwks_client",
        lambda _uri: fake_token_issuer.jwks_client,
    )
    monkeypatch.setattr(
        "app.auth.msal.ConfidentialClientApplication",
        lambda **_kwargs: obo_app,
    )
    monkeypatch.setattr(
        "app.auth.httpx.Client",
        lambda **_kwargs: graph_client,
    )

    return HermeticAuth(
        settings=settings,
        issuer=fake_token_issuer,
        obo_app=obo_app,
        graph_client=graph_client,
    )


@pytest.fixture
def as_user(hermetic_auth: HermeticAuth):
    """Return a helper that sets stubbed groups and mints a valid user JWT."""
    return hermetic_auth.as_user
