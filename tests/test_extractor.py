from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from llmo_audit.extractor import decode_html, extract_page
from llmo_audit.models import PageSnapshot

FIXTURES = Path(__file__).parent / "fixtures"


def snapshot_for(name: str, url: str) -> tuple[PageSnapshot, bytes]:
    body = (FIXTURES / name).read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    return (
        PageSnapshot(
            requested_url=url,
            final_url=url,
            status_code=200,
            headers={"content-type": "text/html; charset=utf-8"},
            body_sha256=digest,
            body_size=len(body),
            snapshot_path=f"snapshots/{digest}.html.gz",
            fetched_at=datetime(2026, 7, 23, tzinfo=UTC),
        ),
        body,
    )


def test_extracts_japanese_page_facts() -> None:
    snapshot, body = snapshot_for("healthy.html", "https://example.com/guide")
    page = extract_page(snapshot, body, start_url="https://example.com/")

    assert page.title == "勤怠管理サービスの導入ガイド"
    assert page.language == "ja"
    assert page.canonical_urls == ("https://example.com/guide",)
    assert [heading.text for heading in page.h1s] == ["勤怠管理サービスの導入ガイド"]
    assert len(page.main_text) > 200
    assert page.page_type == "Article"
    assert page.author == "Example株式会社"
    assert page.published_at == "2026-07-01"
    assert any(block.syntax == "json-ld" for block in page.structured_data)
    assert {link.url for link in page.internal_links} == {
        "https://example.com/",
        "https://example.com/pricing",
    }


def test_malformed_jsonld_becomes_evidence() -> None:
    snapshot, body = snapshot_for("problem.html", "https://example.com/problem")
    page = extract_page(snapshot, body, start_url="https://example.com/")

    errors = [block.parse_error for block in page.structured_data if block.parse_error]
    assert errors
    assert "noindex" in page.robots_directives
    assert page.title is None


def test_meta_charset_is_used_when_http_header_has_no_charset() -> None:
    source = (
        "<html lang='ja'><head><meta charset='Shift_JIS'>"
        "<title>日本語のページ</title></head><body>本文</body></html>"
    )
    decoded, warning = decode_html(source.encode("cp932"), "text/html")

    assert "日本語のページ" in decoded
    assert warning is None


def test_large_html_document_is_extracted_without_truncating_facts() -> None:
    paragraphs = "".join(f"<p>段落 {index} の本文です。</p>" for index in range(2_000))
    body = (
        "<html lang='ja'><head><title>大きなページ</title></head>"
        f"<body><main><h1>大きなページ</h1>{paragraphs}</main></body></html>"
    ).encode()
    digest = hashlib.sha256(body).hexdigest()
    snapshot = PageSnapshot(
        requested_url="https://example.com/large",
        final_url="https://example.com/large",
        status_code=200,
        headers={"content-type": "text/html; charset=utf-8"},
        body_sha256=digest,
        body_size=len(body),
        snapshot_path=f"snapshots/{digest}.html.gz",
        fetched_at=datetime(2026, 7, 23, tzinfo=UTC),
    )

    page = extract_page(snapshot, body, start_url="https://example.com/")

    assert page.title == "大きなページ"
    assert page.h1s[0].text == "大きなページ"
    assert "段落 1999 の本文です。" in page.body_text
