from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FindingStatus(StrEnum):
    PASS = "pass"
    WARNING = "warning"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    ERROR = "error"


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Category(StrEnum):
    CRAWLABILITY = "crawlability"
    INDEXABILITY = "indexability"
    METADATA = "metadata"
    EXTRACTABILITY = "extractability"
    STRUCTURED_DATA = "structured_data"
    AUTHORITY = "authority"
    LINKS = "links"
    CONSISTENCY = "consistency"


class RedirectHop(FrozenModel):
    url: str
    status_code: int
    location: str | None = None


class FetchError(FrozenModel):
    url: str
    code: str
    message: str


class PageSnapshot(FrozenModel):
    requested_url: str
    final_url: str
    status_code: int
    headers: dict[str, str] = Field(default_factory=dict)
    redirect_history: tuple[RedirectHop, ...] = ()
    body_sha256: str
    body_size: int
    snapshot_path: str
    fetched_at: datetime


class Heading(FrozenModel):
    level: int
    text: str


class Link(FrozenModel):
    url: str
    text: str = ""
    rel: tuple[str, ...] = ()
    internal: bool


class StructuredDataBlock(FrozenModel):
    syntax: str
    data: Any | None = None
    parse_error: str | None = None


class ExtractedPage(FrozenModel):
    url: str
    requested_url: str
    status_code: int
    headers: dict[str, str]
    redirect_history: tuple[RedirectHop, ...] = ()
    source_sha256: str
    normalized_content_sha256: str
    title: str | None = None
    description: str | None = None
    canonical_urls: tuple[str, ...] = ()
    robots_directives: tuple[str, ...] = ()
    language: str | None = None
    headings: tuple[Heading, ...] = ()
    links: tuple[Link, ...] = ()
    main_text: str = ""
    body_text: str = ""
    author: str | None = None
    published_at: str | None = None
    modified_at: str | None = None
    page_type: str | None = None
    structured_data: tuple[StructuredDataBlock, ...] = ()
    extraction_warnings: tuple[str, ...] = ()

    @property
    def h1s(self) -> tuple[Heading, ...]:
        return tuple(heading for heading in self.headings if heading.level == 1)

    @property
    def internal_links(self) -> tuple[Link, ...]:
        return tuple(link for link in self.links if link.internal)


class Evidence(FrozenModel):
    source: str
    actual: Any | None = None
    expected: Any | None = None
    selector: str | None = None
    note: str | None = None


class Remediation(FrozenModel):
    summary: str
    owner: Literal["engineer", "content", "marketing", "mixed"] = "mixed"
    effort: Literal["low", "medium", "high", "unknown"] = "unknown"


class Finding(FrozenModel):
    finding_id: str
    rule_id: str
    rule_version: str
    category: Category
    status: FindingStatus
    severity: Severity
    weight: float = Field(ge=0)
    url: str | None = None
    message: str
    technical_impact: str
    business_impact: str
    evidence: tuple[Evidence, ...] = ()
    remediation: Remediation | None = None
    confidence: float = Field(default=1.0, ge=0, le=1)


class RobotsEvaluation(FrozenModel):
    user_agent: str
    url: str
    allowed: bool
    matched_rule: str | None = None


class SiteContext(FrozenModel):
    start_url: str
    pages: tuple[ExtractedPage, ...]
    robots_url: str | None = None
    robots_text: str | None = None
    sitemap_urls: tuple[str, ...] = ()
    fetch_errors: tuple[FetchError, ...] = ()


class CategoryScore(FrozenModel):
    category: Category
    score: float
    applicable_weight: float
    pass_count: int
    warning_count: int
    fail_count: int
    unknown_count: int


class IssueGroup(FrozenModel):
    rule_id: str
    severity: Severity
    message: str
    affected_urls: tuple[str, ...]
    affected_count: int


class SiteSummary(FrozenModel):
    page_count: int
    analyzed_page_count: int
    category_scores: tuple[CategoryScore, ...]
    critical_blocker_ids: tuple[str, ...]
    issue_groups: tuple[IssueGroup, ...]
    radar: dict[str, float]


class AnalysisManifest(FrozenModel):
    schema_version: str
    engine_version: str
    ruleset_version: str
    dependency_lock_sha256: str | None = None
    started_at: datetime
    completed_at: datetime
    start_url: str
    settings: dict[str, Any]
    snapshot_hashes: tuple[str, ...]


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def canonical_json_bytes(value: BaseModel | dict[str, Any] | list[Any]) -> bytes:
    data = _jsonable(value)
    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def stable_finding_id(
    *,
    rule_id: str,
    url: str | None,
    status: FindingStatus,
    evidence: tuple[Evidence, ...],
) -> str:
    identity = {
        "rule_id": rule_id,
        "url": url,
        "status": status.value,
        "evidence": [item.model_dump(mode="json", exclude_none=True) for item in evidence],
    }
    digest = hashlib.sha256(canonical_json_bytes(identity)).hexdigest()[:16]
    return f"{rule_id}:{digest}"
