from functools import lru_cache
from importlib.util import find_spec
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def local_stt_installed() -> bool:
    """False in the slim image, which leaves out faster-whisper."""
    return find_spec("faster_whisper") is not None


class Settings(BaseSettings):
    app_name: str = "MeetingMind API"
    version: str = "0.1.0"
    env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    database_url: str = "postgresql+asyncpg://meetingmind:meetingmind@localhost:5432/meetingmind"
    redis_url: str = "redis://localhost:6379/0"
    # Pipeline task retries: exponential backoff with jitter, then the meeting is marked failed.
    task_max_retries: int = 5
    task_retry_backoff_seconds: int = 30
    # Hard limit for one task run; long recordings transcribed on CPU need room.
    task_time_limit_seconds: int = 7200
    # Redis redelivers an unacknowledged task after this long. Kept above the time limit, or a slow
    # task would be started a second time while still running.
    task_visibility_timeout_seconds: int = 10800
    # A task that keeps taking its worker down (out of memory) is given up on after this many starts.
    task_max_deliveries: int = 3
    # The periodic sweeper (app/tasks/sweeper.py). A recording with no new audio for the idle
    # timeout is ended and processed; this includes a capture left paused that long.
    sweep_interval_seconds: int = 60
    # Log what the sweeper would do without doing it (use for the first start after an upgrade).
    sweeper_dry_run: bool = False
    live_idle_timeout_minutes: int = 30
    recording_no_audio_timeout_seconds: int = 21600
    # Unfinished processing untouched for this long is queued again (default: after redelivery).
    processing_stale_seconds: int | None = None
    processing_max_requeues: int = 3
    storage_endpoint: str | None = None
    # Origin browsers use to reach object storage, for signed download URLs. Nginx proxies the
    # bucket there; `storage_endpoint` is only resolvable inside the Compose network.
    storage_public_endpoint: str | None = None
    storage_bucket: str = "meetingmind"
    storage_access_key: str | None = None
    storage_secret_key: SecretStr | None = None
    storage_region: str = "us-east-1"
    jwt_secret: SecretStr = SecretStr("change-me")
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # Failed sign-ins allowed per account and per address in the window (0 turns the limit off).
    login_attempt_limit: int = Field(default=5, ge=0)
    login_attempt_window_seconds: int = Field(default=900, ge=1)
    refresh_cookie_name: str = "refresh_token"
    frontend_url: str = "http://localhost:3000"
    password_reset_notifier: Literal["disabled", "smtp"] = "disabled"
    smtp_host: str | None = None
    smtp_port: int = 1025
    smtp_starttls: bool = False
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_timeout_seconds: int = 10

    # First-run seeding (python -m app.cli.seed). With no password set, no account is created and the
    # first visitor completes the normal bootstrap flow in the console instead.
    seed_admin_email: str | None = None
    seed_admin_password: SecretStr | None = None
    seed_admin_name: str = "MeetingMind Admin"
    seed_workspace_name: str = "MeetingMind"
    seed_workspace_slug: str = "meetingmind"
    seed_sample_meeting: bool = False

    # Demo deployments on a free provider tier: most meetings accepted per UTC day (0 = no limit).
    # The retention sweeper (hidden meetings, expired recordings). "dry-run" only logs what it would delete;
    # see `python -m app.cli.purge_report` before turning it on.
    purge_mode: Literal["dry-run", "on"] = "dry-run"
    purge_interval_seconds: int = Field(default=3600, ge=10)

    # A capture stopped within this many seconds is thrown away instead of becoming a failed meeting (0: keep all).
    min_capture_seconds: int = Field(default=5, ge=0)

    demo_daily_meeting_limit: int = Field(default=0, ge=0)
    demo_daily_question_limit: int = Field(default=0, ge=0)  # Ask AI, per UTC day

    stream_token_ttl_seconds: int = 900
    # Live audio is persisted to object storage in short parts so any API process (or a restart)
    # can pick a meeting up again; frames are acknowledged only once their part is stored.
    live_audio_flush_seconds: float = 1.0
    # Optional public origin used to build wss:// stream URLs (e.g. https://demo.example.com);
    # when unset the URL is derived from the request's Host / X-Forwarded-* headers.
    public_base_url: str | None = None
    # Public demo (docker-compose.demo.yml). All empty by default.
    # Shown as a banner on every page, e.g. that audio leaves the machine.
    demo_notice: str = ""
    # A shared account that can read and ask questions but change nothing.
    demo_viewer_email: str = ""
    demo_viewer_password: SecretStr | None = None

    # Real local AI by default (faster-whisper + Ollama). The mock providers exist for tests only.
    use_mock_ai: bool = False
    # Each AI role has its own provider, base URL, key and model. "openai" means any OpenAI-compatible
    # API (OpenAI, Groq, a self-hosted server); it has no default URL, so nothing leaves this
    # deployment unless an operator names the destination.
    stt_provider: Literal["local", "openai", "mock"] = "local"
    stt_model: str = "whisper-large-v3-turbo"  # hosted provider; local Whisper uses stt_model_size
    stt_base_url: str | None = None
    stt_api_key: SecretStr | None = None
    stt_model_size: str = "base"
    stt_device: str = "cpu"
    stt_language: str | None = None
    # Speaker diarization needs pyannote + a Hugging Face token and is slow on CPU; when disabled every
    # transcript segment is labelled with a single speaker.
    diarization_enabled: bool = True
    diarization_model: str = "pyannote/speaker-diarization-3.1"
    diarization_huggingface_token: SecretStr | None = None
    llm_provider: Literal["ollama", "openai", "mock"] = "ollama"
    llm_model: str = "llama3.2:1b"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    # Sent only when set; for reasoning models such as gpt-oss ("low", "medium", "high").
    llm_reasoning_effort: str | None = None
    # Hosted provider only: a different model for Ask AI, so questions do not spend the summary
    # model's rate limit. Unset: llm_model.
    llm_chat_model: str | None = None
    # Most transcript characters sent in one request; longer transcripts are processed in parts.
    # Unset: 8000 for Ollama, 16000 for a hosted API (fits an 8000 tokens-per-minute free tier).
    llm_max_input_chars: int | None = Field(default=None, ge=1000)
    embedding_provider: Literal["ollama", "openai", "mock"] = "ollama"
    embedding_model: str = "nomic-embed-text"
    embedding_dimensions: int = 768
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="MEETINGMIND_",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("llm_max_input_chars", mode="before")
    @classmethod
    def empty_means_default(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        return value

    @model_validator(mode="after")
    def validate_security_settings(self) -> Self:
        if self.env in {"staging", "production"}:
            secret = self.jwt_secret.get_secret_value()
            known_placeholders = {"change-me", "change-me-in-local-env"}
            if len(secret.encode("utf-8")) < 32 or secret in known_placeholders:
                raise ValueError("MEETINGMIND_JWT_SECRET must contain at least 32 bytes of generated entropy in staging and production")

        if not self.use_mock_ai:
            if self.stt_provider == "local" and not local_stt_installed():
                raise ValueError("This image has no local speech-to-text: set MEETINGMIND_STT_PROVIDER=openai and MEETINGMIND_STT_BASE_URL")
            roles = {
                "STT": (self.stt_provider, self.stt_base_url),
                "LLM": (self.llm_provider, self.llm_base_url),
                "EMBEDDING": (self.embedding_provider, self.embedding_base_url),
            }
            for role, (provider, base_url) in roles.items():
                if provider == "openai" and not base_url:
                    raise ValueError(f"MEETINGMIND_{role}_PROVIDER=openai requires MEETINGMIND_{role}_BASE_URL")

        if self.password_reset_notifier == "smtp":
            missing = [
                name
                for name, value in {
                    "MEETINGMIND_SMTP_HOST": self.smtp_host,
                    "MEETINGMIND_SMTP_FROM_EMAIL": self.smtp_from_email,
                }.items()
                if not value
            ]
            if missing:
                raise ValueError("SMTP password-reset delivery requires " + ", ".join(missing))
            if (self.smtp_username is None) != (self.smtp_password is None):
                raise ValueError("MEETINGMIND_SMTP_USERNAME and MEETINGMIND_SMTP_PASSWORD must be set together")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
