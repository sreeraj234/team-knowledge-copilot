"""Hermetic authentication and Microsoft Graph fakes for tests and evals."""

from tests.fakes.graph_stub import StubGraphClient, StubOBOApp, make_connect_error
from tests.fakes.token_issuer import (
    DEFAULT_API_CLIENT_ID,
    DEFAULT_API_CLIENT_SECRET,
    DEFAULT_GROUP_IDS,
    DEFAULT_TENANT_ID,
    DEFAULT_TEST_CLIENT_ID,
    DEFAULT_USERS,
    FakeTokenIssuer,
    StaticJWKSClient,
    TestUserSpec,
    generate_rsa_keypair,
)

__all__ = [
    "DEFAULT_API_CLIENT_ID",
    "DEFAULT_API_CLIENT_SECRET",
    "DEFAULT_GROUP_IDS",
    "DEFAULT_TENANT_ID",
    "DEFAULT_TEST_CLIENT_ID",
    "DEFAULT_USERS",
    "FakeTokenIssuer",
    "StaticJWKSClient",
    "StubGraphClient",
    "StubOBOApp",
    "TestUserSpec",
    "generate_rsa_keypair",
    "make_connect_error",
]
