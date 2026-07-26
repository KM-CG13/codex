from __future__ import annotations

from pathlib import Path

from llmo_audit.aggregate import aggregate_site
from llmo_audit.config import AuditConfig
from llmo_audit.crawler import load_local_html
from llmo_audit.models import FindingStatus, Severity, SiteContext, canonical_json_bytes
from llmo_audit.rules import evaluate_all
from llmo_audit.storage import OutputStore

FIXTURES = Path(__file__).parent / "fixtures"


def context_for(name: str, tmp_path: Path, url: str) -> SiteContext:
    output = OutputStore(tmp_path)
    site, _snapshots = load_local_html(FIXTURES / name, url=url, output=output)
    return SiteContext(
        start_url=site.start_url,
        pages=site.pages,
        robots_url="https://example.com/robots.txt",
        robots_text="User-agent: *\nAllow: /\n",
        sitemap_urls=(url,),
    )


def test_same_input_produces_identical_findings(tmp_path: Path) -> None:
    site = context_for(
        "healthy.html",
        tmp_path,
        "https://example.com/guide",
    )
    config = AuditConfig(max_pages=1)

    first = evaluate_all(site, config)
    second = evaluate_all(site, config)

    assert canonical_json_bytes(list(first)) == canonical_json_bytes(list(second))
    assert [item.finding_id for item in first] == [item.finding_id for item in second]


def test_noindex_is_a_critical_blocker(tmp_path: Path) -> None:
    site = context_for(
        "problem.html",
        tmp_path,
        "https://example.com/problem",
    )
    findings = evaluate_all(site, AuditConfig(max_pages=1))
    noindex = next(item for item in findings if item.rule_id == "index.noindex")

    assert noindex.status == FindingStatus.FAIL
    assert noindex.severity == Severity.CRITICAL

    summary = aggregate_site(site, findings)
    assert noindex.finding_id in summary.critical_blocker_ids
    assert summary.radar["indexability"] < 100


def test_unknown_results_are_excluded_from_score_denominator(tmp_path: Path) -> None:
    site = context_for(
        "healthy.html",
        tmp_path,
        "https://example.com/guide",
    )
    findings = evaluate_all(site, AuditConfig(max_pages=1))
    summary = aggregate_site(site, findings)
    extractability = next(
        item for item in summary.category_scores if item.category.value == "extractability"
    )

    assert extractability.applicable_weight > 0
    assert 0 <= extractability.score <= 100
