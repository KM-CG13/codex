from __future__ import annotations

import json
from pathlib import Path

import httpx
import respx
from typer.testing import CliRunner

from llmo_audit.cli import app
from llmo_audit.crawler import SiteCrawler

FIXTURES = Path(__file__).parent / "fixtures"


def test_reanalyze_uses_preserved_context_without_network(tmp_path: Path) -> None:
    runner = CliRunner()
    output = tmp_path / "analysis"
    initial = runner.invoke(
        app,
        [
            "analyze-html",
            str(FIXTURES / "healthy.html"),
            "--url",
            "https://example.com/guide",
            "--output",
            str(output),
        ],
    )
    assert initial.exit_code == 0, initial.output
    assert "解析しました" in initial.output
    original_findings = (output / "findings.json").read_bytes()

    repeated = runner.invoke(app, ["reanalyze", str(output), "--locale", "en"])
    assert repeated.exit_code == 0, repeated.output
    assert "Reanalyzed" in repeated.output
    assert (output / "findings.json").read_bytes() == original_findings
    english_report = (output / "report-engineer.html").read_text(encoding="utf-8")
    assert '<html lang="en">' in english_report


@respx.mock
def test_scan_reuses_previous_analysis_from_cli(tmp_path: Path, monkeypatch) -> None:
    runner = CliRunner()
    previous = tmp_path / "previous"
    current = tmp_path / "current"
    url = "https://example.com/guide"
    initial = runner.invoke(
        app,
        [
            "analyze-html",
            str(FIXTURES / "healthy.html"),
            "--url",
            url,
            "--output",
            str(previous),
        ],
    )
    assert initial.exit_code == 0, initial.output

    async def allow_test_url(_self: SiteCrawler, _url: str) -> None:
        return None

    monkeypatch.setattr(SiteCrawler, "_ensure_safe", allow_test_url)
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    respx.get(url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=(FIXTURES / "healthy.html").read_bytes(),
        )
    )

    incremental = runner.invoke(
        app,
        [
            "scan",
            url,
            "--previous",
            str(previous),
            "--output",
            str(current),
            "--max-pages",
            "1",
            "--crawl-delay",
            "0",
        ],
    )

    assert incremental.exit_code == 0, incremental.output
    assert "差分クロール: 再利用 1ページ" in incremental.output
    current_page = json.loads((current / "pages.jsonl").read_text(encoding="utf-8"))
    previous_page = json.loads((previous / "pages.jsonl").read_text(encoding="utf-8"))
    assert current_page["source_sha256"] == previous_page["source_sha256"]
    assert current_page["normalized_content_sha256"] == previous_page["normalized_content_sha256"]
    assert current_page["title"] == previous_page["title"]


def test_export_pdf_command_reports_output_directory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    runner = CliRunner()
    analysis = tmp_path / "analysis"
    analysis.mkdir()

    def fake_export(
        _analysis_directory: Path,
        *,
        output: Path | None,
        browser: Path | None,
    ) -> tuple[Path, ...]:
        del browser
        destination = output or analysis / "pdf"
        destination.mkdir(parents=True)
        files = (
            destination / "report-engineer.pdf",
            destination / "report-sales.pdf",
        )
        for path in files:
            path.write_bytes(b"%PDF")
        return files

    monkeypatch.setattr("llmo_audit.cli.export_report_pdfs", fake_export)

    result = runner.invoke(app, ["export-pdf", str(analysis)])

    assert result.exit_code == 0, result.output
    assert "2件のPDFを出力しました" in result.output
    assert str((analysis / "pdf").resolve()) in result.output
