from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llmo_audit.pdf_export import PdfExportError, export_report_pdfs, find_browser


def test_explicit_browser_must_exist(tmp_path: Path) -> None:
    with pytest.raises(PdfExportError, match="was not found"):
        find_browser(tmp_path / "missing-browser")


def test_pdf_export_converts_both_reports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    (analysis / "report-engineer.html").write_text(
        "<html><body>Engineer</body></html>",
        encoding="utf-8",
    )
    (analysis / "report-sales.html").write_text(
        "<html><body>Sales</body></html>",
        encoding="utf-8",
    )
    browser = tmp_path / "browser.exe"
    browser.write_bytes(b"browser")
    commands: list[list[str]] = []

    def fake_run(
        command: list[str],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        pdf_argument = next(item for item in command if item.startswith("--print-to-pdf="))
        Path(pdf_argument.split("=", 1)[1]).write_bytes(b"%PDF-1.7\n%%EOF\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    written = export_report_pdfs(analysis, browser=browser)

    assert [path.name for path in written] == [
        "report-engineer.pdf",
        "report-sales.pdf",
    ]
    assert all(path.read_bytes().startswith(b"%PDF") for path in written)
    assert all("--headless=new" in command for command in commands)
    assert all(command[-1].startswith("file:///") for command in commands)


def test_pdf_export_requires_both_html_reports(tmp_path: Path) -> None:
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    (analysis / "report-engineer.html").write_text("engineer", encoding="utf-8")

    with pytest.raises(PdfExportError, match="report-sales.html"):
        export_report_pdfs(analysis)


def test_pdf_export_includes_optional_rendered_reports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    report_names = (
        "report-engineer.html",
        "report-sales.html",
        "report-render-engineer.html",
        "report-render-sales.html",
    )
    for name in report_names:
        (analysis / name).write_text(f"<html>{name}</html>", encoding="utf-8")
    browser = tmp_path / "browser.exe"
    browser.write_bytes(b"browser")

    def fake_run(
        command: list[str],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        pdf_argument = next(item for item in command if item.startswith("--print-to-pdf="))
        Path(pdf_argument.split("=", 1)[1]).write_bytes(b"%PDF-1.7\n%%EOF\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    written = export_report_pdfs(analysis, browser=browser)

    assert [path.name for path in written] == [
        "report-engineer.pdf",
        "report-sales.pdf",
        "report-render-engineer.pdf",
        "report-render-sales.pdf",
    ]
