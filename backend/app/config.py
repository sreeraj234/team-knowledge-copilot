from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_ENV_FILE = _REPO_ROOT / ".env"


class Settings(BaseSettings):
    """Application configuration loaded from environment variables and .env file."""

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE) if _ENV_FILE.exists() else ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Microsoft Entra ID
    entra_base_url: str = Field(
        default="https://login.microsoftonline.com", alias="ENTRA_BASE_URL"
    )
    tenant_id: str = Field(default="", alias="TENANT_ID")
    api_client_id: str = Field(default="", alias="API_CLIENT_ID")
    api_client_secret: str = Field(default="", alias="API_CLIENT_SECRET")
    spa_client_id: str = Field(default="", alias="SPA_CLIENT_ID")
    test_client_id: str = Field(default="", alias="TEST_CLIENT_ID")

    # User and Group Object IDs for testing / fixtures
    luke_oid: str = Field(default="", alias="LUKE_OID")
    leia_oid: str = Field(default="", alias="LEIA_OID")
    team_a_group_id: str = Field(default="", alias="TEAM_A_GROUP_ID")
    team_b_group_id: str = Field(default="", alias="TEAM_B_GROUP_ID")

    # Database
    database_url: str = Field(default="", alias="DATABASE_URL")

    # LLM configuration
    llm_provider: Literal["gemini", "local", "stub"] = Field(
        default="stub",
        alias="LLM_PROVIDER",
    )

    gemini_api_key: str = Field(
        default="",
        alias="GEMINI_API_KEY",
    )

    gemini_model: str = Field(
        default="",
        alias="GEMINI_MODEL",
    )

    # Local LLM configuration
    local_llm_base_url: str = Field(
        default="http://localhost:11434",
        alias="LOCAL_LLM_BASE_URL",
    )

    local_llm_model: str = Field(
        default="mistral:latest",
        alias="LOCAL_LLM_MODEL",
    )

    local_llm_timeout: float = Field(
        default=120.0,
        alias="LOCAL_LLM_TIMEOUT",
    )

    # Scopes
    graph_scopes: list[str] = Field(
        default_factory=lambda: ["https://graph.microsoft.com/User.Read"]
    )

    @property
    def authority(self) -> str:
        """Entra ID authority URL."""
        return f"{self.entra_base_url.rstrip('/')}/{self.tenant_id}"

    @property
    def issuer(self) -> str:
        """Expected token issuer for Entra ID v2 tokens."""
        return f"{self.authority}/v2.0"

    @property
    def jwks_uri(self) -> str:
        """JWKS endpoint for fetching public signing keys."""
        return f"{self.authority}/discovery/v2.0/keys"

    @property
    def api_scope(self) -> str:
        """API scope for delegated user access."""
        clean_id = self.api_client_id.removeprefix("api://")
        return f"api://{clean_id}/access_as_user"

    @property
    def allowed_audiences(self) -> list[str]:
        """Audiences acceptable for the backend API token."""
        clean_id = self.api_client_id.removeprefix("api://")
        return [clean_id, f"api://{clean_id}"]


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings singleton instance."""
    return Settings()
