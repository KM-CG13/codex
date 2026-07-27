from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from typer.testing import CliRunner

import llmo_audit.rendering as rendering
from llmo_audit.cli import app
from llmo_audit.config import AuditConfig
from llmo_audit.crawler import load_local_html
from llmo_audit.models import (
    Category,
    Finding,
    FindingStatus,
    PageSnapshot,
    Severity,
    SiteContext,
    canonical_json_bytes,
)
from llmo_audit.rendering import (
    DomVisibility,
    RenderedSnapshot,
    RenderOutcome,
    RenderSelectionReason,
    RenderUncertainty,
    compare_rendered_page,
    detect_render_uncertainty,
    select_render_candidates,
)
from llmo_audit.service import analyze_and_write
from llmo_audit.storage import OutputStore

FIXTURES = Path(__file__).parent / "fixtures"
CAPTURED_AT = datetime(2026, 7, 26, tzinfo=UTC)


def _analyze_fixture(output: Path) -> tuple[bytes, bytes]:
    store = OutputStore(output)
    site, snapshots = load_local_html(
        FIXTURES / "healthy.html",
        url="https://example.com/guide",
        output=store,
    )
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=AuditConfig(max_pages=1),
        output=store,
        started_at=CAPTURED_AT,
    )
    return (
        (output / "findings.json").read_bytes(),
        store.load_snapshot(snapshots[0].snapshot_path),
    )


def _raw_page(
    tmp_path: Path,
    body: bytes,
) -> tuple[PageSnapshot, object]:
    store = OutputStore(tmp_path)
    source = tmp_path / "raw.html"
    source.write_bytes(body)
    site, snapshots = load_local_html(
        source,
        url="https://example.com/guide",
        output=store,
    )
    return snapshots[0], site.pages[0]


def _rendered_record(body: bytes, *, outcome: RenderOutcome) -> RenderedSnapshot:
    digest = hashlib.sha256(body).hexdigest()
    return RenderedSnapshot(
        requested_url="https://example.com/guide",
        final_url="https://example.com/guide",
        outcome=outcome,
        body_sha256=digest,
        body_size=len(body),
        snapshot_path=f"rendered-snapshots/{digest}.html.gz",
        captured_at=CAPTURED_AT,
        browser_name="chromium",
        browser_version="test",
    )


def _finding(
    *,
    finding_id: str,
    rule_id: str,
    url: str,
    status: FindingStatus,
) -> Finding:
    return Finding(
        finding_id=finding_id,
        rule_id=rule_id,
        rule_version="1.0",
        category=Category.EXTRACTABILITY,
        status=status,
        severity=Severity.LOW,
        weight=1,
        url=url,
        message="test",
        technical_impact="test",
        business_impact="test",
    )


def test_render_selection_prioritizes_findings_and_template_diversity(
    tmp_path: Path,
) -> None:
    body = (
        b"<!doctype html><html><head><title>Guide</title></head>"
        b"<body><main><h1>Guide</h1><p>Short.</p></main></body></html>"
    )
    _snapshot, base_page = _raw_page(tmp_path, body)
    first_url = "https://example.com/a"
    second_url = "https://example.com/b"
    third_url = "https://example.com/c"
    pages = (
        base_page.model_copy(update={"url": first_url, "requested_url": first_url}),
        base_page.model_copy(update={"url": second_url, "requested_url": second_url}),
        base_page.model_copy(
            update={
                "url": third_url,
                "requested_url": third_url,
                "page_type": "Product",
            }
        ),
    )
    site = SiteContext(start_url=first_url, pages=pages)
    findings = (
        _finding(
            finding_id="depth-a",
            rule_id="content.main_text_depth",
            url=first_url,
            status=FindingStatus.WARNING,
        ),
        _finding(
            finding_id="depth-b",
            rule_id="content.main_text_depth",
            url=second_url,
            status=FindingStatus.WARNING,
        ),
        _finding(
            finding_id="data-c",
            rule_id="structured_data.present",
            url=third_url,
            status=FindingStatus.WARNING,
        ),
    )

    first = select_render_candidates(site, findings, max_pages=2)
    second = select_render_candidates(site, findings, max_pages=2)

    assert [candidate.url for candidate in first.selected] == [first_url, third_url]
    assert first.selected[0].priority == 70
    assert RenderSelectionReason.MAIN_CONTENT_SHORT in first.selected[0].reasons
    assert first.selected[0].template_signature != first.selected[1].template_signature
    assert canonical_json_bytes(first) == canonical_json_bytes(second)


def test_compare_rendered_page_classifies_equivalent_dom(tmp_path: Path) -> None:
    body = (
        b"<!doctype html><html><head><title>Guide</title></head>"
        b"<body><main><h1>Guide</h1><p>Stable content.</p></main></body></html>"
    )
    snapshot, page = _raw_page(tmp_path, body)

    rendered_page, difference = compare_rendered_page(
        raw_page=page,
        raw_snapshot=snapshot,
        rendered_body=body,
        rendered_snapshot=_rendered_record(body, outcome=RenderOutcome.CAPTURED),
        start_url="https://example.com/",
    )

    assert rendered_page is not None
    assert difference.visibility == DomVisibility.EQUIVALENT
    assert difference.main_text_delta_characters == 0
    assert difference.added_links == ()
    assert difference.structured_data_changed is False


def test_compare_rendered_page_reports_added_content_links_and_data(
    tmp_path: Path,
) -> None:
    raw = (
        b"<!doctype html><html><head><title>Guide</title></head>"
        b"<body><main><h1>Guide</h1><p>Raw.</p></main></body></html>"
    )
    rendered = (
        b"<!doctype html><html><head><title>Guide</title>"
        b'<script type="application/ld+json">{"@type":"Article","headline":"Guide"}</script>'
        b"</head><body><main><h1>Guide</h1><p>Raw plus rendered details.</p>"
        b'<a href="/extra">Extra</a></main></body></html>'
    )
    snapshot, page = _raw_page(tmp_path, raw)

    _rendered_page, difference = compare_rendered_page(
        raw_page=page,
        raw_snapshot=snapshot,
        rendered_body=rendered,
        rendered_snapshot=_rendered_record(rendered, outcome=RenderOutcome.CAPTURED),
        start_url="https://example.com/",
    )

    assert difference.visibility == DomVisibility.RENDERED_MORE
    assert difference.main_text_delta_characters is not None
    assert difference.main_text_delta_characters > 0
    assert difference.added_links == ("https://example.com/extra",)
    assert difference.structured_data_changed is True
    assert difference.rendered_structured_data_blocks == 1


def test_render_uncertainty_signals_are_explicit() -> None:
    body = """
    <html><body>
      <div role="dialog" aria-modal="true">Cookieの利用に同意してください</div>
      <section class="skeleton" aria-busy="true"></section>
      <div data-infinite-scroll="true"></div>
    </body></html>
    """.encode()

    assert detect_render_uncertainty(body) == (
        RenderUncertainty.CONSENT_WALL,
        RenderUncertainty.INFINITE_SCROLL,
        RenderUncertainty.PENDING_LAZY_CONTENT,
    )


def test_render_analysis_writes_separate_repeatable_differences(
    tmp_path: Path,
    monkeypatch,
) -> None:
    output = tmp_path / "analysis"
    static_findings, raw_body = _analyze_fixture(output)
    rendered_body = raw_body.replace(
        b"</main>",
        (
            b"<p>Rendered-only details provide substantially more primary content "
            b"for this deterministic browser comparison.</p>"
            b'<a href="/rendered-only">Rendered only</a></main>'
        ),
    )

    async def fake_capture(*_args, **_kwargs):
        return (
            (
                rendering._CapturedDom(
                    requested_url="https://example.com/guide",
                    final_url="https://example.com/guide",
                    body=rendered_body,
                ),
            ),
            "chromium",
            "test",
        )

    monkeypatch.setattr(rendering, "_capture_with_playwright", fake_capture)
    arguments = {
        "max_pages": 1,
        "timeout_seconds": 10,
        "settle_milliseconds": 0,
        "max_requests": 10,
        "max_dom_bytes": 1_000_000,
    }

    manifest, differences = asyncio.run(rendering.render_analysis(output, **arguments))
    first_differences = (output / "render-differences.json").read_bytes()
    asyncio.run(rendering.render_analysis(output, **arguments))

    assert manifest.captured_page_count == 1
    assert differences[0].added_links == ("https://example.com/rendered-only",)
    assert (output / "findings.json").read_bytes() == static_findings
    assert (output / "render-differences.json").read_bytes() == first_differences
    assert (output / "rendered-snapshots.jsonl").exists()
    assert (output / "rendered-pages.jsonl").exists()
    assert (output / "render-manifest.json").exists()
    assert (output / "render-selection.json").exists()
    engineer = (output / "report-render-engineer.html").read_text(encoding="utf-8")
    stakeholder = (output / "report-render-sales.html").read_text(encoding="utf-8")
    assert "生HTMLとレンダリング後DOMの比較" in engineer
    assert "追加確認が必要なページ" in stakeholder
    assert "https://example.com/guide" in stakeholder
    assert len(tuple((output / "rendered-snapshots").glob("*.html.gz"))) == 1


def test_render_analysis_cli_reports_japanese_counts(
    tmp_path: Path,
    monkeypatch,
) -> None:
    output = tmp_path / "analysis"
    _static_findings, raw_body = _analyze_fixture(output)

    async def fake_capture(*_args, **_kwargs):
        return (
            (
                rendering._CapturedDom(
                    requested_url="https://example.com/guide",
                    final_url="https://example.com/guide",
                    body=raw_body,
                ),
            ),
            "chromium",
            "test",
        )

    monkeypatch.setattr(rendering, "_capture_with_playwright", fake_capture)
    result = CliRunner().invoke(
        app,
        [
            "render-analysis",
            str(output),
            "--max-pages",
            "1",
            "--settle-milliseconds",
            "0",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "レンダリング診断: 対象 1ページ、確定 1ページ" in result.output
    manifest = json.loads((output / "render-manifest.json").read_text(encoding="utf-8"))
    assert manifest["browser_version"] == "test"

    english = CliRunner().invoke(
        app,
        [
            "render-analysis",
            str(output),
            "--max-pages",
            "1",
            "--settle-milliseconds",
            "0",
            "--locale",
            "en",
        ],
    )
    assert english.exit_code == 0, english.output
    assert "Rendered DOM diagnostic: 1 selected" in english.output
    english_report = (output / "report-render-engineer.html").read_text(encoding="utf-8")
    assert "Raw HTML vs rendered DOM" in english_report
