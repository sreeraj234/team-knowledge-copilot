"""Hermetic auth tests using the real validate_token() and OBO pipeline.

All tests run with zero network access by backing ``PyJWKClient`` with an
in-memory RFC 7517 JWKS and stubbing MSAL OBO and Microsoft Graph responses.
"""

from __future__ import annotations

import socket

import pytest
from app.auth import (
    GraphResolutionError,
    OBOExchangeError,
    TokenValidationError,
    authenticate_and_resolve,
    get_current_user,
    resolve_user_groups,
    validate_token,
)
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from tests.conftest import HermeticAuth
from tests.fakes import (
    DEFAULT_API_CLIENT_ID,
    DEFAULT_GROUP_IDS,
    DEFAULT_TENANT_ID,
    DEFAULT_USERS,
    StubGraphClient,
    generate_rsa_keypair,
    make_connect_error,
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail immediately if any test in this module attempts a network socket."""

    def _deny_socket(*_args, **_kwargs):
        raise AssertionError("Network access is forbidden in hermetic auth tests")

    monkeypatch.setattr(socket, "create_connection", _deny_socket)


# ===========================================================================
# 1. Happy-path identity & group resolution (real validate_token + OBO path)
# ===========================================================================


def test_as_user_alice_and_bob_resolve_distinct_identities(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """as_user('alice') and as_user('bob') authenticate through real auth.py."""
    alice_token = as_user("alice")
    bob_token = as_user("bob")

    alice = authenticate_and_resolve(alice_token)
    bob = authenticate_and_resolve(bob_token)

    assert alice.oid == DEFAULT_USERS["luke"].oid
    assert alice.tenant_id == hermetic_auth.settings.tenant_id
    assert alice.groups == [DEFAULT_GROUP_IDS["team-a"]]

    assert bob.oid == DEFAULT_USERS["leia"].oid
    assert bob.tenant_id == hermetic_auth.settings.tenant_id
    assert bob.groups == [DEFAULT_GROUP_IDS["team-b"]]


def test_as_user_luke_and_leia_aliases_match_seed_principals(as_user) -> None:
    """Luke/Leia aliases resolve to the same canonical OIDs as Alice/Bob."""
    luke = authenticate_and_resolve(as_user("luke"))
    leia = authenticate_and_resolve(as_user("leia"))

    assert luke.oid == DEFAULT_USERS["alice"].oid
    assert luke.groups == [DEFAULT_GROUP_IDS["team-a"]]
    assert leia.oid == DEFAULT_USERS["bob"].oid
    assert leia.groups == [DEFAULT_GROUP_IDS["team-b"]]


def test_as_user_supports_dynamic_group_membership_changes(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """Stubbed directory groups can be updated dynamically between requests."""
    token = as_user("alice", groups=[DEFAULT_GROUP_IDS["team-a"]])
    first = authenticate_and_resolve(token)
    assert first.groups == [DEFAULT_GROUP_IDS["team-a"]]

    # Simulate removing Alice from team-a and adding her to team-b
    hermetic_auth.graph_client.set_user_groups(
        DEFAULT_USERS["alice"].oid,
        [DEFAULT_GROUP_IDS["team-b"]],
    )
    second = authenticate_and_resolve(token)
    assert second.groups == [DEFAULT_GROUP_IDS["team-b"]]


def test_validate_token_accepts_api_uri_audience(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """Real validate_token() accepts api://<API_CLIENT_ID> audience."""
    token = as_user("alice", aud=f"api://{DEFAULT_API_CLIENT_ID}")
    claims = validate_token(token)
    assert claims["oid"] == DEFAULT_USERS["alice"].oid
    assert claims["aud"] == f"api://{DEFAULT_API_CLIENT_ID}"


def test_get_current_user_via_fastapi_endpoint(as_user) -> None:
    """FastAPI dependency resolves UserIdentity end-to-end with no network."""
    app = FastAPI()

    @app.get("/whoami")
    def whoami(user=Depends(get_current_user)) -> dict:
        return {"oid": user.oid, "groups": user.groups, "tenant_id": user.tenant_id}

    client = TestClient(app)
    token = as_user("alice")
    resp = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    assert resp.json() == {
        "oid": DEFAULT_USERS["alice"].oid,
        "groups": [DEFAULT_GROUP_IDS["team-a"]],
        "tenant_id": DEFAULT_TENANT_ID,
    }


def test_graph_stub_pagination_and_role_filtering() -> None:
    """StubGraphClient paginates via @odata.nextLink and excludes roles."""
    token_map = {"tok-1": "oid-1"}
    stub = StubGraphClient(
        token_to_oid=token_map,
        page_size=1,
        include_directory_role=True,
        group_names={
            DEFAULT_GROUP_IDS["team-a"]: "team-a",
            DEFAULT_GROUP_IDS["team-b"]: "team-b",
        },
    )
    stub.set_user_groups(
        "oid-1",
        [DEFAULT_GROUP_IDS["team-a"], DEFAULT_GROUP_IDS["team-b"]],
    )

    group_ids, details = resolve_user_groups("tok-1", http_client=stub)

    assert group_ids == [DEFAULT_GROUP_IDS["team-a"], DEFAULT_GROUP_IDS["team-b"]]
    assert [d.display_name for d in details] == ["team-a", "team-b"]
    assert len(stub.requests) == 3  # 2 groups + 1 directoryRole across 3 pages


# ===========================================================================
# 2. Fail-closed negative tests (expired, wrong aud, wrong tid, scope, Graph)
# ===========================================================================


def test_expired_token_rejected(as_user) -> None:
    """Expired token fails real JWT exp check."""
    token = as_user("alice", expired=True)
    with pytest.raises(TokenValidationError, match="JWT verification failed"):
        authenticate_and_resolve(token)


def test_wrong_audience_rejected(as_user) -> None:
    """Token issued for another API audience fails closed."""
    token = as_user("alice", aud="00000000-0000-0000-0000-deadbeefcafe")
    with pytest.raises(TokenValidationError, match="JWT verification failed"):
        authenticate_and_resolve(token)


def test_wrong_tenant_rejected(as_user) -> None:
    """Token carrying a foreign tid claim fails closed."""
    token = as_user("alice", tid="99999999-9999-9999-9999-999999999999")
    with pytest.raises(TokenValidationError, match="Token tenant ID"):
        authenticate_and_resolve(token)


def test_wrong_issuer_rejected(as_user) -> None:
    """Token issued by an unexpected authority fails closed."""
    token = as_user(
        "alice",
        iss="https://login.microsoftonline.com/attacker-tenant/v2.0",
    )
    with pytest.raises(TokenValidationError, match="JWT verification failed"):
        authenticate_and_resolve(token)


def test_missing_scope_rejected(as_user) -> None:
    """Token lacking access_as_user fails closed."""
    token = as_user("alice", scp="User.Read")
    with pytest.raises(TokenValidationError, match="access_as_user"):
        authenticate_and_resolve(token)


def test_absent_scope_claim_rejected(as_user) -> None:
    """Token with no scp claim at all fails closed."""
    token = as_user("alice", scp=None)
    with pytest.raises(TokenValidationError, match="access_as_user"):
        authenticate_and_resolve(token)


def test_missing_oid_rejected_even_with_sub(as_user) -> None:
    """Token missing oid fails closed even when sub is populated."""
    token = as_user("alice", oid=None, sub="attacker-spoofed-sub")
    with pytest.raises(TokenValidationError, match="missing valid 'oid'"):
        authenticate_and_resolve(token)


def test_untrusted_signing_key_rejected(as_user) -> None:
    """Token signed by a rogue RSA key fails real PyJWT signature check."""
    rogue_private_pem, _pub, _kid = generate_rsa_keypair()
    token = as_user("alice", signing_key=rogue_private_pem)
    with pytest.raises(TokenValidationError, match="JWT verification failed"):
        authenticate_and_resolve(token)


def test_unknown_kid_rejected(as_user) -> None:
    """Token with an unknown kid fails real StaticJWKSClient lookup."""
    token = as_user("alice", kid="nonexistent-key-id")
    with pytest.raises(TokenValidationError, match="Unable to retrieve signing key"):
        authenticate_and_resolve(token)


def test_obo_exchange_failure_fails_closed(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """OBO failure aborts request instead of falling back to empty groups."""
    token = as_user("alice")
    hermetic_auth.obo_app.fail_with(
        error="invalid_grant",
        error_description="Simulated OBO failure",
    )
    with pytest.raises(OBOExchangeError, match="invalid_grant"):
        authenticate_and_resolve(token)


def test_graph_http_failure_fails_closed(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """Graph 503 error aborts request instead of returning partial/empty access."""
    token = as_user("alice")
    hermetic_auth.graph_client.fail_with(status_code=503, text="Service Unavailable")
    with pytest.raises(GraphResolutionError, match="status 503"):
        authenticate_and_resolve(token)


def test_graph_network_failure_fails_closed(
    hermetic_auth: HermeticAuth,
    as_user,
) -> None:
    """Graph network failure aborts request and surfaces as HTTP 401."""
    token = as_user("alice")
    hermetic_auth.graph_client.fail_with_exception(make_connect_error("boom"))

    with pytest.raises(GraphResolutionError, match="Network error"):
        authenticate_and_resolve(token)

    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as exc_info:
        get_current_user(creds)
    assert exc_info.value.status_code == 401


def test_graph_stub_rejects_unknown_graph_token() -> None:
    """StubGraphClient mimics Graph by rejecting unknown bearer tokens with 401."""
    stub = StubGraphClient(token_to_oid={"valid-graph-tok": "oid-1"})
    with pytest.raises(GraphResolutionError, match="status 401"):
        resolve_user_groups("wrong-graph-tok", http_client=stub)
