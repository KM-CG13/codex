from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from llmo_audit.config import AuditConfig, ReportLocale
from llmo_audit.crawler import load_local_html
from llmo_audit.service import analyze_and_write
from llmo_audit.storage import OutputStore

FIXTURES = Path(__file__).parent / "fixtures"


def run_analysis(root: Path, *, locale: ReportLocale = ReportLocale.JA) -> None:
    store = OutputStore(root)
    site, snapshots = load_local_html(
        FIXTURES / "healthy.html",
        url="https://example.com/guide",
        output=store,
    )
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=AuditConfig(max_pages=1, report_locale=locale),
        output=store,
        started_at=datetime(2026, 7, 23, tzinfo=UTC),
    )


def test_service_writes_audience_reports_from_same_findings(tmp_path: Path) -> None:
    output = tmp_path / "analysis"
    run_analysis(output)

    expected = {
        "manifest.json",
        "site-context.json",
        "snapshots.jsonl",
        "pages.jsonl",
        "findings.json",
        "site-summary.json",
        "report-engineer.html",
        "report-sales.html",
        "snapshots",
    }
    assert expected <= {path.name for path in output.iterdir()}
    engineer = (output / "report-engineer.html").read_text(encoding="utf-8")
    stakeholder = (output / "report-sales.html").read_text(encoding="utf-8")
    assert '<html lang="ja">' in engineer
    assert "技術者向けレポート" in engineer
    assert "営業・意思決定者向けレポート" in stakeholder
    assert "このスコアは技術的な対応度を示すもの" in stakeholder


def test_reports_can_be_rendered_in_english_without_changing_findings(tmp_path: Path) -> None:
    japanese = tmp_path / "japanese"
    english = tmp_path / "english"
    run_analysis(japanese, locale=ReportLocale.JA)
    run_analysis(english, locale=ReportLocale.EN)

    english_report = (english / "report-engineer.html").read_text(encoding="utf-8")
    assert '<html lang="en">' in english_report
    assert "ENGINEER REPORT" in english_report
    assert (japanese / "findings.json").read_bytes() == (english / "findings.json").read_bytes()
    assert (japanese / "site-summary.json").read_bytes() == (
        english / "site-summary.json"
    ).read_bytes()


def test_canonical_findings_output_is_repeatable(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    run_analysis(first)
    run_analysis(second)

    assert (first / "findings.json").read_bytes() == (second / "findings.json").read_bytes()
    assert (first / "site-summary.json").read_bytes() == (second / "site-summary.json").read_bytes()
