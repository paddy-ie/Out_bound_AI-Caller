from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Centralised configuration loader using environment variables.

    Environment variables should be defined in a `.env` file or exported in
    the shell before running the application.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # SIP / Goldfish / Asterisk
    goldfish_sip_username: str = Field(..., env="GOLDFISH_SIP_USERNAME")
    goldfish_sip_password: str = Field(..., env="GOLDFISH_SIP_PASSWORD")
    goldfish_sip_domain: str = Field(..., env="GOLDFISH_SIP_DOMAIN")
    asterisk_ari_url: str = Field(default="http://127.0.0.1:8088/ari")
    asterisk_ari_user: str = Field(..., env="ASTERISK_ARI_USER")
    asterisk_ari_password: str = Field(..., env="ASTERISK_ARI_PASSWORD")
    asterisk_app_name: str = Field(default="goldfish_ai_app")
    rtp_listen_host: str = Field(default="0.0.0.0")
    rtp_listen_port: int = Field(default=40000)

    # Realtime AI providers
    deepgram_api_key: str = Field(..., env="DEEPGRAM_API_KEY")
    deepgram_model: str = Field(default="nova-2-general")
    openai_api_key: str = Field(..., env="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-realtime-preview")
    elevenlabs_api_key: str = Field(..., env="ELEVENLABS_API_KEY")
    elevenlabs_voice_id: str = Field(..., env="ELEVENLABS_VOICE_ID")

    # Application runtime
    outbound_csv_path: Path = Field(default=Path("outbound.csv"))
    transcript_dir: Path = Field(default=Path("events/transcripts"))
    log_dir: Path = Field(default=Path("events/logs"))
    max_concurrent_calls: int = Field(default=3)
    call_timeout_seconds: int = Field(default=120)
    sentiment_threshold: float = Field(default=0.4)
    enable_inbound: bool = Field(default=True)
    email_request_log: Path = Field(default=Path("events/actions/email_requests.jsonl"))
    human_agent_endpoint: Optional[str] = Field(default=None, env="HUMAN_AGENT_ENDPOINT")
    human_agent_caller_id: Optional[str] = Field(default=None, env="HUMAN_AGENT_CALLER_ID")
    remove_ai_after_handoff: bool = Field(default=True)

    @field_validator("transcript_dir", "log_dir", "email_request_log", mode="before")
    def _expand_dirs(cls, value: Path | str) -> Path:
        path = Path(value).expanduser().resolve()
        if path.suffix:
            path.parent.mkdir(parents=True, exist_ok=True)
        else:
            path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
