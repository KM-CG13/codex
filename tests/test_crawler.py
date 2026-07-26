from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import respx

from llmo_audit.config import AuditConfig
from llmo_audit.crawler import FetchedResponse, SiteCrawler, load_previous_analysis
from llmo_audit.models import PageSnapshot, SiteContext
from llmo_audit.storage import OutputStore


def allow_test_hosts(crawler: SiteCrawler) -> None:
    async def allow_test_urls(_url: str) -> None:
        return None

    crawler._ensure_safe = allow_test_urls  # type: ignore[method-assign]


def save_previous_analysis(
    store: OutputStore,
    site: SiteContext,
    snapshots: tuple[PageSnapshot, ...],
) -> None:
    store.write_json("site-context.json", site)
    store.write_jsonl("snapshots.jsonl", snapshots)


@respx.mock
def test_crawler_uses_robots_sitemap_and_internal_links(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(
            200,
            text=("User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap.xml\n"),
        )
    )
    respx.get("https://example.com/sitemap.xml").mock(
        return_value=httpx.Response(
            200,
            text=(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                "<url><loc>https://example.com/</loc></url>"
                "<url><loc>https://example.com/about</loc></url>"
                "</urlset>"
            ),
        )
    )
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html lang='en'><head><title>Home</title></head>"
                "<body><main><h1>Home</h1><p>Welcome to the example website.</p>"
                "<a href='/about?utm_source=test'>About</a></main></body></html>"
            ),
        )
    )
    respx.get("https://example.com/about").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html lang='en'><head><title>About</title></head>"
                "<body><main><h1>About us</h1><p>About the organization.</p>"
                "</main></body></html>"
            ),
        )
    )

    crawler = SiteCrawler(
        AuditConfig(max_pages=10, crawl_delay_seconds=0),
        OutputStore(tmp_path),
    )

    allow_test_hosts(crawler)
    site, snapshots = asyncio.run(crawler.crawl("https://example.com/"))

    assert [page.url for page in site.pages] == [
        "https://example.com/",
        "https://example.com/about",
    ]
    assert len(snapshots) == 2
    assert site.sitemap_urls == (
        "https://example.com/",
        "https://example.com/about",
    )
    assert site.fetch_errors == ()


@respx.mock
def test_crawler_follows_redirect_and_preserves_history(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/start").mock(
        return_value=httpx.Response(301, headers={"location": "/final"})
    )
    respx.get("https://example.com/final").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Final</title></head><body><main>Final page</main></body></html>"
            ),
        )
    )
    crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        OutputStore(tmp_path),
    )
    allow_test_hosts(crawler)

    site, snapshots = asyncio.run(crawler.crawl("https://example.com/start"))

    assert [page.url for page in site.pages] == ["https://example.com/final"]
    assert snapshots[0].requested_url == "https://example.com/start"
    assert snapshots[0].final_url == "https://example.com/final"
    assert snapshots[0].redirect_history[0].status_code == 301


@respx.mock
def test_crawler_reads_sitemap_index(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(
            200,
            text="Sitemap: https://example.com/sitemap-index.xml",
        )
    )
    respx.get("https://example.com/sitemap-index.xml").mock(
        return_value=httpx.Response(
            200,
            text=(
                '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                "<sitemap><loc>https://example.com/pages.xml</loc></sitemap>"
                "</sitemapindex>"
            ),
        )
    )
    respx.get("https://example.com/pages.xml").mock(
        return_value=httpx.Response(
            200,
            text=(
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                "<url><loc>https://example.com/</loc></url>"
                "<url><loc>https://example.com/from-sitemap</loc></url>"
                "</urlset>"
            ),
        )
    )
    page_response = httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text="<html><head><title>Page</title></head><body><main>Page</main></body></html>",
    )
    respx.get("https://example.com/").mock(return_value=page_response)
    respx.get("https://example.com/from-sitemap").mock(return_value=page_response)
    crawler = SiteCrawler(
        AuditConfig(max_pages=2, crawl_delay_seconds=0),
        OutputStore(tmp_path),
    )
    allow_test_hosts(crawler)

    site, _snapshots = asyncio.run(crawler.crawl("https://example.com/"))

    assert site.sitemap_urls == (
        "https://example.com/",
        "https://example.com/from-sitemap",
    )
    assert [page.url for page in site.pages] == [
        "https://example.com/",
        "https://example.com/from-sitemap",
    ]


@respx.mock
def test_crawler_retries_transient_response(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    page_route = respx.get("https://example.com/").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><head><title>Recovered</title></head><body>OK</body></html>",
            ),
        ]
    )
    crawler = SiteCrawler(
        AuditConfig(
            max_pages=1,
            crawl_delay_seconds=0,
            retry_attempts=1,
            retry_backoff_seconds=0,
        ),
        OutputStore(tmp_path),
    )
    allow_test_hosts(crawler)

    site, snapshots = asyncio.run(crawler.crawl("https://example.com/"))

    assert page_route.call_count == 2
    assert len(snapshots) == 1
    assert site.pages[0].title == "Recovered"


@respx.mock
def test_host_request_budget_includes_supporting_files(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    page_route = respx.get("https://example.com/").mock(return_value=httpx.Response(200))
    crawler = SiteCrawler(
        AuditConfig(
            max_pages=1,
            crawl_delay_seconds=0,
            retry_attempts=0,
            max_requests_per_host=2,
        ),
        OutputStore(tmp_path),
    )
    allow_test_hosts(crawler)

    site, snapshots = asyncio.run(crawler.crawl("https://example.com/"))

    assert not page_route.called
    assert snapshots == ()
    assert any(error.code == "request_budget_exceeded" for error in site.fetch_errors)


@respx.mock
def test_oversized_response_is_not_saved(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html", "content-length": "10001"},
            content=b"x" * 10_001,
        )
    )
    crawler = SiteCrawler(
        AuditConfig(
            max_pages=1,
            max_response_bytes=10_000,
            crawl_delay_seconds=0,
            retry_attempts=0,
        ),
        OutputStore(tmp_path),
    )
    allow_test_hosts(crawler)

    site, snapshots = asyncio.run(crawler.crawl("https://example.com/"))

    assert snapshots == ()
    assert any(error.code == "response_too_large" for error in site.fetch_errors)


@respx.mock
def test_incremental_crawl_reuses_page_after_not_modified(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    page_route = respx.get("https://example.com/").mock(
        side_effect=[
            httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "etag": '"page-v1"',
                    "last-modified": "Wed, 22 Jul 2026 00:00:00 GMT",
                },
                text=(
                    "<html><head><title>Stable</title></head>"
                    "<body><main>Unchanged page</main></body></html>"
                ),
            ),
            httpx.Response(304, headers={"etag": '"page-v1"'}),
        ]
    )
    first_store = OutputStore(tmp_path / "first")
    first_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        first_store,
    )
    allow_test_hosts(first_crawler)
    first_site, first_snapshots = asyncio.run(first_crawler.crawl("https://example.com/"))
    save_previous_analysis(first_store, first_site, first_snapshots)

    second_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        OutputStore(tmp_path / "second"),
        previous=load_previous_analysis(tmp_path / "first"),
    )
    allow_test_hosts(second_crawler)
    second_site, second_snapshots = asyncio.run(second_crawler.crawl("https://example.com/"))

    assert page_route.call_count == 2
    assert page_route.calls[1].request.headers["if-none-match"] == '"page-v1"'
    assert (
        page_route.calls[1].request.headers["if-modified-since"] == "Wed, 22 Jul 2026 00:00:00 GMT"
    )
    assert second_crawler.last_stats.reused_pages == 1
    assert second_crawler.last_stats.changed_pages == 0
    assert second_crawler.last_stats.not_modified_pages == 1
    assert second_site.pages == first_site.pages
    assert second_snapshots[0].body_sha256 == first_snapshots[0].body_sha256


@respx.mock
def test_incremental_crawl_reuses_same_hash_without_validators(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    body = (
        "<html><head><title>Stable hash</title></head>"
        "<body><main>Unchanged page</main></body></html>"
    )
    page_route = respx.get("https://example.com/").mock(
        side_effect=[
            httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=body,
            ),
            httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=body,
            ),
        ]
    )
    first_store = OutputStore(tmp_path / "first")
    first_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        first_store,
    )
    allow_test_hosts(first_crawler)
    first_site, first_snapshots = asyncio.run(first_crawler.crawl("https://example.com/"))
    save_previous_analysis(first_store, first_site, first_snapshots)
    second_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        OutputStore(tmp_path / "second"),
        previous=load_previous_analysis(tmp_path / "first"),
    )
    allow_test_hosts(second_crawler)

    asyncio.run(second_crawler.crawl("https://example.com/"))

    assert page_route.call_count == 2
    assert second_crawler.last_stats.reused_pages == 1
    assert second_crawler.last_stats.not_modified_pages == 0


@respx.mock
def test_incremental_crawl_reextracts_changed_page(tmp_path: Path) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/sitemap.xml").mock(return_value=httpx.Response(404))
    respx.get("https://example.com/").mock(
        side_effect=[
            httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "etag": '"page-v1"',
                },
                text="<html><head><title>Old</title></head><body>Old</body></html>",
            ),
            httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "etag": '"page-v2"',
                },
                text="<html><head><title>New</title></head><body>New</body></html>",
            ),
        ]
    )
    first_store = OutputStore(tmp_path / "first")
    first_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        first_store,
    )
    allow_test_hosts(first_crawler)
    first_site, first_snapshots = asyncio.run(first_crawler.crawl("https://example.com/"))
    save_previous_analysis(first_store, first_site, first_snapshots)
    second_crawler = SiteCrawler(
        AuditConfig(max_pages=1, crawl_delay_seconds=0),
        OutputStore(tmp_path / "second"),
        previous=load_previous_analysis(tmp_path / "first"),
    )
    allow_test_hosts(second_crawler)

    second_site, _snapshots = asyncio.run(second_crawler.crawl("https://example.com/"))

    assert second_crawler.last_stats.reused_pages == 0
    assert second_crawler.last_stats.changed_pages == 1
    assert second_site.pages[0].title == "New"


def test_concurrent_fetches_are_processed_in_deterministic_url_order(
    tmp_path: Path,
) -> None:
    class TrackingCrawler(SiteCrawler):
        active_page_fetches = 0
        max_active_page_fetches = 0

        async def _fetch(
            self,
            _client: httpx.AsyncClient,
            url: str,
            *,
            request_headers: dict[str, str] | None = None,
        ) -> FetchedResponse:
            del request_headers
            if url.endswith("/robots.txt"):
                return FetchedResponse(url, url, 404, {}, (), b"")
            if url.endswith("/sitemap.xml"):
                sitemap = (
                    b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    b"<url><loc>https://example.com/</loc></url>"
                    b"<url><loc>https://example.com/a</loc></url>"
                    b"<url><loc>https://example.com/b</loc></url>"
                    b"</urlset>"
                )
                return FetchedResponse(url, url, 200, {}, (), sitemap)

            self.active_page_fetches += 1
            self.max_active_page_fetches = max(
                self.max_active_page_fetches,
                self.active_page_fetches,
            )
            try:
                delay = {
                    "https://example.com/": 0.03,
                    "https://example.com/a": 0.02,
                    "https://example.com/b": 0.01,
                }[url]
                await asyncio.sleep(delay)
                title = url.removesuffix("/").rsplit("/", 1)[-1] or "home"
                body = (
                    f"<html><head><title>{title}</title></head>"
                    f"<body><main>{title}</main></body></html>"
                ).encode()
                return FetchedResponse(
                    url,
                    url,
                    200,
                    {"content-type": "text/html; charset=utf-8"},
                    (),
                    body,
                )
            finally:
                self.active_page_fetches -= 1

    concurrent = TrackingCrawler(
        AuditConfig(max_pages=3, max_concurrency=3, crawl_delay_seconds=0),
        OutputStore(tmp_path / "concurrent"),
    )
    concurrent_site, _ = asyncio.run(concurrent.crawl("https://example.com/"))
    sequential = TrackingCrawler(
        AuditConfig(max_pages=3, max_concurrency=1, crawl_delay_seconds=0),
        OutputStore(tmp_path / "sequential"),
    )
    sequential_site, _ = asyncio.run(sequential.crawl("https://example.com/"))

    expected_urls = [
        "https://example.com/",
        "https://example.com/a",
        "https://example.com/b",
    ]
    assert concurrent.max_active_page_fetches == 3
    assert sequential.max_active_page_fetches == 1
    assert [page.url for page in concurrent_site.pages] == expected_urls
    assert concurrent_site.pages == sequential_site.pages
