from __future__ import annotations

from llmo_audit.config import ReportLocale
from llmo_audit.i18n import localize_finding
from llmo_audit.models import (
    Category,
    Evidence,
    Finding,
    FindingStatus,
    Remediation,
    Severity,
)


def test_rule_text_is_localized_without_changing_finding_identity() -> None:
    finding = Finding(
        finding_id="metadata.title:stable",
        rule_id="metadata.title",
        rule_version="1.0",
        category=Category.METADATA,
        status=FindingStatus.FAIL,
        severity=Severity.HIGH,
        weight=3,
        url="https://example.com/",
        message="The page title is missing",
        technical_impact="The document has no concise machine-readable title.",
        business_impact="The page may be difficult to identify and cite clearly.",
        evidence=(Evidence(source="html.title", actual=None),),
        remediation=Remediation(
            summary="Add or revise the affected page content.",
            owner="content",
            effort="low",
        ),
    )

    localized = localize_finding(finding, ReportLocale.JA)

    assert localized.finding_id == finding.finding_id
    assert localized.rule_id == finding.rule_id
    assert localized.evidence == finding.evidence
    assert localized.message == "ページタイトルがありません"
    assert localized.remediation is not None
    assert localized.remediation.summary == "ページ内容を表すtitle要素を追加してください。"
