from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ReportLocale(StrEnum):
    JA = "ja"
    EN = "en"


class AuditConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_pages: int = Field(default=100, ge=1, le=10_000)
    max_response_bytes: int = Field(default=5_000_000, ge=10_000, le=50_000_000)
    request_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    crawl_delay_seconds: float = Field(default=0.25, ge=0, le=60)
    max_concurrency: int = Field(default=1, ge=1, le=16)
    max_redirects: int = Field(default=10, ge=0, le=30)
    retry_attempts: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=30)
    max_requests_per_host: int = Field(default=400, ge=1, le=100_000)
    user_agent: str = "LLMOAuditBot/0.4 (+https://example.invalid/llmo-audit)"
    obey_robots: bool = True
    include_subdomains: bool = False
    strip_tracking_parameters: bool = True
    min_main_text_characters: int = Field(default=200, ge=0)
    title_min_characters: int = Field(default=5, ge=0)
    title_max_characters: int = Field(default=70, ge=1)
    description_max_characters: int = Field(default=180, ge=1)
    report_locale: ReportLocale = ReportLocale.JA
