from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from protego import Protego

from .config import AuditConfig
from .models import (
    Category,
    Evidence,
    ExtractedPage,
    Finding,
    FindingStatus,
    Remediation,
    Severity,
    SiteContext,
    stable_finding_id,
)
from .urls import is_html_content_type


@dataclass(frozen=True)
class RuleOutcome:
    status: FindingStatus
    evidence: tuple[Evidence, ...] = ()
    message: str | None = None
    severity: Severity | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class PageRule:
    rule_id: str
    version: str
    category: Category
    severity: Severity
    weight: float
    message: str
    technical_impact: str
    business_impact: str
    remediation: Remediation | None
    evaluator: Callable[[ExtractedPage, SiteContext, AuditConfig], RuleOutcome]

    def evaluate(
        self,
        page: ExtractedPage,
        site: SiteContext,
        config: AuditConfig,
    ) -> Finding:
        try:
            outcome = self.evaluator(page, site, config)
        except Exception as exc:
            outcome = RuleOutcome(
                status=FindingStatus.ERROR,
                severity=Severity.HIGH,
                message=f"Rule evaluation failed: {type(exc).__name__}",
                evidence=(Evidence(source="rule_engine", actual=str(exc)),),
                confidence=0,
            )
        severity = (
            Severity.INFO
            if outcome.status in {FindingStatus.PASS, FindingStatus.NOT_APPLICABLE}
            else outcome.severity or self.severity
        )
        message = outcome.message or self.message
        if outcome.message is None and outcome.status == FindingStatus.PASS:
            message = f"Passed: {self.rule_id}"
        elif outcome.message is None and outcome.status == FindingStatus.NOT_APPLICABLE:
            message = f"Not applicable: {self.rule_id}"
        finding_id = stable_finding_id(
            rule_id=self.rule_id,
            url=page.url,
            status=outcome.status,
            evidence=outcome.evidence,
        )
        return Finding(
            finding_id=finding_id,
            rule_id=self.rule_id,
            rule_version=self.version,
            category=self.category,
            status=outcome.status,
            severity=severity,
            weight=self.weight,
            url=page.url,
            message=message,
            technical_impact=self.technical_impact,
            business_impact=self.business_impact,
            evidence=outcome.evidence,
            remediation=self.remediation,
            confidence=outcome.confidence,
        )


def _pass(source: str, actual: Any) -> RuleOutcome:
    return RuleOutcome(
        status=FindingStatus.PASS,
        evidence=(Evidence(source=source, actual=actual),),
    )


def _status(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    evidence = (Evidence(source="http", actual=page.status_code, expected="200-299"),)
    if 200 <= page.status_code < 300:
        return RuleOutcome(FindingStatus.PASS, evidence)
    if 300 <= page.status_code < 400:
        return RuleOutcome(FindingStatus.WARNING, evidence, severity=Severity.MEDIUM)
    return RuleOutcome(FindingStatus.FAIL, evidence, severity=Severity.HIGH)


def _redirect_chain(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    count = len(page.redirect_history)
    evidence = (
        Evidence(
            source="http.redirect_history",
            actual=count,
            expected="0 or 1",
            note=" -> ".join(hop.url for hop in page.redirect_history) or None,
        ),
    )
    if count <= 1:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _content_type(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    content_type = page.headers.get("content-type")
    evidence = (Evidence(source="http.content-type", actual=content_type, expected="text/html"),)
    if not content_type:
        return RuleOutcome(
            FindingStatus.UNKNOWN,
            evidence,
            message="Content-Type header is missing",
            severity=Severity.LOW,
            confidence=0.5,
        )
    if is_html_content_type(content_type):
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.FAIL, evidence)


def _noindex(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    blocking = sorted(set(page.robots_directives) & {"noindex", "none"})
    evidence = (
        Evidence(
            source="robots_directives",
            actual=list(page.robots_directives),
            expected="no noindex or none directive",
        ),
    )
    if blocking:
        return RuleOutcome(FindingStatus.FAIL, evidence)
    return RuleOutcome(FindingStatus.PASS, evidence)


def _canonical_present(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    evidence = (
        Evidence(
            source="html.link[rel=canonical]",
            actual=list(page.canonical_urls),
            expected="one canonical URL",
            selector="link[rel=canonical]",
        ),
    )
    if page.canonical_urls:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _canonical_single(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    evidence = (
        Evidence(
            source="html.link[rel=canonical]",
            actual=list(page.canonical_urls),
            expected="exactly one canonical URL",
        ),
    )
    if not page.canonical_urls:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE, evidence)
    if len(page.canonical_urls) == 1:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.FAIL, evidence)


def _canonical_scope(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    evidence = (
        Evidence(
            source="html.link[rel=canonical]",
            actual=list(page.canonical_urls),
            expected=f"same host as {urlsplit(page.url).hostname}",
        ),
    )
    if not page.canonical_urls:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE, evidence)
    page_host = (urlsplit(page.url).hostname or "").lower()
    if all((urlsplit(url).hostname or "").lower() == page_host for url in page.canonical_urls):
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _language(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    if page.language:
        return _pass("html.lang", page.language)
    return RuleOutcome(
        FindingStatus.WARNING,
        (Evidence(source="html.lang", actual=None, expected="BCP 47 language tag"),),
    )


def _title(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    evidence = (Evidence(source="html.title", actual=page.title, expected="non-empty title"),)
    if page.title:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.FAIL, evidence)


def _title_length(
    page: ExtractedPage,
    _site: SiteContext,
    config: AuditConfig,
) -> RuleOutcome:
    if not page.title:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    length = len(page.title)
    evidence = (
        Evidence(
            source="html.title",
            actual=length,
            expected=f"{config.title_min_characters}-{config.title_max_characters} characters",
        ),
    )
    if config.title_min_characters <= length <= config.title_max_characters:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence, confidence=0.8)


def _description(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    evidence = (
        Evidence(
            source="html.meta[name=description]",
            actual=page.description,
            expected="non-empty description",
        ),
    )
    if page.description:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _description_length(
    page: ExtractedPage,
    _site: SiteContext,
    config: AuditConfig,
) -> RuleOutcome:
    if not page.description:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    length = len(page.description)
    evidence = (
        Evidence(
            source="html.meta[name=description]",
            actual=length,
            expected=f"at most {config.description_max_characters} characters",
        ),
    )
    if length <= config.description_max_characters:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence, confidence=0.8)


def _h1_present(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    evidence = (
        Evidence(
            source="html.h1",
            actual=[heading.text for heading in page.h1s],
            expected="at least one H1",
        ),
    )
    if page.h1s:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _h1_single(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    if not page.h1s:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    evidence = (
        Evidence(
            source="html.h1",
            actual=[heading.text for heading in page.h1s],
            expected="one primary H1",
        ),
    )
    if len(page.h1s) == 1:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence, confidence=0.8)


def _main_text(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    length = len(page.main_text)
    evidence = (
        Evidence(source="extracted.main_text", actual=length, expected="more than 0 characters"),
    )
    if length:
        return RuleOutcome(FindingStatus.PASS, evidence)
    if page.body_text:
        return RuleOutcome(
            FindingStatus.UNKNOWN,
            evidence,
            message="Body text exists, but main content could not be isolated",
            severity=Severity.MEDIUM,
            confidence=0.5,
        )
    return RuleOutcome(FindingStatus.FAIL, evidence)


def _main_text_depth(
    page: ExtractedPage,
    _site: SiteContext,
    config: AuditConfig,
) -> RuleOutcome:
    if not page.main_text:
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    length = len(page.main_text)
    evidence = (
        Evidence(
            source="extracted.main_text",
            actual=length,
            expected=f"at least {config.min_main_text_characters} characters",
            note="Heuristic only; short pages can still be appropriate.",
        ),
    )
    if length >= config.min_main_text_characters:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence, confidence=0.6)


def _extraction_warnings(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    evidence = (
        Evidence(
            source="extractor",
            actual=list(page.extraction_warnings),
            expected="no extraction warnings",
        ),
    )
    if not page.extraction_warnings:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(
        FindingStatus.UNKNOWN,
        evidence,
        severity=Severity.LOW,
        confidence=0.5,
    )


def _structured_parse(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    errors = [
        {"syntax": block.syntax, "error": block.parse_error}
        for block in page.structured_data
        if block.parse_error
    ]
    evidence = (
        Evidence(
            source="embedded_structured_data",
            actual=errors,
            expected="parseable structured data",
        ),
    )
    if errors:
        return RuleOutcome(FindingStatus.FAIL, evidence)
    return RuleOutcome(FindingStatus.PASS, evidence)


def _structured_present(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    valid = [block.syntax for block in page.structured_data if block.data is not None]
    evidence = (
        Evidence(
            source="embedded_structured_data",
            actual=valid,
            expected="at least one structured metadata block",
        ),
    )
    if valid:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence, confidence=0.7)


def _is_article(page: ExtractedPage) -> bool:
    page_type = (page.page_type or "").lower()
    return "article" in page_type or "newsarticle" in page_type or "blogposting" in page_type


def _author(page: ExtractedPage, _site: SiteContext, _config: AuditConfig) -> RuleOutcome:
    if not _is_article(page):
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    evidence = (Evidence(source="page.author", actual=page.author, expected="identified author"),)
    if page.author:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def _published_date(
    page: ExtractedPage,
    _site: SiteContext,
    _config: AuditConfig,
) -> RuleOutcome:
    if not _is_article(page):
        return RuleOutcome(FindingStatus.NOT_APPLICABLE)
    evidence = (
        Evidence(
            source="page.published_at",
            actual=page.published_at,
            expected="machine-readable publication date",
        ),
    )
    if page.published_at:
        return RuleOutcome(FindingStatus.PASS, evidence)
    return RuleOutcome(FindingStatus.WARNING, evidence)


def page_rules() -> tuple[PageRule, ...]:
    engineer_low = Remediation(
        summary="Update the affected page template or response metadata.",
        owner="engineer",
        effort="low",
    )
    content_low = Remediation(
        summary="Add or revise the affected page content.",
        owner="content",
        effort="low",
    )
    return (
        PageRule(
            "http.status",
            "1.0",
            Category.CRAWLABILITY,
            Severity.HIGH,
            3,
            "The page does not return a successful final HTTP status",
            "Crawlers may be unable to retrieve the intended document.",
            "Unavailable pages cannot reliably participate in search or AI answers.",
            Remediation(
                summary="Return a stable 2xx response for the canonical page.",
                owner="engineer",
                effort="medium",
            ),
            _status,
        ),
        PageRule(
            "http.redirect_chain",
            "1.0",
            Category.CRAWLABILITY,
            Severity.MEDIUM,
            1,
            "The page uses a long redirect chain",
            "Multiple redirects add latency and can obscure the final canonical URL.",
            "Discovery and referral traffic may be slower or less reliable.",
            Remediation(
                summary="Redirect directly to the final URL.",
                owner="engineer",
                effort="low",
            ),
            _redirect_chain,
        ),
        PageRule(
            "http.content_type",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.HIGH,
            2,
            "The response is not identified as HTML",
            "HTML extraction cannot be applied reliably to the response.",
            "AI and search systems may interpret or skip the resource incorrectly.",
            engineer_low,
            _content_type,
        ),
        PageRule(
            "index.noindex",
            "1.0",
            Category.INDEXABILITY,
            Severity.CRITICAL,
            5,
            "The page declares noindex",
            "The page explicitly requests exclusion from search indexing.",
            "The page is unlikely to appear as a searchable or cited result.",
            Remediation(
                summary="Remove noindex only if the page is intended to be public.",
                owner="engineer",
                effort="low",
            ),
            _noindex,
        ),
        PageRule(
            "canonical.present",
            "1.0",
            Category.INDEXABILITY,
            Severity.MEDIUM,
            1,
            "The page has no canonical URL",
            "The preferred URL is not explicitly declared.",
            "Signals may be split across duplicate or parameterized URLs.",
            engineer_low,
            _canonical_present,
        ),
        PageRule(
            "canonical.single",
            "1.0",
            Category.INDEXABILITY,
            Severity.HIGH,
            2,
            "The page declares multiple canonical URLs",
            "Conflicting canonical declarations make the preferred URL ambiguous.",
            "Search and AI systems may select an unintended version of the page.",
            engineer_low,
            _canonical_single,
        ),
        PageRule(
            "canonical.same_host",
            "1.0",
            Category.INDEXABILITY,
            Severity.MEDIUM,
            1,
            "The canonical URL points to another host",
            "Authority is being assigned to a URL on another host.",
            "The audited domain may not receive visibility credit for this content.",
            engineer_low,
            _canonical_scope,
        ),
        PageRule(
            "metadata.language",
            "1.0",
            Category.METADATA,
            Severity.LOW,
            1,
            "The document language is not declared",
            "Automated systems must infer the language from content.",
            "Language and regional targeting may be less precise.",
            Remediation(
                summary="Set a valid lang attribute on the html element.",
                owner="engineer",
                effort="low",
            ),
            _language,
        ),
        PageRule(
            "metadata.title",
            "1.0",
            Category.METADATA,
            Severity.HIGH,
            3,
            "The page title is missing",
            "The document has no concise machine-readable title.",
            "The page may be difficult to identify and cite clearly.",
            content_low,
            _title,
        ),
        PageRule(
            "metadata.title_length",
            "1.0",
            Category.METADATA,
            Severity.LOW,
            0.5,
            "The title length is outside the configured guidance",
            "The title may be too short to disambiguate or too long to present cleanly.",
            "Users and automated systems may receive a less clear page label.",
            content_low,
            _title_length,
        ),
        PageRule(
            "metadata.description",
            "1.0",
            Category.METADATA,
            Severity.MEDIUM,
            1,
            "The meta description is missing",
            "No concise page summary is provided in metadata.",
            "Search snippets and automated summaries have less explicit context.",
            content_low,
            _description,
        ),
        PageRule(
            "metadata.description_length",
            "1.0",
            Category.METADATA,
            Severity.LOW,
            0.5,
            "The meta description is unusually long",
            "The description may be truncated or difficult to reuse.",
            "The page summary may be presented inconsistently.",
            content_low,
            _description_length,
        ),
        PageRule(
            "structure.h1_present",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.MEDIUM,
            1,
            "The page has no H1 heading",
            "The primary visible topic is not marked with a top-level heading.",
            "The page topic may be harder to identify and summarize.",
            content_low,
            _h1_present,
        ),
        PageRule(
            "structure.h1_single",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.LOW,
            0.5,
            "The page has multiple H1 headings",
            "Multiple primary headings can make the page hierarchy ambiguous.",
            "Automated summaries may identify the page topic less consistently.",
            content_low,
            _h1_single,
        ),
        PageRule(
            "content.main_text",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.HIGH,
            4,
            "Main content could not be extracted",
            "The analyzer could not isolate meaningful primary text.",
            "Search and AI systems may have too little reusable textual content.",
            Remediation(
                summary="Expose the primary content as semantic HTML in the initial response.",
                owner="engineer",
                effort="medium",
            ),
            _main_text,
        ),
        PageRule(
            "content.main_text_depth",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.LOW,
            0.5,
            "The extracted main text is short",
            "The page contains little extractable primary text under the configured heuristic.",
            "The page may not answer detailed questions without additional context.",
            content_low,
            _main_text_depth,
        ),
        PageRule(
            "extractor.warnings",
            "1.0",
            Category.EXTRACTABILITY,
            Severity.LOW,
            0,
            "Some page data could not be extracted confidently",
            "Part of the extraction pipeline produced an uncertain result.",
            "Reported metrics for this page may have reduced confidence.",
            None,
            _extraction_warnings,
        ),
        PageRule(
            "structured_data.parseable",
            "1.0",
            Category.STRUCTURED_DATA,
            Severity.HIGH,
            3,
            "Embedded structured data contains parsing errors",
            "At least one machine-readable metadata block is malformed.",
            "Automated systems may ignore or misread the structured information.",
            Remediation(
                summary="Correct the malformed structured-data block.",
                owner="engineer",
                effort="low",
            ),
            _structured_parse,
        ),
        PageRule(
            "structured_data.present",
            "1.0",
            Category.STRUCTURED_DATA,
            Severity.LOW,
            1,
            "No structured metadata was detected",
            "The page provides no JSON-LD, Microdata, RDFa, or Open Graph block.",
            "Automated systems must derive all facts from unstructured text.",
            Remediation(
                summary=(
                    "Add structured data only where it accurately represents visible content."
                ),
                owner="mixed",
                effort="medium",
            ),
            _structured_present,
        ),
        PageRule(
            "authority.article_author",
            "1.0",
            Category.AUTHORITY,
            Severity.MEDIUM,
            2,
            "The article author is not identifiable",
            "The article does not expose clear authorship metadata.",
            "Readers and AI systems have less provenance for the content.",
            Remediation(
                summary="Identify the responsible author or organization.",
                owner="content",
                effort="low",
            ),
            _author,
        ),
        PageRule(
            "authority.article_date",
            "1.0",
            Category.AUTHORITY,
            Severity.MEDIUM,
            2,
            "The article publication date is not identifiable",
            "The article does not expose a machine-readable publication date.",
            "Freshness and temporal relevance are harder to assess.",
            Remediation(
                summary=("Expose an accurate publication date in visible and structured content."),
                owner="content",
                effort="low",
            ),
            _published_date,
        ),
    )


def _site_finding(
    *,
    rule_id: str,
    category: Category,
    status: FindingStatus,
    severity: Severity,
    weight: float,
    url: str | None,
    message: str,
    technical_impact: str,
    business_impact: str,
    evidence: tuple[Evidence, ...],
    remediation: Remediation | None,
    confidence: float = 1.0,
) -> Finding:
    return Finding(
        finding_id=stable_finding_id(
            rule_id=rule_id,
            url=url,
            status=status,
            evidence=evidence,
        ),
        rule_id=rule_id,
        rule_version="1.0",
        category=category,
        status=status,
        severity=Severity.INFO if status == FindingStatus.PASS else severity,
        weight=weight,
        url=url,
        message=message,
        technical_impact=technical_impact,
        business_impact=business_impact,
        evidence=evidence,
        remediation=remediation,
        confidence=confidence,
    )


def _robots_findings(site: SiteContext) -> list[Finding]:
    findings: list[Finding] = []
    if site.robots_text is None:
        evidence = (
            Evidence(
                source=site.robots_url or "robots.txt",
                actual=None,
                expected="readable robots.txt",
            ),
        )
        findings.append(
            _site_finding(
                rule_id="robots.available",
                category=Category.CRAWLABILITY,
                status=FindingStatus.UNKNOWN,
                severity=Severity.LOW,
                weight=0,
                url=None,
                message="robots.txt could not be evaluated",
                technical_impact="Crawler-specific access rules could not be confirmed.",
                business_impact="AI crawler availability remains unknown.",
                evidence=evidence,
                remediation=None,
                confidence=0,
            )
        )
        return findings

    robots = Protego.parse(site.robots_text)
    for page in site.pages:
        for agent, rule_id, severity, business_impact in (
            (
                "OAI-SearchBot",
                "robots.oai_searchbot",
                Severity.CRITICAL,
                "The page may not be eligible for content inclusion in ChatGPT search summaries.",
            ),
            (
                "Googlebot",
                "robots.googlebot",
                Severity.CRITICAL,
                "The page may not be crawled for Google Search and its AI search features.",
            ),
        ):
            allowed = robots.can_fetch(page.url, agent)
            evidence = (
                Evidence(
                    source=site.robots_url or "robots.txt",
                    actual={"user_agent": agent, "allowed": allowed},
                    expected={"allowed": True},
                ),
            )
            findings.append(
                _site_finding(
                    rule_id=rule_id,
                    category=Category.CRAWLABILITY,
                    status=FindingStatus.PASS if allowed else FindingStatus.FAIL,
                    severity=severity,
                    weight=5,
                    url=page.url,
                    message=(
                        f"{agent} is allowed" if allowed else f"{agent} is blocked by robots.txt"
                    ),
                    technical_impact=(
                        f"robots.txt {'allows' if allowed else 'blocks'} {agent} for this URL."
                    ),
                    business_impact=business_impact,
                    evidence=evidence,
                    remediation=(
                        None
                        if allowed
                        else Remediation(
                            summary=f"Review the robots.txt rule affecting {agent}.",
                            owner="engineer",
                            effort="low",
                        )
                    ),
                )
            )
    return findings


def _sitemap_findings(site: SiteContext) -> list[Finding]:
    sitemap_set = set(site.sitemap_urls)
    findings: list[Finding] = []
    for page in site.pages:
        if not sitemap_set:
            status = FindingStatus.UNKNOWN
            confidence = 0
        else:
            status = FindingStatus.PASS if page.url in sitemap_set else FindingStatus.WARNING
            confidence = 1.0
        evidence = (
            Evidence(
                source="sitemap",
                actual=page.url in sitemap_set if sitemap_set else None,
                expected=True,
            ),
        )
        findings.append(
            _site_finding(
                rule_id="sitemap.membership",
                category=Category.CRAWLABILITY,
                status=status,
                severity=Severity.MEDIUM,
                weight=1,
                url=page.url,
                message=(
                    "The page appears in a discovered sitemap"
                    if status == FindingStatus.PASS
                    else "The page was not found in a discovered sitemap"
                ),
                technical_impact="Sitemaps help crawlers discover canonical site URLs.",
                business_impact="Unlisted pages may be discovered or refreshed less consistently.",
                evidence=evidence,
                remediation=(
                    None
                    if status == FindingStatus.PASS
                    else Remediation(
                        summary="Add the canonical URL to the appropriate XML sitemap.",
                        owner="engineer",
                        effort="low",
                    )
                ),
                confidence=confidence,
            )
        )
    return findings


def _duplicate_findings(site: SiteContext) -> list[Finding]:
    findings: list[Finding] = []
    specifications = (
        (
            "consistency.duplicate_title",
            lambda page: page.title,
            "title",
            "Multiple pages use the same title",
        ),
        (
            "consistency.duplicate_description",
            lambda page: page.description,
            "description",
            "Multiple pages use the same meta description",
        ),
        (
            "consistency.duplicate_content",
            lambda page: page.normalized_content_sha256 if page.main_text else None,
            "normalized content hash",
            "Multiple URLs contain the same extracted main content",
        ),
    )
    for rule_id, value_getter, label, message in specifications:
        grouped: defaultdict[str, list[str]] = defaultdict(list)
        for page in site.pages:
            value = value_getter(page)
            if value:
                grouped[str(value)].append(page.url)
        for page in site.pages:
            value = value_getter(page)
            peers = sorted(grouped.get(str(value), [])) if value else []
            if not value:
                status = FindingStatus.NOT_APPLICABLE
                finding_message = f"Not applicable: {rule_id}"
            elif len(peers) > 1:
                status = FindingStatus.WARNING
                finding_message = message
            else:
                status = FindingStatus.PASS
                finding_message = f"The page has a unique {label}"
            evidence = (
                Evidence(
                    source=f"site.{label}",
                    actual={"value": value, "urls": peers},
                    expected="unique value for pages with distinct intent",
                ),
            )
            findings.append(
                _site_finding(
                    rule_id=rule_id,
                    category=Category.CONSISTENCY,
                    status=status,
                    severity=Severity.MEDIUM,
                    weight=2,
                    url=page.url,
                    message=finding_message,
                    technical_impact="Duplicate signals make the representative URL ambiguous.",
                    business_impact="Search and AI systems may select an unintended page.",
                    evidence=evidence,
                    remediation=(
                        Remediation(
                            summary=(
                                "Differentiate, consolidate, or canonicalize pages "
                                "according to intent."
                            ),
                            owner="mixed",
                            effort="medium",
                        )
                        if status == FindingStatus.WARNING
                        else None
                    ),
                )
            )
    return findings


def _link_findings(site: SiteContext) -> list[Finding]:
    findings: list[Finding] = []
    status_by_url = {page.url: page.status_code for page in site.pages}
    incoming: Counter[str] = Counter()
    broken_by_source: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in site.pages:
        for link in page.internal_links:
            incoming[link.url] += 1
            linked_status = status_by_url.get(link.url)
            if linked_status is None or linked_status < 400:
                continue
            broken_by_source[page.url].append({"target": link.url, "status": linked_status})

    for page in site.pages:
        broken = sorted(
            broken_by_source[page.url],
            key=lambda item: (str(item["target"]), int(item["status"])),
        )
        status = FindingStatus.FAIL if broken else FindingStatus.PASS
        evidence = (
            Evidence(
                source="site.internal_link",
                actual=broken,
                expected="no internal target with status 400 or higher",
            ),
        )
        findings.append(
            _site_finding(
                rule_id="links.broken_internal",
                category=Category.LINKS,
                status=status,
                severity=Severity.HIGH,
                weight=3,
                url=page.url,
                message=(
                    "The page links to a broken internal URL"
                    if broken
                    else "No known broken internal links were found"
                ),
                technical_impact="An internal link resolves to an error response.",
                business_impact="Users and crawlers cannot follow the intended content path.",
                evidence=evidence,
                remediation=(
                    Remediation(
                        summary="Update or remove the broken internal link.",
                        owner="engineer",
                        effort="low",
                    )
                    if broken
                    else None
                ),
            )
        )

    for page in site.pages:
        evidence = (
            Evidence(
                source="site.internal_link_graph",
                actual=incoming[page.url],
                expected="at least one incoming internal link",
            ),
        )
        if page.url == site.start_url:
            status = FindingStatus.NOT_APPLICABLE
        else:
            status = FindingStatus.PASS if incoming[page.url] else FindingStatus.WARNING
        findings.append(
            _site_finding(
                rule_id="links.incoming",
                category=Category.LINKS,
                status=status,
                severity=Severity.MEDIUM,
                weight=2,
                url=page.url,
                message=(
                    "Not applicable: links.incoming"
                    if status == FindingStatus.NOT_APPLICABLE
                    else (
                        "The page has incoming internal links"
                        if status == FindingStatus.PASS
                        else "The page appears to be orphaned"
                    )
                ),
                technical_impact="Incoming internal links support discovery and site hierarchy.",
                business_impact="Orphan pages may be discovered and cited less consistently.",
                evidence=evidence,
                remediation=(
                    None
                    if status == FindingStatus.PASS
                    else Remediation(
                        summary="Link to the page from a relevant index or topic page.",
                        owner="content",
                        effort="low",
                    )
                ),
            )
        )
    return findings


def evaluate_all(
    site: SiteContext,
    config: AuditConfig,
    *,
    rules: Iterable[PageRule] | None = None,
) -> tuple[Finding, ...]:
    active_rules = tuple(rules or page_rules())
    findings = [rule.evaluate(page, site, config) for page in site.pages for rule in active_rules]
    findings.extend(_robots_findings(site))
    findings.extend(_sitemap_findings(site))
    findings.extend(_duplicate_findings(site))
    findings.extend(_link_findings(site))
    return tuple(
        sorted(
            findings,
            key=lambda finding: (
                finding.category.value,
                finding.rule_id,
                finding.url or "",
                finding.status.value,
                finding.finding_id,
            ),
        )
    )
