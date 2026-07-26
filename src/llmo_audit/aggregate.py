from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .models import (
    Category,
    CategoryScore,
    Finding,
    FindingStatus,
    IssueGroup,
    Severity,
    SiteContext,
    SiteSummary,
)

_SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}


def aggregate_site(site: SiteContext, findings: Iterable[Finding]) -> SiteSummary:
    all_findings = tuple(findings)
    category_scores: list[CategoryScore] = []
    for category in Category:
        relevant = [
            finding
            for finding in all_findings
            if finding.category == category and finding.weight > 0
        ]
        applicable = [
            finding
            for finding in relevant
            if finding.status
            in {
                FindingStatus.PASS,
                FindingStatus.WARNING,
                FindingStatus.FAIL,
            }
        ]
        applicable_weight = sum(finding.weight for finding in applicable)
        achieved_weight = sum(
            finding.weight
            * (
                1
                if finding.status == FindingStatus.PASS
                else 0.5
                if finding.status == FindingStatus.WARNING
                else 0
            )
            for finding in applicable
        )
        score = round(100 * achieved_weight / applicable_weight, 1) if applicable_weight else 0
        category_scores.append(
            CategoryScore(
                category=category,
                score=score,
                applicable_weight=round(applicable_weight, 2),
                pass_count=sum(finding.status == FindingStatus.PASS for finding in relevant),
                warning_count=sum(finding.status == FindingStatus.WARNING for finding in relevant),
                fail_count=sum(finding.status == FindingStatus.FAIL for finding in relevant),
                unknown_count=sum(
                    finding.status in {FindingStatus.UNKNOWN, FindingStatus.ERROR}
                    for finding in relevant
                ),
            )
        )

    grouped: defaultdict[tuple[str, str, Severity], set[str]] = defaultdict(set)
    for finding in all_findings:
        if finding.status not in {
            FindingStatus.WARNING,
            FindingStatus.FAIL,
            FindingStatus.ERROR,
        }:
            continue
        grouped[(finding.rule_id, finding.message, finding.severity)].add(
            finding.url or "(site-wide)"
        )
    issue_groups = [
        IssueGroup(
            rule_id=rule_id,
            severity=severity,
            message=message,
            affected_urls=tuple(sorted(urls)),
            affected_count=len(urls),
        )
        for (rule_id, message, severity), urls in grouped.items()
    ]
    issue_groups.sort(
        key=lambda group: (
            _SEVERITY_ORDER[group.severity],
            -group.affected_count,
            group.rule_id,
        )
    )

    blockers = tuple(
        finding.finding_id
        for finding in all_findings
        if finding.status == FindingStatus.FAIL and finding.severity == Severity.CRITICAL
    )
    radar = {
        item.category.value: item.score for item in category_scores if item.applicable_weight > 0
    }
    return SiteSummary(
        page_count=len(site.pages),
        analyzed_page_count=sum(page.status_code < 400 for page in site.pages),
        category_scores=tuple(category_scores),
        critical_blocker_ids=blockers,
        issue_groups=tuple(issue_groups),
        radar=radar,
    )
