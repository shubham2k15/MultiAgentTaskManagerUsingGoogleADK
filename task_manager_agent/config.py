import os
from dataclasses import dataclass
from urllib.parse import urlencode

from dotenv import load_dotenv
import google.auth
from google.auth.exceptions import DefaultCredentialsError


load_dotenv()

_PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "GIT_HTTP_PROXY",
    "GIT_HTTPS_PROXY",
)


def _env_flag(*names: str, default: str = "false") -> bool:
    for name in names:
        value = os.getenv(name)
        if value is not None:
            return value.strip().lower() in {"1", "true", "yes", "on"}
    return default.strip().lower() in {"1", "true", "yes", "on"}


def _env_value(*names: str, default: str | None = None) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value is not None:
            return value
    return default


def _strip_trailing_slash(value: str | None) -> str | None:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    return candidate.rstrip("/")


@dataclass(frozen=True)
class AppConfig:
    app_name: str = os.getenv("ADK_APP_NAME", "task_manager_agent")
    model: str = os.getenv("ADK_MODEL", "gemini-2.5-flash")
    google_genai_use_vertexai: bool = _env_flag("GOOGLE_GENAI_USE_VERTEXAI")
    google_cloud_project: str | None = _env_value("GOOGLE_CLOUD_PROJECT", "GCP_PROJECT", "GCLOUD_PROJECT")
    google_cloud_location: str | None = _env_value("GOOGLE_CLOUD_LOCATION", default="global")
    enable_supabase_mcp: bool = _env_flag("ENABLE_SUPABASE_MCP", "ENABLE_FIRESTORE_MCP")
    allow_shared_google_account_fallback: bool = _env_flag(
        "ALLOW_SHARED_GOOGLE_ACCOUNT_FALLBACK",
        default="false",
    )
    user_timezone: str = os.getenv("GOOGLE_USER_TIMEZONE", "Asia/Kolkata")
    google_client_id: str | None = os.getenv("GOOGLE_CLIENT_ID")
    google_client_secret: str | None = os.getenv("GOOGLE_CLIENT_SECRET")
    google_refresh_token: str | None = os.getenv("GOOGLE_REFRESH_TOKEN")
    google_calendar_id: str = os.getenv("GOOGLE_CALENDAR_ID", "primary")
    google_tasks_tasklist_id: str = os.getenv("GOOGLE_TASKLIST_ID", "@default")
    google_oauth_client_type: str = os.getenv("GOOGLE_OAUTH_CLIENT_TYPE", "web")
    google_oauth_redirect_port: int = int(os.getenv("GOOGLE_OAUTH_REDIRECT_PORT", "8083"))
    google_oauth_redirect_uri: str = (
        _env_value("GOOGLE_OAUTH_REDIRECT_URI", default="http://localhost:8083/") or "http://localhost:8083/"
    ).strip()
    google_oauth_state_ttl_minutes: int = int(
        _env_value("GOOGLE_OAUTH_STATE_TTL_MINUTES", default="15") or "15"
    )
    app_base_url: str | None = _strip_trailing_slash(_env_value("APP_BASE_URL", "CLOUD_RUN_SERVICE_URL"))
    cloud_run_service_url: str | None = _strip_trailing_slash(_env_value("CLOUD_RUN_SERVICE_URL"))
    supabase_url: str | None = _strip_trailing_slash(_env_value("SUPABASE_URL"))
    supabase_key: str | None = _env_value("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY")
    supabase_project_ref: str | None = _env_value("SUPABASE_PROJECT_REF")
    supabase_schema: str = _env_value("SUPABASE_SCHEMA", default="public") or "public"
    supabase_mcp_url: str = _strip_trailing_slash(
        _env_value("SUPABASE_MCP_URL", default="https://mcp.supabase.com/mcp")
    ) or "https://mcp.supabase.com/mcp"
    supabase_access_token: str | None = _env_value("SUPABASE_ACCESS_TOKEN")
    supabase_mcp_timeout_seconds: float = float(
        _env_value("SUPABASE_MCP_TIMEOUT_SECONDS", default="120") or "120"
    )

    @property
    def has_google_workspace_credentials(self) -> bool:
        return bool(
            self.google_client_id
            and self.google_client_secret
            and self.google_refresh_token
        )

    @property
    def has_google_oauth_client(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def effective_google_oauth_redirect_uri(self) -> str:
        base_url = self.app_base_url or self.cloud_run_service_url
        if base_url:
            return f"{base_url}/oauth/google/callback"
        return self.google_oauth_redirect_uri

    @property
    def supabase_rest_url(self) -> str | None:
        if not self.supabase_url:
            return None
        return f"{self.supabase_url}/rest/v1"

    @property
    def supabase_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.supabase_key:
            headers["apikey"] = self.supabase_key
            headers["Authorization"] = f"Bearer {self.supabase_key}"
        return headers

    @property
    def supabase_mcp_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.supabase_access_token:
            headers["Authorization"] = f"Bearer {self.supabase_access_token}"
        return headers

    @property
    def supabase_mcp_endpoint(self) -> str:
        query = {
            "read_only": "true",
            "features": "database",
        }
        if self.supabase_project_ref:
            query["project_ref"] = self.supabase_project_ref
        return f"{self.supabase_mcp_url}?{urlencode(query)}"

    @property
    def sanitized_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for name in _PROXY_ENV_NAMES:
            env.pop(name, None)
        if self.google_genai_use_vertexai:
            env.pop("GOOGLE_API_KEY", None)
            env.pop("GEMINI_API_KEY", None)
            env["GOOGLE_GENAI_USE_VERTEXAI"] = "TRUE"
            if self.google_cloud_project:
                env["GOOGLE_CLOUD_PROJECT"] = self.google_cloud_project
            if self.google_cloud_location:
                env["GOOGLE_CLOUD_LOCATION"] = self.google_cloud_location
        env["NO_PROXY"] = ",".join(
            filter(
                None,
                [
                    env.get("NO_PROXY"),
                    "localhost",
                    "127.0.0.1",
                    "::1",
                    "googleapis.com",
                    ".googleapis.com",
                    "supabase.com",
                    ".supabase.com",
                ],
            )
        )
        env["no_proxy"] = env["NO_PROXY"]
        return env

    def validate_startup(self) -> list[str]:
        issues: list[str] = []
        if self.google_genai_use_vertexai:
            if not self.google_cloud_project:
                issues.append(
                    "Missing `GOOGLE_CLOUD_PROJECT` for Vertex AI. Set it in `.env`."
                )
            if not self.google_cloud_location:
                issues.append(
                    "Missing `GOOGLE_CLOUD_LOCATION` for Vertex AI. Set it in `.env`, for example `global`."
                )
            try:
                google.auth.default()
            except DefaultCredentialsError:
                issues.append(
                    "Application Default Credentials not found. Run `gcloud auth application-default login` "
                    "or set `GOOGLE_APPLICATION_CREDENTIALS` to a service-account JSON file."
                )
        return issues


settings = AppConfig()
