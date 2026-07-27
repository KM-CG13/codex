from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field, field_validator

from .models import ExtractedPage, FrozenModel, SiteContext, canonical_json_bytes
from .version import ENGINE_VERSION

SEMANTIC_SCHEMA_VERSION = "1.0"
SEMANTIC_PROMPT_CONTRACT_VERSION = "page-classification-v1"
SEMANTIC_PROMPT_INSTRUCTIONS = (
    "For each page, return concise candidate topics, search intents, and named entities. "
    "Use only the supplied page payload, do not grade technical quality, and do not produce "
    "or modify audit findings or scores."
)


class _HasUrl(Protocol):
    url: str


class SemanticSource(StrEnum):
    AI = "ai"
    MANUAL = "manual"
    AI_WITH_MANUAL = "ai_with_manual"
    FALLBACK = "fallback"


class SemanticEntity(FrozenModel):
    name: str = Field(min_length=1, max_length=200)
    entity_type: str | None = Field(default=None, min_length=1, max_length=100)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("name", "entity_type", mode="before")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


def _normalize_labels(value: object) -> tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError("Expected a list of labels")
    normalized: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("Labels must be strings")
        label = item.strip()
        if not label:
            raise ValueError("Labels must not be empty")
        key = label.casefold()
        if key not in seen:
            normalized.append(label)
            seen.add(key)
    if len(normalized) > 20:
        raise ValueError("At most 20 labels are allowed per field")
    return tuple(normalized)


class SemanticPagePayload(FrozenModel):
    url: str
    source_sha256: str
    normalized_content_sha256: str
    language: str | None = None
    title: str | None = None
    description: str | None = None
    headings: tuple[str, ...] = ()
    main_text: str
    main_text_truncated: bool


class SemanticRequestPage(FrozenModel):
    input_sha256: str
    payload: SemanticPagePayload


class SemanticRequest(FrozenModel):
    schema_version: str = SEMANTIC_SCHEMA_VERSION
    prompt_contract_version: str = SEMANTIC_PROMPT_CONTRACT_VERSION
    instructions: str = SEMANTIC_PROMPT_INSTRUCTIONS
    generated_by_engine: str = ENGINE_VERSION
    max_pages: int = Field(ge=1, le=10_000)
    max_text_characters: int = Field(ge=200, le=100_000)
    pages: tuple[SemanticRequestPage, ...]
    request_sha256: str


class SemanticAnnotations(FrozenModel):
    topics: tuple[str, ...] = ()
    search_intents: tuple[str, ...] = ()
    entities: tuple[SemanticEntity, ...] = ()

    @field_validator("topics", "search_intents", mode="before")
    @classmethod
    def normalize_labels(cls, value: object) -> tuple[str, ...]:
        return _normalize_labels(value) or ()


class SemanticPageResponse(SemanticAnnotations):
    url: str
    input_sha256: str


class SemanticResponse(FrozenModel):
    schema_version: str = SEMANTIC_SCHEMA_VERSION
    request_sha256: str
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    prompt_version: str = Field(min_length=1, max_length=100)
    temperature: float = Field(ge=0, le=2)
    generated_at: datetime
    provider_request_id: str | None = Field(default=None, max_length=300)
    pages: tuple[SemanticPageResponse, ...]

    @field_validator(
        "provider",
        "model",
        "prompt_version",
        "provider_request_id",
        mode="before",
    )
    @classmethod
    def strip_metadata(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class SemanticManualPage(FrozenModel):
    url: str
    topics: tuple[str, ...] | None = None
    search_intents: tuple[str, ...] | None = None
    entities: tuple[SemanticEntity, ...] | None = None
    note: str | None = Field(default=None, max_length=1_000)

    @field_validator("topics", "search_intents", mode="before")
    @classmethod
    def normalize_optional_labels(cls, value: object) -> tuple[str, ...] | None:
        return _normalize_labels(value)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class SemanticOverrides(FrozenModel):
    schema_version: str = SEMANTIC_SCHEMA_VERSION
    revision: str = Field(min_length=1, max_length=100)
    pages: tuple[SemanticManualPage, ...]

    @field_validator("revision", mode="before")
    @classmethod
    def strip_revision(cls, value: str) -> str:
        return value.strip()


class SemanticPageResult(SemanticAnnotations):
    url: str
    input_sha256: str
    source: SemanticSource
    manual_fields: tuple[Literal["topics", "search_intents", "entities"], ...] = ()


class SemanticResult(FrozenModel):
    schema_version: str = SEMANTIC_SCHEMA_VERSION
    request_sha256: str
    response_sha256: str | None = None
    overrides_sha256: str | None = None
    override_revision: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    temperature: float | None = None
    generated_at: datetime | None = None
    provider_request_id: str | None = None
    static_scoring_affected: Literal[False] = False
    pages: tuple[SemanticPageResult, ...]


def _sha256(value: FrozenModel | dict[str, object]) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _page_payload(page: ExtractedPage, *, max_text_characters: int) -> SemanticPagePayload:
    text = page.main_text or page.body_text
    return SemanticPagePayload(
        url=page.url,
        source_sha256=page.source_sha256,
        normalized_content_sha256=page.normalized_content_sha256,
        language=page.language,
        title=page.title,
        description=page.description,
        headings=tuple(heading.text for heading in page.headings[:30]),
        main_text=text[:max_text_characters],
        main_text_truncated=len(text) > max_text_characters,
    )


def build_semantic_request(
    site: SiteContext,
    *,
    max_pages: int = 100,
    max_text_characters: int = 4_000,
) -> SemanticRequest:
    pages: list[SemanticRequestPage] = []
    for page in sorted(site.pages, key=lambda item: item.url)[:max_pages]:
        payload = _page_payload(page, max_text_characters=max_text_characters)
        pages.append(
            SemanticRequestPage(
                input_sha256=_sha256(payload),
                payload=payload,
            )
        )
    identity: dict[str, object] = {
        "schema_version": SEMANTIC_SCHEMA_VERSION,
        "prompt_contract_version": SEMANTIC_PROMPT_CONTRACT_VERSION,
        "instructions": SEMANTIC_PROMPT_INSTRUCTIONS,
        "generated_by_engine": ENGINE_VERSION,
        "max_pages": max_pages,
        "max_text_characters": max_text_characters,
        "pages": pages,
    }
    return SemanticRequest(
        **identity,
        request_sha256=_sha256(identity),
    )


def _load_site(analysis_directory: Path) -> SiteContext:
    context_path = analysis_directory / "site-context.json"
    if not context_path.is_file():
        raise ValueError("Missing required analysis file: site-context.json")
    return SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))


def export_semantic_request(
    analysis_directory: Path,
    *,
    output: Path | None = None,
    max_pages: int = 100,
    max_text_characters: int = 4_000,
) -> tuple[SemanticRequest, Path]:
    analysis_directory = analysis_directory.resolve()
    request = build_semantic_request(
        _load_site(analysis_directory),
        max_pages=max_pages,
        max_text_characters=max_text_characters,
    )
    destination = (
        output.resolve() if output is not None else analysis_directory / "semantic-request.json"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_json(destination, request)
    return request, destination


def _write_json(path: Path, value: FrozenModel) -> None:
    serialized = json.dumps(
        value.model_dump(mode="json", exclude_none=True),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    )
    path.write_text(f"{serialized}\n", encoding="utf-8", newline="\n")


def _load_model(path: Path, model: type[FrozenModel]) -> FrozenModel:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = model.model_validate(data)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"Invalid {path.name}: {exc}") from exc
    schema_version = getattr(value, "schema_version", None)
    if schema_version != SEMANTIC_SCHEMA_VERSION:
        raise ValueError(f"Unsupported semantic schema_version: {schema_version}")
    return value


def load_semantic_request(path: Path) -> SemanticRequest:
    request = SemanticRequest.model_validate(_load_model(path, SemanticRequest))
    identity: dict[str, object] = {
        "schema_version": request.schema_version,
        "prompt_contract_version": request.prompt_contract_version,
        "instructions": request.instructions,
        "generated_by_engine": request.generated_by_engine,
        "max_pages": request.max_pages,
        "max_text_characters": request.max_text_characters,
        "pages": request.pages,
    }
    if _sha256(identity) != request.request_sha256:
        raise ValueError("Semantic request_sha256 does not match its contents")
    for page in request.pages:
        if _sha256(page.payload) != page.input_sha256:
            raise ValueError(f"Semantic page input_sha256 does not match for {page.payload.url}")
    return request


def load_semantic_response(path: Path) -> SemanticResponse:
    return SemanticResponse.model_validate(_load_model(path, SemanticResponse))


def load_semantic_overrides(path: Path) -> SemanticOverrides:
    return SemanticOverrides.model_validate(_load_model(path, SemanticOverrides))


def _unique_by_url[UrlValue: _HasUrl](
    values: tuple[UrlValue, ...],
    *,
    label: str,
) -> dict[str, UrlValue]:
    result: dict[str, UrlValue] = {}
    for value in values:
        url = value.url
        if url in result:
            raise ValueError(f"Duplicate URL in {label}: {url}")
        result[url] = value
    return result


def apply_semantic_result(
    analysis_directory: Path,
    *,
    request_path: Path | None = None,
    response_path: Path | None = None,
    overrides_path: Path | None = None,
    output: Path | None = None,
) -> tuple[SemanticResult, Path]:
    analysis_directory = analysis_directory.resolve()
    request_path = (
        request_path.resolve()
        if request_path is not None
        else analysis_directory / "semantic-request.json"
    )
    if not request_path.is_file():
        raise ValueError("Missing semantic request; run semantic-export first")
    request = load_semantic_request(request_path)
    current_request = build_semantic_request(
        _load_site(analysis_directory),
        max_pages=request.max_pages,
        max_text_characters=request.max_text_characters,
    )
    if current_request.request_sha256 != request.request_sha256:
        raise ValueError("Semantic request is stale for the current analysis")

    requested_by_url = {page.payload.url: page for page in request.pages}
    if len(requested_by_url) != len(request.pages):
        raise ValueError("Semantic request contains duplicate page URLs")

    response = load_semantic_response(response_path.resolve()) if response_path else None
    response_by_url: dict[str, SemanticPageResponse] = {}
    if response is not None:
        if response.request_sha256 != request.request_sha256:
            raise ValueError("Semantic response request_sha256 does not match")
        response_by_url = {
            key: SemanticPageResponse.model_validate(value)
            for key, value in _unique_by_url(
                response.pages,
                label="semantic response",
            ).items()
        }
        for url, page_response in response_by_url.items():
            request_page = requested_by_url.get(url)
            if request_page is None:
                raise ValueError(f"Semantic response contains an unknown URL: {url}")
            if page_response.input_sha256 != request_page.input_sha256:
                raise ValueError(f"Semantic response input_sha256 does not match for {url}")

    overrides = load_semantic_overrides(overrides_path.resolve()) if overrides_path else None
    overrides_by_url: dict[str, SemanticManualPage] = {}
    if overrides is not None:
        overrides_by_url = {
            key: SemanticManualPage.model_validate(value)
            for key, value in _unique_by_url(
                overrides.pages,
                label="semantic overrides",
            ).items()
        }
        unknown = sorted(set(overrides_by_url) - set(requested_by_url))
        if unknown:
            raise ValueError(f"Semantic overrides contain an unknown URL: {unknown[0]}")

    result_pages: list[SemanticPageResult] = []
    for request_page in request.pages:
        url = request_page.payload.url
        ai = response_by_url.get(url)
        manual = overrides_by_url.get(url)
        manual_fields: list[Literal["topics", "search_intents", "entities"]] = []
        topics = ai.topics if ai is not None else ()
        search_intents = ai.search_intents if ai is not None else ()
        entities = ai.entities if ai is not None else ()
        if manual is not None:
            if manual.topics is not None:
                topics = manual.topics
                manual_fields.append("topics")
            if manual.search_intents is not None:
                search_intents = manual.search_intents
                manual_fields.append("search_intents")
            if manual.entities is not None:
                entities = manual.entities
                manual_fields.append("entities")
        if ai is not None and manual_fields:
            source = SemanticSource.AI_WITH_MANUAL
        elif ai is not None:
            source = SemanticSource.AI
        elif manual_fields:
            source = SemanticSource.MANUAL
        else:
            source = SemanticSource.FALLBACK
        result_pages.append(
            SemanticPageResult(
                url=url,
                input_sha256=request_page.input_sha256,
                source=source,
                manual_fields=tuple(manual_fields),
                topics=topics,
                search_intents=search_intents,
                entities=entities,
            )
        )

    result = SemanticResult(
        request_sha256=request.request_sha256,
        response_sha256=_sha256(response) if response is not None else None,
        overrides_sha256=_sha256(overrides) if overrides is not None else None,
        override_revision=overrides.revision if overrides is not None else None,
        provider=response.provider if response is not None else None,
        model=response.model if response is not None else None,
        prompt_version=response.prompt_version if response is not None else None,
        temperature=response.temperature if response is not None else None,
        generated_at=response.generated_at if response is not None else None,
        provider_request_id=response.provider_request_id if response is not None else None,
        pages=tuple(result_pages),
    )
    destination = (
        output.resolve() if output is not None else analysis_directory / "semantic-result.json"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_json(destination, result)
    return result, destination
