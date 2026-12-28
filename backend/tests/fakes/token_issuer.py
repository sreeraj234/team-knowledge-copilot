"""Ephemeral RSA token issuer and zero-network PyJWKClient override for tests.

Generates an in-memory RSA key pair and serves its public key as a real
RFC 7517 JWKS document to ``jwt.PyJWKClient`` without touching the network,
allowing tests to exercise the real ``app.auth.validate_token()`` path.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

# Deterministic fixture namespace matching scripts/generate_synthetic_docs.py
_FIXTURE_NAMESPACE = uuid.UUID("7f3d9a10-4b2e-4c8d-9e1a-2b3c4d5e6f70")

DEFAULT_TENANT_ID = str(uuid.uuid5(_FIXTURE_NAMESPACE, "tenant:kestrel-cloud"))
DEFAULT_API_CLIENT_ID = "00000000-0000-0000-0000-00000000a911"
DEFAULT_API_CLIENT_SECRET = "hermetic-test-client-secret"
DEFAULT_TEST_CLIENT_ID = "00000000-0000-0000-0000-00000000c111"

DEFAULT_GROUP_IDS: dict[str, str] = {
    "team-a": str(uuid.uuid5(_FIXTURE_NAMESPACE, "group:team-a")),
    "team-b": str(uuid.uuid5(_FIXTURE_NAMESPACE, "group:team-b")),
}


@dataclass(frozen=True)
class TestUserSpec:
    """Canonical identity and default group membership for a test persona."""

    key: str
    oid: str
    upn: str
    name: str
    default_groups: tuple[str, ...]


_LUKE_SPEC = TestUserSpec(
    key="luke",
    oid=str(uuid.uuid5(_FIXTURE_NAMESPACE, "user:luke")),
    upn="luke@kestrel-cloud.onmicrosoft.com",
    name="Luke Skywalker",
    default_groups=(DEFAULT_GROUP_IDS["team-a"],),
)

_LEIA_SPEC = TestUserSpec(
    key="leia",
    oid=str(uuid.uuid5(_FIXTURE_NAMESPACE, "user:leia")),
    upn="leia@kestrel-cloud.onmicrosoft.com",
    name="Leia Organa",
    default_groups=(DEFAULT_GROUP_IDS["team-b"],),
)

# Issue #19 specifies as_user("alice") and as_user("bob"); repo fixtures use
# Luke (team-a) and Leia (team-b). Map both sets to the same canonical OIDs so
# hermetic auth tests work seamlessly with 002_seed.sql and eval cases.
DEFAULT_USERS: dict[str, TestUserSpec] = {
    "luke": _LUKE_SPEC,
    "alice": _LUKE_SPEC,
    "leia": _LEIA_SPEC,
    "bob": _LEIA_SPEC,
}


def generate_rsa_keypair() -> tuple[bytes, rsa.RSAPublicKey, str]:
    """Generate an ephemeral 2048-bit RSA key pair and deterministic kid."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_key = private_key.public_key()
    public_der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    kid = f"test-key-{hashlib.sha256(public_der).hexdigest()[:16]}"
    return private_pem, public_key, kid


class StaticJWKSClient(jwt.PyJWKClient):
    """PyJWKClient subclass backed by an in-memory JWKS dictionary.

    Exercises PyJWT's real ``get_signing_key_from_jwt()``, ``PyJWKSet``, and
    ``kid`` lookup logic while performing zero network requests.
    """

    def __init__(self, jwks_data: dict[str, Any], uri: str) -> None:
        super().__init__(uri, cache_keys=True, max_cached_keys=16, lifespan=3600)
        self._jwks_data = jwks_data

    def fetch_data(self) -> dict[str, Any]:
        """Return the configured JWKS payload instead of fetching over HTTP."""
        return self._jwks_data


class FakeTokenIssuer:
    """Mints signed RS256 Entra ID v2.0 JWTs backed by a StaticJWKSClient."""

    def __init__(
        self,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        api_client_id: str = DEFAULT_API_CLIENT_ID,
    ) -> None:
        self.tenant_id = tenant_id
        self.api_client_id = api_client_id
        self.authority = f"https://login.microsoftonline.com/{tenant_id}"
        self.issuer_url = f"{self.authority}/v2.0"
        self.jwks_uri = f"{self.authority}/discovery/v2.0/keys"

        self._private_pem, self._public_key, self.kid = generate_rsa_keypair()

        jwk = RSAAlgorithm.to_jwk(self._public_key, as_dict=True)
        jwk["use"] = "sig"
        jwk["alg"] = "RS256"
        jwk["kid"] = self.kid
        self.jwks: dict[str, Any] = {"keys": [jwk]}
        self.jwks_client = StaticJWKSClient(self.jwks, uri=self.jwks_uri)

    def mint_token(
        self,
        *,
        oid: str | None,
        tid: str | None = None,
        aud: str | None = None,
        iss: str | None = None,
        scp: str | list[str] | None = "access_as_user",
        exp: datetime | int | None = None,
        expired: bool = False,
        expires_in_seconds: int = 3600,
        upn: str | None = None,
        name: str | None = None,
        sub: str = "pairwise-sub-never-trust",
        extra_claims: dict[str, Any] | None = None,
        signing_key: bytes | None = None,
        kid: str | None = None,
    ) -> str:
        """Mint a signed RS256 JWT with configurable Entra ID claims."""
        now = datetime.now(UTC)
        if exp is None:
            delta = (
                timedelta(seconds=-expires_in_seconds)
                if expired
                else timedelta(seconds=expires_in_seconds)
            )
            exp_ts = int((now + delta).timestamp())
        elif isinstance(exp, datetime):
            exp_ts = int(exp.timestamp())
        else:
            exp_ts = exp

        payload: dict[str, Any] = {
            "iat": int(now.timestamp()),
            "nbf": int((now - timedelta(minutes=5)).timestamp()),
            "exp": exp_ts,
            "iss": self.issuer_url if iss is None else iss,
            "aud": self.api_client_id if aud is None else aud,
            "sub": sub,
        }
        if tid is None:
            payload["tid"] = self.tenant_id
        else:
            payload["tid"] = tid
        if oid is not None:
            payload["oid"] = oid
        if scp is not None:
            payload["scp"] = scp
        if upn is not None:
            payload["preferred_username"] = upn
        if name is not None:
            payload["name"] = name
        if extra_claims:
            payload.update(extra_claims)

        headers = {"kid": self.kid if kid is None else kid}
        key = self._private_pem if signing_key is None else signing_key
        return jwt.encode(payload, key, algorithm="RS256", headers=headers)
