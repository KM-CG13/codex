from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from llmo_audit.cli import app


def _page(title: str, body: str, *, links: str = "") -> str:
    return (
        "<!doctype html><html lang='en'><head>"
        f"<title>{title}</title>"
        f"<meta name='description' content='{title} description'>"
        "</head><body><main>"
        f"<h1>{title}</h1><p>{body}</p>{links}"
        "</main></body></html>"
    )


def test_analyze_directory_maps_files_and_runs_site_rules_deterministically(
    tmp_path: Path,
) -> None:
    source = tmp_path / "site"
    source.mkdir()
    (source / "index.html").write_text(
        _page(
            "Shared title",
            "The home page links to all locally preserved sections.",
            links="<a href='/about'>About</a><a href='/guides/'>Guides</a>",
        ),
        encoding="utf-8",
    )
    (source / "about.html").write_text(
        _page("Shared title", "Background information about the organization."),
        encoding="utf-8",
    )
    guides = source / "guides"
    guides.mkdir()
    (guides / "index.html").write_text(
        _page("Guides index", "A directory of practical implementation guides."),
        encoding="utf-8",
    )
    runner = CliRunner()
    first = tmp_path / "first"
    second = tmp_path / "second"

    for output in (first, second):
        result = runner.invoke(
            app,
            [
                "analyze-directory",
                str(source),
                "--base-url",
                "https://example.com/",
                "--output",
                str(output),
            ],
        )
        assert result.exit_code == 0, result.output
        assert "3ページを解析しました" in result.output

    pages = tuple(
        json.loads(line)
        for line in (first / "pages.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert [page["url"] for page in pages] == [
        "https://example.com/",
        "https://example.com/about",
        "https://example.com/guides/",
    ]
    findings = json.loads((first / "findings.json").read_text(encoding="utf-8"))
    duplicate_titles = [
        finding
        for finding in findings
        if finding["rule_id"] == "consistency.duplicate_title" and finding["status"] == "warning"
    ]
    assert {finding["url"] for finding in duplicate_titles} == {
        "https://example.com/",
        "https://example.com/about",
    }
    incoming = next(
        finding
        for finding in findings
        if finding["rule_id"] == "links.incoming" and finding["url"] == "https://example.com/about"
    )
    assert incoming["status"] == "pass"
    assert (first / "findings.json").read_bytes() == (second / "findings.json").read_bytes()
    assert (first / "site-summary.json").read_bytes() == (second / "site-summary.json").read_bytes()


def test_analyze_bundle_represents_redirect_robots_sitemap_and_broken_links(
    tmp_path: Path,
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "home.html").write_text(
        _page(
            "Scenario home",
            "The scenario links to a redirected document and a known error.",
            links="<a href='/final'>Final</a><a href='/broken'>Broken</a>",
        ),
        encoding="utf-8",
    )
    repeated = _page(
        "Repeated document",
        "This deliberately repeated body protects duplicate-content diagnostics.",
    )
    (bundle / "final.html").write_text(repeated, encoding="utf-8")
    (bundle / "orphan.html").write_text(repeated, encoding="utf-8")
    (bundle / "broken.html").write_text(
        _page("Missing document", "The requested document is unavailable."),
        encoding="utf-8",
    )
    (bundle / "robots.txt").write_text(
        "User-agent: OAI-SearchBot\nDisallow: /orphan\nUser-agent: *\nAllow: /\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": "1.0",
        "start_url": "https://scenario.example.invalid/",
        "robots_url": "https://scenario.example.invalid/robots.txt",
        "robots_file": "robots.txt",
        "sitemap_urls": [
            "/",
            "/final",
            "/broken",
        ],
        "pages": [
            {
                "file": "home.html",
                "requested_url": "/",
            },
            {
                "file": "final.html",
                "requested_url": "/old",
                "final_url": "/final",
                "redirect_history": [
                    {
                        "url": "https://scenario.example.invalid/old",
                        "status_code": 301,
                        "location": "/middle",
                    },
                    {
                        "url": "https://scenario.example.invalid/middle",
                        "status_code": 302,
                        "location": "/final",
                    },
                ],
            },
            {
                "file": "orphan.html",
                "requested_url": "/orphan",
            },
            {
                "file": "broken.html",
                "requested_url": "/broken",
                "status_code": 404,
            },
        ],
    }
    manifest_path = bundle / "bundle.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    output = tmp_path / "analysis"

    result = CliRunner().invoke(
        app,
        [
            "analyze-bundle",
            str(manifest_path),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    findings = json.loads((output / "findings.json").read_text(encoding="utf-8"))

    def status(rule_id: str, url: str) -> str:
        return next(
            finding["status"]
            for finding in findings
            if finding["rule_id"] == rule_id and finding["url"] == url
        )

    assert status("http.redirect_chain", "https://scenario.example.invalid/final") == ("warning")
    assert status("http.status", "https://scenario.example.invalid/broken") == "fail"
    assert status("links.broken_internal", "https://scenario.example.invalid/") == ("fail")
    assert status("links.incoming", "https://scenario.example.invalid/orphan") == ("warning")
    assert status("sitemap.membership", "https://scenario.example.invalid/orphan") == ("warning")
    assert status("robots.oai_searchbot", "https://scenario.example.invalid/orphan") == ("fail")
    duplicate_content = [
        finding
        for finding in findings
        if finding["rule_id"] == "consistency.duplicate_content" and finding["status"] == "warning"
    ]
    assert {finding["url"] for finding in duplicate_content} == {
        "https://scenario.example.invalid/final",
        "https://scenario.example.invalid/orphan",
    }


def test_bundle_uses_declared_charset_and_rejects_escaping_file(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    source = (
        "<html lang='ja'><head><meta charset='Shift_JIS'>"
        "<title>文字コード検証ページ</title></head>"
        "<body><main><h1>文字コード検証ページ</h1><p>保存済み本文です。</p>"
        "</main></body></html>"
    )
    (bundle / "encoded.html").write_bytes(source.encode("cp932"))
    manifest_path = bundle / "bundle.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "start_url": "https://encoding.example.invalid/",
                "pages": [
                    {
                        "file": "encoded.html",
                        "requested_url": "/",
                        "headers": {"content-type": "text/html; charset=Shift_JIS"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "analysis"
    runner = CliRunner()

    valid = runner.invoke(
        app,
        ["analyze-bundle", str(manifest_path), "--output", str(output)],
    )

    assert valid.exit_code == 0, valid.output
    page = json.loads((output / "pages.jsonl").read_text(encoding="utf-8"))
    assert page["title"] == "文字コード検証ページ"

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pages"][0]["file"] = "../outside.html"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    escaping = runner.invoke(
        app,
        [
            "analyze-bundle",
            str(manifest_path),
            "--output",
            str(tmp_path / "escaping"),
        ],
    )
    assert escaping.exit_code != 0
    assert "escapes its directory" in escaping.output
