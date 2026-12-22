"""
Core configuration settings.

Manages application configuration using Pydantic Settings.
"""

from typing import Optional, List, Union
from pydantic import model_validator, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings.

    Loads settings from environment variables.
    """

    # Application
    app_name: str = "Agentic Business Operating Platform"
    app_version: str = "1.0.0"
    environment: str = "development"
    root_path: str = ""

    # Public address of the web app. Links in emails and billing redirects use it.
    frontend_url: str = "http://localhost:3000"

    # Database
    database_url: str = "postgresql://agentic_user:agentic_password@localhost:5432/agentic_platform"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Security
    secret_key: str = "change-me-in-production"
    # Encrypts stored connector credentials. Falls back to secret_key when empty; set it
    # separately so that rotating secret_key does not make those credentials unreadable.
    encryption_key: str = ""
    # Comma-separated host names on a private network that connectors may call (on-premise ERP)
    connector_private_hosts: str = ""
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # Email (optional)
    smtp_host: str = ""  # Empty: emails are only logged (not allowed to pass silently in production)
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = "noreply@agenticplatform.com"

    # LLM Provider
    llm_provider: str = "openai"
    openai_api_key: str = ""

    anthropic_api_key: str = ""

    google_api_key: str = ""

    # Model for chat, agents, RAG answers and scans. The fallbacks are tried in order; models
    # whose provider has no key above are skipped.
    litellm_model: str = "gpt-4o-mini"
    litellm_fallback_models: Union[List[str], str] = ["claude-haiku-5-5", "gemini/gemini-flash-latest"]
    litellm_timeout: int = 30
    litellm_max_retries: int = 2

    # Text-to-Speech (TTS) Engine
    tts_enabled: bool = True
    tts_provider: str = "edge"  # edge, openai, sarvam, mock
    tts_model: str = "tts-1-hd"  # tts-1-hd (ChatGPT High-Definition Speech), tts-1
    tts_default_voice: str = "en-US-AriaNeural"
    tts_default_format: str = "audio/mpeg"
    sarvam_api_key: Optional[str] = None

    # File Upload
    max_upload_size: int = 10485760  # 10MB
    upload_dir: str = "/tmp/uploads"  # nosec B108

    # Storage
    storage_type: str = "local"  # local, s3, azure_blob
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    vector_store_type: str = "pgvector"  # options: pgvector

    # CORS
    cors_origins: Union[List[str], str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:8010",
        "http://127.0.0.1:8010",
        "http://localhost:80",
    ]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            if v.startswith("[") and v.endswith("]"):
                import json
                return json.loads(v)
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    # Rate Limiting
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 600
    rate_limit_period: int = 60

    # Session
    session_type: str = "redis"  # memory, redis
    session_cookie_secure: bool = True
    session_cookie_http_only: bool = True
    session_cookie_samesite: str = "lax"

    # JWT
    jwt_access_token_expire_minutes: int = 15
    jwt_refresh_token_expire_days: int = 7
    jwt_algorithm: str = "HS256"

    # MFA
    mfa_issuer: str = "Agentic ERP"

    # SSO
    sso_enabled: bool = False
    sso_provider: str = "google"  # google, azure-ad, okta

    # RAG & Embeddings
    embedding_model: str = "text-embedding-3-small"
    embedding_dimension: int = 1536
    # A second model call checks every claim of an answer against its sources
    rag_verify_claims: bool = True

    # Workflow Engine
    workflow_engine: str = "celery"  # celery, airflow
    workflow_default_timeout: int = 3600
    workflow_max_retries: int = 3

    # Action Engine
    action_default_timeout: int = 60
    action_max_retries: int = 3
    action_idempotency_enabled: bool = True

    # Approval
    approval_low_risk_threshold: float = 0.0
    approval_medium_risk_threshold: float = 1000.0
    approval_high_risk_threshold: float = 10000.0

    # Pagination
    default_page_size: int = 20
    max_page_size: int = 100

    # API Versioning
    api_version: str = "v1"
    api_prefix: str = "/api"

    # Health Check
    health_check_enabled: bool = True
    health_check_interval: int = 30

    # Background Tasks
    batch_size: int = 100
    max_workers: int = 4
    task_timeout: int = 3600

    # Error Handling
    show_errors_in_browser: bool = False
    log_errors_to_file: bool = True
    error_log_file_path: str = "./logs/error.log"

    # Data Retention
    data_retention_days: int = 365
    audit_log_retention_days: int = 365
    session_log_retention_days: int = 90

    # Feature Flags
    feature_flag_agent_automation: bool = True
    feature_flag_approval_workflow: bool = True
    feature_flag_rag_enabled: bool = True
    feature_flag_analytics: bool = True
    feature_flag_billing: bool = True

    # Notifications
    email_notifications_enabled: bool = True
    email_notifications_from: str = "noreply@agenticplatform.com"

    # Webhook
    webhook_enabled: bool = True
    webhook_url: str = ""

    # Notifications (SMS, Email, etc.)
    notification_enabled: bool = True

    # Compliance
    allow_multiple_tenants: bool = True

    # Logging
    log_level: str = "INFO"

    # Sentry
    sentry_dsn: str = ""
    sentry_environment: str = "development"
    sentry_traces_sample_rate: float = 1.0

    # Stripe Billing
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_id_pro: str = ""
    stripe_price_id_enterprise: str = ""

    # Per-tenant monthly token budgets (total input+output tokens)
    monthly_token_budget_free: int = 100_000
    monthly_token_budget_pro: int = 5_000_000
    monthly_token_budget_enterprise: int = 50_000_000

    # Structlog output format: "json" in production, "console" in development
    structlog_format: str = "console"

    # Password hashing algorithm: "argon2" (production default) or "bcrypt"
    password_hash_algorithm: str = "argon2"

    # OpenTelemetry
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"
    otel_service_name: str = "agentic-platform"
    otel_exporter_otlp_protocol: str = "grpc"

    # LangSmith Observability & Agent Tracing
    langchain_tracing_v2: bool = False
    langchain_endpoint: str = "https://api.smith.langchain.com"
    langchain_api_key: Optional[str] = None
    langchain_project: str = "AI-Native-ERP"

    # Monitoring
    prometheus_enabled: bool = True
    # Bearer token required to read /metrics. In production /metrics is disabled while empty.
    metrics_token: str = ""
    prometheus_port: int = 9090

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        """Enforces critical security constraints in production/staging environments."""
        env = (self.environment or "").strip().lower()
        if env in ("production", "prod", "staging"):
            if not self.secret_key or self.secret_key == "change-me-in-production" or len(self.secret_key) < 32:
                raise ValueError(
                    "FATAL SECURITY CONFIGURATION: 'secret_key' must be securely generated and at least 32 characters long in production/staging environments!"
                )
            if self.show_errors_in_browser:
                raise ValueError(
                    "FATAL SECURITY CONFIGURATION: 'show_errors_in_browser' must be False in production/staging environments!"
                )
        if env in ("production", "prod"):
            # Without its own key, stored credentials are encrypted with SECRET_KEY and are lost when that is rotated
            if not self.encryption_key or self.encryption_key == self.secret_key:
                raise ValueError(
                    "FATAL SECURITY CONFIGURATION: 'encryption_key' must be set, and differ from 'secret_key', in production!"
                )
            if ":app_pass@" in self.database_url:
                raise ValueError(
                    "FATAL SECURITY CONFIGURATION: 'database_url' uses the default development password in production!"
                )
            if not self.frontend_url.startswith("https://") and "localhost" not in self.frontend_url:
                raise ValueError("FATAL CONFIGURATION: 'frontend_url' must use https:// in production.")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in ("production", "prod")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


# Create global settings instance
settings = Settings()


def get_settings() -> Settings:
    """Get settings instance.

    Returns:
        Settings: Settings instance
    """
    return settings
