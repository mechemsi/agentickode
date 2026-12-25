# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Login. Empty password: one is made at the first start and shown once in the log
    admin_password: str = ""
    auth_disabled: bool = False
    # Other sites whose pages may call this API, comma separated: "https://ui.example.com"
    cors_origins: str = ""
    # Proxies whose X-Forwarded-For is believed, names or addresses, comma separated.
    # "frontend" is the UI container.
    trusted_proxies: str = "frontend"

    # Database
    database_url: str = "postgresql+asyncpg://agentickode:agentickode@postgres:5432/agentickode"

    # Ollama
    ollama_url: str = "http://localhost:11434"

    # OpenHands
    openhands_url: str = "http://localhost:3000"

    # ChromaDB
    chromadb_url: str = "http://localhost:8000"
    chromadb_token: str = ""

    # Gitea
    gitea_url: str = "https://gitea.yourdomain.com"
    gitea_token: str = ""
    gitea_webhook_secret: str = ""  # optional HMAC secret for inbound webhooks

    # Extra git hosts the URL parser recognises: "git.example.com=gitea,code.example.com=gitlab"
    git_host_providers: str = ""

    # GitHub
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    # HMAC secret for inbound webhooks; the PR comment webhook is off without it
    github_webhook_secret: str = ""
    ci_trigger_secret: str = ""  # optional shared secret for POST /api/webhooks/pr-review
    default_agent: str = "claude"  # global default agent when a step/project names none

    # Bitbucket (workspace/repo access token from Bitbucket settings)
    bitbucket_access_token: str = ""
    bitbucket_base_url: str = "https://api.bitbucket.org"

    # GitLab
    gitlab_token: str = ""
    gitlab_api_url: str = "https://gitlab.com"
    gitlab_webhook_secret: str = ""  # secret token or whsec_ signing token

    # Linear
    linear_api_key: str = ""
    linear_webhook_secret: str = ""  # optional HMAC secret for inbound webhooks

    # Plane
    plane_api_url: str = ""
    plane_api_key: str = ""
    plane_webhook_secret: str = ""

    # Inbound webhooks that are off until their secret is set (plane and gitlab too)
    notion_webhook_secret: str = ""
    sentry_webhook_secret: str = ""
    datadog_webhook_secret: str = ""
    grafana_webhook_secret: str = ""
    pagerduty_webhook_secret: str = ""

    # Slack (bidirectional messaging)
    slack_signing_secret: str = ""
    slack_bot_token: str = ""

    # Discord (bidirectional messaging)
    discord_public_key: str = ""  # optional, hex; verifies inbound interactions
    discord_bot_token: str = ""

    # Workspace
    workspace_root: str = "/workspaces"
    default_ssh_key_path: str = "/app/.ssh/id_ed25519"
    sandbox_templates_path: str = "/opt/agentickode/docker/sandboxes"

    # Platform (built-in "platform" workspace server = the host machine)
    # platform_user: OS user that platform terminal/chat/agent launches run as
    #   (via runuser). Empty = run as the backend process user (root) — default.
    platform_user: str = ""
    # platform_ssh_host: when set (e.g. "host-gateway"), the platform server is
    #   seeded as a REMOTE SSH target so it executes on the real host instead of
    #   inside the backend container. Requires host sshd + the container's key in
    #   the host's authorized_keys (see runbooks/platform-host-execution.md).
    #   Empty = keep in-container local execution — default, no host setup needed.
    platform_ssh_host: str = ""
    platform_ssh_port: int = 22
    platform_workspace_root: str = ""  # host-side workspace root when SSH-to-host

    # Encryption
    encryption_key: str = ""

    # App
    app_base_url: str = "http://localhost:5173"

    # Redis
    redis_url: str = "redis://redis:6379/0"

    # Worker
    max_concurrent_runs: int = 3
    poll_interval_seconds: int = 2
    approval_timeout_hours: int = 24
    phase_delay_seconds: int = 10

    # LLM Models
    planner_model: str = "qwen2.5-coder:32b-instruct-q4_K_M"
    coder_model: str = "devstral:24b-q5_K_M"
    reviewer_model: str = "qwen2.5-coder:14b-instruct-q5_K_M"
    fast_model: str = "qwen3:30b-a3b"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @field_validator("cors_origins")
    @classmethod
    def _name_each_origin(cls, value: str) -> str:
        for origin in filter(None, (item.strip() for item in value.split(","))):
            parts = urlsplit(origin)
            if (
                parts.scheme not in ("http", "https")
                or origin != f"{parts.scheme}://{parts.netloc}"
            ):
                raise ValueError(
                    f"CORS_ORIGINS: '{origin}' is not an origin such as https://ui.example.com"
                )
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def allowed_origins(self) -> set[str]:
        """Origins that may use a login: the ones above and the UI's own address."""
        base = urlsplit(self.app_base_url)
        return {*self.cors_origin_list, f"{base.scheme}://{base.netloc}"}


settings = Settings()

# Cost per 1M tokens (input, output) in USD
MODEL_COST_RATES: dict[str, tuple[float, float]] = {
    "claude": (3.0, 15.0),
    "codex": (2.0, 8.0),
    "aider": (3.0, 15.0),
    "gemini": (1.25, 5.0),
    "kimi": (0.5, 2.0),
    "copilot": (0.0, 0.0),
    "ollama": (0.0, 0.0),
}
DEFAULT_COST_RATE: tuple[float, float] = (3.0, 15.0)
