from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from lxml import etree, html
from pydantic import Field

from .config import ReportLocale
from .extractor import decode_html, extract_page, normalize_whitespace
from .models import (
    ExtractedPage,
    Finding,
    FindingStatus,
    FrozenModel,
    PageSnapshot,
    SiteContext,
    canonical_json_bytes,
)
from .storage import OutputStore
from .urls import UnsafeUrlError, is_in_scope, normalize_url, validate_public_url
from .version import ENGINE_VERSION, RULESET_VERSION

RENDER_SCHEMA_VERSION = "1.0"


class RenderOutcome(StrEnum):
    CAPTURED = "captured"
    UNKNOWN = "unknown"
    ERROR = "error"


class RenderUncertainty(StrEnum):
    CONSENT_WALL = "consent_wall"
    PENDING_LAZY_CONTENT = "pending_lazy_content"
    INFINITE_SCROLL = "infinite_scroll"
    REQUEST_BUDGET_EXCEEDED = "request_budget_exceeded"
    UNSAFE_SUBREQUEST_BLOCKED = "unsafe_subrequest_blocked"


class RenderSelectionReason(StrEnum):
    MAIN_CONTENT_MISSING = "main_content_missing"
    EXTRACTION_UNCERTAIN = "extraction_uncertain"
    TITLE_MISSING = "title_missing"
    H1_MISSING = "h1_missing"
    MAIN_CONTENT_SHORT = "main_content_short"
    STRUCTURED_DATA_BROKEN = "structured_data_broken"
    STRUCTURED_DATA_MISSING = "structured_data_missing"
    START_PAGE_BASELINE = "start_page_baseline"
    TEMPLATE_REPRESENTATIVE = "template_representative"


class DomVisibility(StrEnum):
    EQUIVALENT = "equivalent"
    RENDERED_MORE = "rendered_more"
    RENDERED_LESS = "rendered_less"
    CHANGED = "changed"
    UNKNOWN = "unknown"
    ERROR = "error"


class RenderedSnapshot(FrozenModel):
    requested_url: str
    final_url: str | None = None
    status_code: int | None = None
    outcome: RenderOutcome
    uncertainty_reasons: tuple[RenderUncertainty, ...] = ()
    body_sha256: str | None = None
    body_size: int | None = Field(default=None, ge=0)
    snapshot_path: str | None = None
    captured_at: datetime
    browser_name: str
    browser_version: str
    error_code: str | None = None
    error_message: str | None = None


class DomDifference(FrozenModel):
    url: str
    outcome: RenderOutcome
    visibility: DomVisibility
    uncertainty_reasons: tuple[RenderUncertainty, ...] = ()
    raw_source_sha256: str
    rendered_source_sha256: str | None = None
    raw_normalized_content_sha256: str
    rendered_normalized_content_sha256: str | None = None
    raw_main_text_characters: int
    rendered_main_text_characters: int | None = None
    main_text_delta_characters: int | None = None
    title_changed: bool | None = None
    headings_changed: bool | None = None
    added_links: tuple[str, ...] = ()
    removed_links: tuple[str, ...] = ()
    raw_structured_data_blocks: int
    rendered_structured_data_blocks: int | None = None
    structured_data_changed: bool | None = None
    error_code: str | None = None


class RenderManifest(FrozenModel):
    schema_version: str = RENDER_SCHEMA_VERSION
    engine_version: str = ENGINE_VERSION
    started_at: datetime
    completed_at: datetime
    source_analysis: str
    browser_name: str
    browser_version: str
    settings: dict[str, Any]
    requested_page_count: int
    captured_page_count: int
    unknown_page_count: int
    error_page_count: int
    source_snapshot_hashes: tuple[str, ...]
    rendered_snapshot_hashes: tuple[str, ...]


class RenderCandidate(FrozenModel):
    url: str
    priority: int = Field(ge=0)
    template_signature: str
    reasons: tuple[RenderSelectionReason, ...]
    triggering_finding_ids: tuple[str, ...] = ()


class RenderSelection(FrozenModel):
    schema_version: str = RENDER_SCHEMA_VERSION
    strategy: str = "static-findings-template-diversity-v1"
    requested_limit: int = Field(ge=1)
    total_candidate_count: int = Field(ge=0)
    selected: tuple[RenderCandidate, ...]


class RenderingUnavailableError(RuntimeError):
    pass


class RenderCaptureError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _CapturedDom(FrozenModel):
    requested_url: str
    final_url: str | None = None
    status_code: int | None = None
    body: bytes | None = None
    uncertainty_reasons: tuple[RenderUncertainty, ...] = ()
    error_code: str | None = None
    error_message: str | None = None


_CONSENT_TERMS = (
    "cookie",
    "consent",
    "privacy choices",
    "クッキー",
    "同意",
    "プライバシー設定",
)

_SELECTION_RULES: dict[str, tuple[int, RenderSelectionReason, frozenset[FindingStatus]]] = {
    "content.main_text": (
        100,
        RenderSelectionReason.MAIN_CONTENT_MISSING,
        frozenset({FindingStatus.FAIL, FindingStatus.UNKNOWN, FindingStatus.ERROR}),
    ),
    "extractor.warnings": (
        90,
        RenderSelectionReason.EXTRACTION_UNCERTAIN,
        frozenset({FindingStatus.UNKNOWN, FindingStatus.ERROR}),
    ),
    "metadata.title": (
        85,
        RenderSelectionReason.TITLE_MISSING,
        frozenset({FindingStatus.FAIL}),
    ),
    "structure.h1_present": (
        75,
        RenderSelectionReason.H1_MISSING,
        frozenset({FindingStatus.WARNING, FindingStatus.FAIL}),
    ),
    "content.main_text_depth": (
        70,
        RenderSelectionReason.MAIN_CONTENT_SHORT,
        frozenset({FindingStatus.WARNING}),
    ),
    "structured_data.parseable": (
        65,
        RenderSelectionReason.STRUCTURED_DATA_BROKEN,
        frozenset({FindingStatus.FAIL}),
    ),
    "structured_data.present": (
        60,
        RenderSelectionReason.STRUCTURED_DATA_MISSING,
        frozenset({FindingStatus.WARNING}),
    ),
}
_TEMPLATE_REPEAT_PENALTY = 15


def _text_size_band(length: int) -> str:
    if length == 0:
        return "empty"
    if length < 200:
        return "short"
    if length < 1_000:
        return "medium"
    return "long"


def _template_signature(page: ExtractedPage) -> str:
    facts = {
        "canonical_present": bool(page.canonical_urls),
        "description_present": bool(page.description),
        "heading_levels": [heading.level for heading in page.headings[:12]],
        "link_count_band": min(len(page.links) // 10, 9),
        "main_text_band": _text_size_band(len(page.main_text)),
        "page_type": page.page_type,
        "structured_syntaxes": sorted({block.syntax for block in page.structured_data}),
        "title_present": bool(page.title),
    }
    return hashlib.sha256(canonical_json_bytes(facts)).hexdigest()[:16]


def select_render_candidates(
    site: SiteContext,
    findings: Iterable[Finding],
    *,
    max_pages: int,
) -> RenderSelection:
    findings_by_url: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.url is not None:
            findings_by_url.setdefault(finding.url, []).append(finding)

    candidates: list[RenderCandidate] = []
    normalized_start = normalize_url(site.start_url)
    for page in sorted(site.pages, key=lambda item: item.url):
        matched: list[tuple[int, RenderSelectionReason, str]] = []
        for finding in findings_by_url.get(page.url, ()):
            selection_rule = _SELECTION_RULES.get(finding.rule_id)
            if selection_rule is None:
                continue
            priority, reason, statuses = selection_rule
            if finding.status in statuses:
                matched.append((priority, reason, finding.finding_id))
        if normalize_url(page.url) == normalized_start:
            matched.append((30, RenderSelectionReason.START_PAGE_BASELINE, ""))
        if not matched:
            matched.append((0, RenderSelectionReason.TEMPLATE_REPRESENTATIVE, ""))
        candidates.append(
            RenderCandidate(
                url=page.url,
                priority=max(item[0] for item in matched),
                template_signature=_template_signature(page),
                reasons=tuple(sorted({item[1] for item in matched}, key=lambda item: item.value)),
                triggering_finding_ids=tuple(sorted(item[2] for item in matched if item[2])),
            )
        )

    remaining = list(candidates)
    selected: list[RenderCandidate] = []
    selected_by_template: dict[str, int] = {}
    while remaining and len(selected) < max_pages:
        next_candidate = min(
            remaining,
            key=lambda item: (
                -(
                    item.priority
                    - _TEMPLATE_REPEAT_PENALTY
                    * selected_by_template.get(item.template_signature, 0)
                ),
                -item.priority,
                item.url,
            ),
        )
        remaining.remove(next_candidate)
        selected.append(next_candidate)
        selected_by_template[next_candidate.template_signature] = (
            selected_by_template.get(next_candidate.template_signature, 0) + 1
        )

    return RenderSelection(
        requested_limit=max_pages,
        total_candidate_count=len(candidates),
        selected=tuple(selected),
    )


def detect_render_uncertainty(body: bytes) -> tuple[RenderUncertainty, ...]:
    source, _warning = decode_html(body, "text/html; charset=utf-8")
    try:
        tree = html.fromstring(
            source,
            parser=html.HTMLParser(recover=True, no_network=True),
        )
    except (etree.ParserError, ValueError):
        return ()

    found: set[RenderUncertainty] = set()
    dialogs = tree.xpath("//*[@role='dialog' or translate(@aria-modal, 'TRUE', 'true')='true']")
    for dialog in dialogs:
        dialog_text = normalize_whitespace(dialog.text_content()).lower()
        if any(term in dialog_text for term in _CONSENT_TERMS):
            found.add(RenderUncertainty.CONSENT_WALL)
            break

    pending = tree.xpath(
        "//*[@aria-busy='true' or @data-loading='true' or "
        "contains(concat(' ', normalize-space(@class), ' '), ' skeleton ') or "
        "contains(concat(' ', normalize-space(@class), ' '), ' loading ')]"
    )
    if pending:
        found.add(RenderUncertainty.PENDING_LAZY_CONTENT)

    infinite = tree.xpath(
        "//*[@data-infinite-scroll or "
        "contains(concat(' ', normalize-space(@class), ' '), ' infinite-scroll ') or "
        "contains(concat(' ', normalize-space(@id), ' '), ' infinite-scroll ')]"
    )
    if infinite:
        found.add(RenderUncertainty.INFINITE_SCROLL)

    return tuple(sorted(found, key=lambda item: item.value))


def _structured_data_fingerprints(page: ExtractedPage) -> tuple[str, ...]:
    return tuple(
        sorted(
            hashlib.sha256(canonical_json_bytes(block)).hexdigest()
            for block in page.structured_data
        )
    )


def compare_rendered_page(
    *,
    raw_page: ExtractedPage,
    raw_snapshot: PageSnapshot,
    rendered_body: bytes | None,
    rendered_snapshot: RenderedSnapshot,
    start_url: str,
    include_subdomains: bool = False,
) -> tuple[ExtractedPage | None, DomDifference]:
    if rendered_body is None or rendered_snapshot.body_sha256 is None:
        visibility = (
            DomVisibility.ERROR
            if rendered_snapshot.outcome == RenderOutcome.ERROR
            else DomVisibility.UNKNOWN
        )
        return None, DomDifference(
            url=raw_page.url,
            outcome=rendered_snapshot.outcome,
            visibility=visibility,
            uncertainty_reasons=rendered_snapshot.uncertainty_reasons,
            raw_source_sha256=raw_page.source_sha256,
            raw_normalized_content_sha256=raw_page.normalized_content_sha256,
            raw_main_text_characters=len(raw_page.main_text),
            raw_structured_data_blocks=len(raw_page.structured_data),
            error_code=rendered_snapshot.error_code,
        )

    rendered_digest = hashlib.sha256(rendered_body).hexdigest()
    if rendered_digest != rendered_snapshot.body_sha256:
        raise ValueError("Rendered snapshot body hash does not match its record")
    rendered_headers = {
        **raw_snapshot.headers,
        "content-type": "text/html; charset=utf-8",
    }
    rendered_page_snapshot = PageSnapshot(
        requested_url=raw_snapshot.requested_url,
        final_url=rendered_snapshot.final_url or raw_snapshot.final_url,
        status_code=rendered_snapshot.status_code or raw_snapshot.status_code,
        headers=rendered_headers,
        redirect_history=raw_snapshot.redirect_history,
        body_sha256=rendered_snapshot.body_sha256,
        body_size=len(rendered_body),
        snapshot_path=rendered_snapshot.snapshot_path or "",
        fetched_at=rendered_snapshot.captured_at,
    )
    rendered_page = extract_page(
        rendered_page_snapshot,
        rendered_body,
        start_url=start_url,
        include_subdomains=include_subdomains,
    )
    raw_links = {link.url for link in raw_page.links}
    rendered_links = {link.url for link in rendered_page.links}
    raw_structured = _structured_data_fingerprints(raw_page)
    rendered_structured = _structured_data_fingerprints(rendered_page)
    title_changed = raw_page.title != rendered_page.title
    headings_changed = raw_page.headings != rendered_page.headings
    added_links = tuple(sorted(rendered_links - raw_links))
    removed_links = tuple(sorted(raw_links - rendered_links))
    structured_changed = raw_structured != rendered_structured
    content_changed = raw_page.normalized_content_sha256 != rendered_page.normalized_content_sha256
    if rendered_snapshot.outcome == RenderOutcome.UNKNOWN:
        visibility = DomVisibility.UNKNOWN
    elif not any(
        (
            content_changed,
            title_changed,
            headings_changed,
            added_links,
            removed_links,
            structured_changed,
        )
    ):
        visibility = DomVisibility.EQUIVALENT
    elif len(rendered_page.main_text) > len(raw_page.main_text):
        visibility = DomVisibility.RENDERED_MORE
    elif len(rendered_page.main_text) < len(raw_page.main_text):
        visibility = DomVisibility.RENDERED_LESS
    else:
        visibility = DomVisibility.CHANGED

    return rendered_page, DomDifference(
        url=raw_page.url,
        outcome=rendered_snapshot.outcome,
        visibility=visibility,
        uncertainty_reasons=rendered_snapshot.uncertainty_reasons,
        raw_source_sha256=raw_page.source_sha256,
        rendered_source_sha256=rendered_page.source_sha256,
        raw_normalized_content_sha256=raw_page.normalized_content_sha256,
        rendered_normalized_content_sha256=rendered_page.normalized_content_sha256,
        raw_main_text_characters=len(raw_page.main_text),
        rendered_main_text_characters=len(rendered_page.main_text),
        main_text_delta_characters=len(rendered_page.main_text) - len(raw_page.main_text),
        title_changed=title_changed,
        headings_changed=headings_changed,
        added_links=added_links,
        removed_links=removed_links,
        raw_structured_data_blocks=len(raw_page.structured_data),
        rendered_structured_data_blocks=len(rendered_page.structured_data),
        structured_data_changed=structured_changed,
    )


def _load_analysis(
    analysis_directory: Path,
) -> tuple[SiteContext, tuple[PageSnapshot, ...], tuple[Finding, ...]]:
    context_path = analysis_directory / "site-context.json"
    snapshots_path = analysis_directory / "snapshots.jsonl"
    findings_path = analysis_directory / "findings.json"
    for required in (context_path, snapshots_path, findings_path):
        if not required.exists():
            raise ValueError(f"Missing required analysis file: {required.name}")
    site = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = tuple(
        PageSnapshot.model_validate_json(line)
        for line in snapshots_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    findings = tuple(
        Finding.model_validate(item)
        for item in json.loads(findings_path.read_text(encoding="utf-8"))
    )
    return site, snapshots, findings


async def _capture_with_playwright(
    urls: Iterable[str],
    *,
    start_url: str,
    include_subdomains: bool,
    timeout_seconds: float,
    settle_milliseconds: int,
    max_requests: int,
    user_agent: str,
) -> tuple[tuple[_CapturedDom, ...], str, str]:
    try:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RenderingUnavailableError(
            'Playwright is not installed. Install "llmo-audit[render]" and run '
            '"python -m playwright install chromium".'
        ) from exc

    request_count = 0

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            browser_version = browser.version
            results: list[_CapturedDom] = []
            for url in urls:
                page_budget_exceeded = False
                page_unsafe_subrequest_blocked = False
                context = await browser.new_context(
                    user_agent=user_agent,
                    service_workers="block",
                )

                async def route_request(route: Any) -> None:
                    nonlocal request_count, page_budget_exceeded
                    nonlocal page_unsafe_subrequest_blocked
                    request_count += 1
                    if request_count > max_requests:
                        page_budget_exceeded = True
                        await route.abort("blockedbyclient")
                        return
                    request_url = route.request.url
                    try:
                        normalized = normalize_url(
                            request_url,
                            strip_tracking_parameters=False,
                        )
                        await asyncio.to_thread(validate_public_url, normalized)
                    except (UnsafeUrlError, ValueError):
                        page_unsafe_subrequest_blocked = True
                        await route.abort("blockedbyclient")
                        return
                    await route.continue_()

                await context.route("**/*", route_request)
                page = await context.new_page()
                try:
                    await asyncio.to_thread(validate_public_url, url)
                    response = await page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=timeout_seconds * 1_000,
                    )
                    if settle_milliseconds:
                        await page.wait_for_timeout(settle_milliseconds)
                    final_url = normalize_url(page.url)
                    await asyncio.to_thread(validate_public_url, final_url)
                    if not is_in_scope(
                        final_url,
                        start_url,
                        include_subdomains=include_subdomains,
                    ):
                        raise RenderCaptureError(
                            "out_of_scope_redirect",
                            f"Rendered navigation left the analysis scope: {final_url}",
                        )
                    body = (await page.content()).encode("utf-8")
                    reasons = set(detect_render_uncertainty(body))
                    if page_budget_exceeded:
                        reasons.add(RenderUncertainty.REQUEST_BUDGET_EXCEEDED)
                    if page_unsafe_subrequest_blocked:
                        reasons.add(RenderUncertainty.UNSAFE_SUBREQUEST_BLOCKED)
                    results.append(
                        _CapturedDom(
                            requested_url=url,
                            final_url=final_url,
                            status_code=response.status if response is not None else None,
                            body=body,
                            uncertainty_reasons=tuple(sorted(reasons, key=lambda item: item.value)),
                        )
                    )
                except PlaywrightTimeoutError as exc:
                    results.append(
                        _CapturedDom(
                            requested_url=url,
                            error_code="navigation_timeout",
                            error_message=str(exc),
                        )
                    )
                except (PlaywrightError, RenderCaptureError, UnsafeUrlError, ValueError) as exc:
                    code = getattr(exc, "code", "browser_error")
                    results.append(
                        _CapturedDom(
                            requested_url=url,
                            error_code=code,
                            error_message=str(exc),
                        )
                    )
                finally:
                    await page.close()
                    await context.close()
            await browser.close()
            return tuple(results), "chromium", browser_version
    except RenderingUnavailableError:
        raise
    except PlaywrightError as exc:
        raise RenderingUnavailableError(
            'Chromium could not be started. Run "python -m playwright install chromium" and retry.'
        ) from exc


async def render_analysis(
    analysis_directory: Path,
    *,
    max_pages: int,
    timeout_seconds: float,
    settle_milliseconds: int,
    max_requests: int,
    max_dom_bytes: int,
    include_subdomains: bool = False,
    locale: ReportLocale | str = ReportLocale.JA,
    user_agent: str = "LLMOAuditRenderer/0.4 (+https://example.invalid/llmo-audit)",
) -> tuple[RenderManifest, tuple[DomDifference, ...]]:
    analysis_directory = analysis_directory.resolve()
    site, snapshots, findings = _load_analysis(analysis_directory)
    snapshots_by_url = {snapshot.final_url: snapshot for snapshot in snapshots}
    renderable_pages = tuple(page for page in site.pages if page.url in snapshots_by_url)
    renderable_site = site.model_copy(update={"pages": renderable_pages})
    selection = select_render_candidates(
        renderable_site,
        findings,
        max_pages=max_pages,
    )
    pages_by_url = {page.url: page for page in renderable_pages}
    pages = tuple(
        pages_by_url[candidate.url]
        for candidate in selection.selected
        if candidate.url in pages_by_url
    )
    if not pages:
        raise ValueError("The analysis contains no renderable page snapshots")

    started_at = datetime.now(UTC)
    captures, browser_name, browser_version = await _capture_with_playwright(
        (page.url for page in pages),
        start_url=site.start_url,
        include_subdomains=include_subdomains,
        timeout_seconds=timeout_seconds,
        settle_milliseconds=settle_milliseconds,
        max_requests=max_requests,
        user_agent=user_agent,
    )
    capture_by_url = {capture.requested_url: capture for capture in captures}
    store = OutputStore(analysis_directory)
    store.write_json("render-selection.json", selection)
    records: list[RenderedSnapshot] = []
    rendered_pages: list[ExtractedPage] = []
    differences: list[DomDifference] = []

    for raw_page in pages:
        capture = capture_by_url[raw_page.url]
        captured_at = datetime.now(UTC)
        body = capture.body
        error_code = capture.error_code
        error_message = capture.error_message
        if body is not None and len(body) > max_dom_bytes:
            error_code = "rendered_dom_too_large"
            error_message = f"Rendered DOM exceeded the {max_dom_bytes}-byte configured limit"
            body = None

        if body is None:
            record = RenderedSnapshot(
                requested_url=raw_page.url,
                final_url=capture.final_url,
                status_code=capture.status_code,
                outcome=RenderOutcome.ERROR,
                captured_at=captured_at,
                browser_name=browser_name,
                browser_version=browser_version,
                error_code=error_code or "browser_error",
                error_message=error_message or "Rendered DOM was not captured",
            )
        else:
            digest, snapshot_path = store.save_rendered_snapshot(body)
            outcome = (
                RenderOutcome.UNKNOWN if capture.uncertainty_reasons else RenderOutcome.CAPTURED
            )
            record = RenderedSnapshot(
                requested_url=raw_page.url,
                final_url=capture.final_url,
                status_code=capture.status_code,
                outcome=outcome,
                uncertainty_reasons=capture.uncertainty_reasons,
                body_sha256=digest,
                body_size=len(body),
                snapshot_path=snapshot_path,
                captured_at=captured_at,
                browser_name=browser_name,
                browser_version=browser_version,
            )
        records.append(record)
        rendered_page, difference = compare_rendered_page(
            raw_page=raw_page,
            raw_snapshot=snapshots_by_url[raw_page.url],
            rendered_body=body,
            rendered_snapshot=record,
            start_url=site.start_url,
            include_subdomains=include_subdomains,
        )
        if rendered_page is not None:
            rendered_pages.append(rendered_page)
        differences.append(difference)

    ordered_records = tuple(sorted(records, key=lambda item: item.requested_url))
    ordered_pages = tuple(sorted(rendered_pages, key=lambda item: item.url))
    ordered_differences = tuple(sorted(differences, key=lambda item: item.url))
    store.write_jsonl("rendered-snapshots.jsonl", ordered_records)
    store.write_jsonl("rendered-pages.jsonl", ordered_pages)
    store.write_json("render-differences.json", list(ordered_differences))
    manifest = RenderManifest(
        started_at=started_at,
        completed_at=datetime.now(UTC),
        source_analysis=str(analysis_directory),
        browser_name=browser_name,
        browser_version=browser_version,
        settings={
            "include_subdomains": include_subdomains,
            "max_dom_bytes": max_dom_bytes,
            "max_pages": max_pages,
            "max_requests": max_requests,
            "report_locale": ReportLocale(locale).value,
            "settle_milliseconds": settle_milliseconds,
            "timeout_seconds": timeout_seconds,
            "user_agent": user_agent,
        },
        requested_page_count=len(pages),
        captured_page_count=sum(
            record.outcome == RenderOutcome.CAPTURED for record in ordered_records
        ),
        unknown_page_count=sum(
            record.outcome == RenderOutcome.UNKNOWN for record in ordered_records
        ),
        error_page_count=sum(record.outcome == RenderOutcome.ERROR for record in ordered_records),
        source_snapshot_hashes=tuple(
            sorted(snapshots_by_url[page.url].body_sha256 for page in pages)
        ),
        rendered_snapshot_hashes=tuple(
            sorted(
                record.body_sha256 for record in ordered_records if record.body_sha256 is not None
            )
        ),
    )
    store.write_json("render-manifest.json", manifest)
    from .render_reporting import (
        render_dom_engineer_report,
        render_dom_stakeholder_report,
    )

    report_arguments = {
        "start_url": site.start_url,
        "selection": selection,
        "differences": ordered_differences,
        "browser_name": browser_name,
        "browser_version": browser_version,
        "engine_version": ENGINE_VERSION,
        "ruleset_version": RULESET_VERSION,
        "locale": locale,
    }
    store.write_text(
        "report-render-engineer.html",
        render_dom_engineer_report(**report_arguments),
    )
    store.write_text(
        "report-render-sales.html",
        render_dom_stakeholder_report(**report_arguments),
    )
    return manifest, ordered_differences
