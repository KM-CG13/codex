from __future__ import annotations

import asyncio
import heapq
import re
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from defusedxml import ElementTree
from protego import Protego

from .config import AuditConfig
from .extractor import discover_links, extract_page
from .models import ExtractedPage, FetchError, PageSnapshot, RedirectHop, SiteContext
from .storage import OutputStore
from .urls import (
    UnsafeUrlError,
    is_html_content_type,
    is_in_scope,
    normalize_url,
    validate_public_url,
)

_SITEMAP_RE = re.compile(r"^\s*sitemap\s*:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _content_length(headers: dict[str, str]) -> int | None:
    value = headers.get("content-length")
    if value:
        with suppress(ValueError):
            return int(value)
    return None


class FetchFailure(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FetchedResponse:
    requested_url: str
    final_url: str
    status_code: int
    headers: dict[str, str]
    history: tuple[RedirectHop, ...]
    body: bytes


@dataclass(frozen=True)
class PreviousAnalysis:
    context: SiteContext
    snapshots: tuple[PageSnapshot, ...]
    store: OutputStore


@dataclass(frozen=True)
class CrawlStats:
    network_requests: int = 0
    reused_pages: int = 0
    changed_pages: int = 0
    not_modified_pages: int = 0


def load_previous_analysis(analysis_directory: Path) -> PreviousAnalysis:
    analysis_directory = analysis_directory.resolve()
    context_path = analysis_directory / "site-context.json"
    snapshots_path = analysis_directory / "snapshots.jsonl"
    for required in (context_path, snapshots_path):
        if not required.exists():
            raise ValueError(f"Missing required previous analysis file: {required.name}")
    context = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = tuple(
        PageSnapshot.model_validate_json(line)
        for line in snapshots_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    return PreviousAnalysis(
        context=context,
        snapshots=snapshots,
        store=OutputStore(analysis_directory),
    )


class SiteCrawler:
    def __init__(
        self,
        config: AuditConfig,
        output: OutputStore,
        *,
        previous: PreviousAnalysis | None = None,
    ) -> None:
        self.config = config
        self.output = output
        self.previous = previous
        self._requests_by_host: Counter[str] = Counter()
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._last_request_started: dict[str, float] = {}
        self.last_stats = CrawlStats()
        self._previous_pages = (
            {page.url: page for page in previous.context.pages} if previous else {}
        )
        self._previous_snapshots: dict[str, PageSnapshot] = {}
        if previous:
            for snapshot in previous.snapshots:
                self._previous_snapshots[snapshot.final_url] = snapshot
                self._previous_snapshots.setdefault(snapshot.requested_url, snapshot)

    def _conditional_headers(self, url: str) -> dict[str, str]:
        snapshot = self._previous_snapshots.get(url)
        if snapshot is None or snapshot.requested_url != url or snapshot.final_url != url:
            return {}
        headers: dict[str, str] = {}
        if etag := snapshot.headers.get("etag"):
            headers["If-None-Match"] = etag
        if modified := snapshot.headers.get("last-modified"):
            headers["If-Modified-Since"] = modified
        return headers

    @staticmethod
    def _representation_headers(headers: dict[str, str]) -> tuple[str | None, ...]:
        return tuple(
            headers.get(name) for name in ("content-type", "x-robots-tag", "content-language")
        )

    def _can_reuse_page(
        self,
        previous_page: ExtractedPage | None,
        previous_snapshot: PageSnapshot | None,
        snapshot: PageSnapshot,
    ) -> bool:
        return bool(
            previous_page is not None
            and previous_snapshot is not None
            and previous_snapshot.body_sha256 == snapshot.body_sha256
            and previous_snapshot.status_code == snapshot.status_code
            and previous_snapshot.final_url == snapshot.final_url
            and self._representation_headers(previous_snapshot.headers)
            == self._representation_headers(snapshot.headers)
        )

    def _consume_request_budget(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if self._requests_by_host[host] >= self.config.max_requests_per_host:
            raise FetchFailure(
                "request_budget_exceeded",
                (
                    f"Request budget of {self.config.max_requests_per_host} "
                    f"was exhausted for host {host}"
                ),
            )
        self._requests_by_host[host] += 1

    async def _wait_for_request_slot(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            loop = asyncio.get_running_loop()
            last_started = self._last_request_started.get(host)
            if last_started is not None and self.config.crawl_delay_seconds:
                remaining = self.config.crawl_delay_seconds - (loop.time() - last_started)
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_request_started[host] = loop.time()

    async def _retry_delay(self, attempt: int, retry_after: str | None = None) -> None:
        delay = self.config.retry_backoff_seconds * (2**attempt)
        if retry_after:
            with suppress(ValueError):
                delay = max(delay, min(float(retry_after), 60.0))
        if delay:
            await asyncio.sleep(delay)

    async def _ensure_safe(self, url: str) -> None:
        try:
            await asyncio.to_thread(validate_public_url, url)
        except UnsafeUrlError as exc:
            raise FetchFailure("unsafe_url", str(exc)) from exc

    async def _fetch(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        request_headers: dict[str, str] | None = None,
    ) -> FetchedResponse:
        requested_url = url
        current = url
        history: list[RedirectHop] = []
        for _ in range(self.config.max_redirects + 1):
            await self._ensure_safe(current)
            retry_attempt = 0
            while True:
                self._consume_request_budget(current)
                await self._wait_for_request_slot(current)
                try:
                    headers_for_request = request_headers if current == requested_url else None
                    async with client.stream(
                        "GET",
                        current,
                        follow_redirects=False,
                        headers=headers_for_request,
                    ) as response:
                        headers = {
                            key.lower(): value.strip() for key, value in response.headers.items()
                        }
                        if (
                            response.status_code in _RETRYABLE_STATUS_CODES
                            and retry_attempt < self.config.retry_attempts
                        ):
                            await self._retry_delay(
                                retry_attempt,
                                response.headers.get("retry-after"),
                            )
                            retry_attempt += 1
                            continue

                        location = response.headers.get("location")
                        if response.is_redirect and location:
                            next_url = normalize_url(
                                urljoin(str(response.url), location),
                                strip_tracking_parameters=self.config.strip_tracking_parameters,
                            )
                            history.append(
                                RedirectHop(
                                    url=str(response.url),
                                    status_code=response.status_code,
                                    location=next_url,
                                )
                            )
                            current = next_url
                            break

                        declared_size = _content_length(headers)
                        if (
                            declared_size is not None
                            and declared_size > self.config.max_response_bytes
                        ):
                            raise FetchFailure(
                                "response_too_large",
                                f"Content-Length exceeds {self.config.max_response_bytes} bytes",
                            )
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > self.config.max_response_bytes:
                                raise FetchFailure(
                                    "response_too_large",
                                    f"Response exceeds {self.config.max_response_bytes} bytes",
                                )
                            chunks.append(chunk)
                        return FetchedResponse(
                            requested_url=requested_url,
                            final_url=normalize_url(
                                str(response.url),
                                strip_tracking_parameters=self.config.strip_tracking_parameters,
                            ),
                            status_code=response.status_code,
                            headers=headers,
                            history=tuple(history),
                            body=b"".join(chunks),
                        )
                except FetchFailure:
                    raise
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if retry_attempt < self.config.retry_attempts:
                        await self._retry_delay(retry_attempt)
                        retry_attempt += 1
                        continue
                    code = "timeout" if isinstance(exc, httpx.TimeoutException) else "http_error"
                    raise FetchFailure(code, str(exc)) from exc
                except httpx.HTTPError as exc:
                    raise FetchFailure("http_error", str(exc)) from exc
        raise FetchFailure(
            "too_many_redirects",
            f"More than {self.config.max_redirects} redirects",
        )

    async def _load_robots(
        self,
        client: httpx.AsyncClient,
        start_url: str,
    ) -> tuple[str | None, str | None, tuple[str, ...], list[FetchError]]:
        origin = httpx.URL(start_url).copy_with(path="/", query=None, fragment=None)
        robots_url = str(origin.join("robots.txt"))
        errors: list[FetchError] = []
        try:
            response = await self._fetch(client, robots_url)
        except FetchFailure as exc:
            errors.append(FetchError(url=robots_url, code=exc.code, message=str(exc)))
            return robots_url, None, (), errors
        if response.status_code >= 400:
            return robots_url, None, (), errors
        text = response.body.decode("utf-8", errors="replace")
        sitemap_urls: set[str] = set()
        for match in _SITEMAP_RE.finditer(text):
            try:
                sitemap_urls.add(normalize_url(match.group(1), base_url=robots_url))
            except ValueError:
                continue
        return robots_url, text, tuple(sorted(sitemap_urls)), errors

    async def _load_sitemap_urls(
        self,
        client: httpx.AsyncClient,
        sitemap_urls: tuple[str, ...],
        start_url: str,
    ) -> tuple[tuple[str, ...], list[FetchError]]:
        candidates = list(sitemap_urls)
        if not candidates:
            origin = httpx.URL(start_url).copy_with(path="/", query=None, fragment=None)
            candidates.append(str(origin.join("sitemap.xml")))

        page_urls: set[str] = set()
        errors: list[FetchError] = []
        seen_sitemaps: set[str] = set()
        sitemap_page_limit = min(10_000, self.config.max_pages * 10)
        while candidates and len(seen_sitemaps) < 20 and len(page_urls) < sitemap_page_limit:
            sitemap_url = candidates.pop(0)
            if sitemap_url in seen_sitemaps:
                continue
            seen_sitemaps.add(sitemap_url)
            try:
                response = await self._fetch(client, sitemap_url)
                if response.status_code >= 400:
                    continue
                root = ElementTree.fromstring(response.body)
            except (FetchFailure, ElementTree.ParseError) as exc:
                code = exc.code if isinstance(exc, FetchFailure) else "invalid_sitemap"
                errors.append(FetchError(url=sitemap_url, code=code, message=str(exc)))
                continue

            namespace = ""
            if root.tag.startswith("{"):
                namespace = root.tag.split("}", 1)[0] + "}"
            if root.tag.endswith("sitemapindex"):
                for loc in root.findall(f".//{namespace}sitemap/{namespace}loc"):
                    if loc.text:
                        try:
                            candidates.append(normalize_url(loc.text.strip()))
                        except ValueError:
                            continue
            else:
                for loc in root.findall(f".//{namespace}url/{namespace}loc"):
                    if not loc.text:
                        continue
                    try:
                        page_url = normalize_url(
                            loc.text.strip(),
                            strip_tracking_parameters=self.config.strip_tracking_parameters,
                        )
                    except ValueError:
                        continue
                    if is_in_scope(
                        page_url,
                        start_url,
                        include_subdomains=self.config.include_subdomains,
                    ):
                        page_urls.add(page_url)
                        if len(page_urls) >= sitemap_page_limit:
                            break
        return tuple(sorted(page_urls)), errors

    async def crawl(self, start_url: str) -> tuple[SiteContext, tuple[PageSnapshot, ...]]:
        self._requests_by_host.clear()
        self._host_locks.clear()
        self._last_request_started.clear()
        self.last_stats = CrawlStats()
        start_url = normalize_url(
            start_url,
            strip_tracking_parameters=self.config.strip_tracking_parameters,
        )
        timeout = httpx.Timeout(self.config.request_timeout_seconds)
        limits = httpx.Limits(
            max_connections=max(2, self.config.max_concurrency),
            max_keepalive_connections=max(1, self.config.max_concurrency),
        )
        snapshots: list[PageSnapshot] = []
        pages = []
        errors: list[FetchError] = []
        reused_pages = 0
        changed_pages = 0
        not_modified_pages = 0
        async with httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            headers={"User-Agent": self.config.user_agent, "Accept": "text/html,*/*;q=0.8"},
            trust_env=False,
        ) as client:
            robots_url, robots_text, declared_sitemaps, robots_errors = await self._load_robots(
                client, start_url
            )
            errors.extend(robots_errors)
            sitemap_page_urls, sitemap_errors = await self._load_sitemap_urls(
                client,
                declared_sitemaps,
                start_url,
            )
            errors.extend(sitemap_errors)
            robots = Protego.parse(robots_text or "")

            queue: list[str] = []
            queued: set[str] = set()

            def enqueue(url: str) -> None:
                if url in queued:
                    return
                if not is_in_scope(
                    url,
                    start_url,
                    include_subdomains=self.config.include_subdomains,
                ):
                    return
                queued.add(url)
                heapq.heappush(queue, url)

            enqueue(start_url)
            for sitemap_url in sitemap_page_urls:
                enqueue(sitemap_url)

            def process_response(url: str, response: FetchedResponse) -> None:
                nonlocal reused_pages, changed_pages, not_modified_pages
                previous_snapshot = self._previous_snapshots.get(url)
                response_body = response.body
                effective_status = response.status_code
                effective_headers = response.headers
                effective_final_url = response.final_url
                effective_history = response.history
                if response.status_code == 304:
                    if previous_snapshot is None or self.previous is None:
                        errors.append(
                            FetchError(
                                url=url,
                                code="invalid_not_modified",
                                message="Received 304 without a reusable previous snapshot",
                            )
                        )
                        return
                    response_body = self.previous.store.load_snapshot(
                        previous_snapshot.snapshot_path
                    )
                    effective_status = previous_snapshot.status_code
                    effective_headers = {
                        **previous_snapshot.headers,
                        **response.headers,
                    }
                    effective_final_url = previous_snapshot.final_url
                    effective_history = previous_snapshot.redirect_history
                    not_modified_pages += 1

                digest, relative_path = self.output.save_snapshot(response_body)
                snapshot = PageSnapshot(
                    requested_url=response.requested_url,
                    final_url=effective_final_url,
                    status_code=effective_status,
                    headers=dict(sorted(effective_headers.items())),
                    redirect_history=effective_history,
                    body_sha256=digest,
                    body_size=len(response_body),
                    snapshot_path=relative_path,
                    fetched_at=datetime.now(UTC),
                )
                snapshots.append(snapshot)
                previous_page = self._previous_pages.get(snapshot.final_url)
                reusable = self._can_reuse_page(
                    previous_page,
                    previous_snapshot,
                    snapshot,
                )
                if reusable and previous_page is not None:
                    page = previous_page.model_copy(
                        update={
                            "requested_url": snapshot.requested_url,
                            "status_code": snapshot.status_code,
                            "headers": snapshot.headers,
                            "redirect_history": snapshot.redirect_history,
                            "source_sha256": snapshot.body_sha256,
                        }
                    )
                    reused_pages += 1
                else:
                    page = extract_page(
                        snapshot,
                        response_body,
                        start_url=start_url,
                        include_subdomains=self.config.include_subdomains,
                    )
                    changed_pages += 1
                pages.append(page)

                if snapshot.status_code < 400 and is_html_content_type(
                    snapshot.headers.get("content-type")
                ):
                    discovered_urls = (
                        tuple(link.url for link in page.internal_links)
                        if reusable
                        else discover_links(
                            response_body,
                            page_url=snapshot.final_url,
                            start_url=start_url,
                            include_subdomains=self.config.include_subdomains,
                            content_type=snapshot.headers.get("content-type"),
                        )
                    )
                    for discovered in discovered_urls:
                        enqueue(discovered)

            async def fetch_queued(
                url: str,
            ) -> tuple[str, FetchedResponse | None, FetchFailure | None]:
                try:
                    response = await self._fetch(
                        client,
                        url,
                        request_headers=self._conditional_headers(url),
                    )
                except FetchFailure as exc:
                    return url, None, exc
                return url, response, None

            visited: set[str] = set()
            while queue and len(snapshots) < self.config.max_pages:
                batch: list[str] = []
                remaining_capacity = self.config.max_pages - len(snapshots)
                while (
                    queue
                    and len(batch) < self.config.max_concurrency
                    and len(batch) < remaining_capacity
                ):
                    url = heapq.heappop(queue)
                    if url in visited:
                        continue
                    visited.add(url)
                    if self.config.obey_robots and not robots.can_fetch(
                        url, self.config.user_agent
                    ):
                        errors.append(
                            FetchError(
                                url=url,
                                code="robots_blocked",
                                message="Blocked for the audit crawler by robots.txt",
                            )
                        )
                        continue
                    batch.append(url)
                if not batch:
                    continue

                results = await asyncio.gather(*(fetch_queued(url) for url in batch))
                for url, response, failure in results:
                    if failure is not None:
                        errors.append(FetchError(url=url, code=failure.code, message=str(failure)))
                    elif response is not None:
                        process_response(url, response)

        context = SiteContext(
            start_url=start_url,
            pages=tuple(sorted(pages, key=lambda page: page.url)),
            robots_url=robots_url,
            robots_text=robots_text,
            sitemap_urls=sitemap_page_urls,
            fetch_errors=tuple(sorted(errors, key=lambda item: (item.url, item.code))),
        )
        self.last_stats = CrawlStats(
            network_requests=sum(self._requests_by_host.values()),
            reused_pages=reused_pages,
            changed_pages=changed_pages,
            not_modified_pages=not_modified_pages,
        )
        return context, tuple(sorted(snapshots, key=lambda item: item.final_url))


def load_local_html(
    path: Path,
    *,
    url: str,
    output: OutputStore,
) -> tuple[SiteContext, tuple[PageSnapshot, ...]]:
    body = path.read_bytes()
    url = normalize_url(url)
    digest, relative_path = output.save_snapshot(body)
    snapshot = PageSnapshot(
        requested_url=url,
        final_url=url,
        status_code=200,
        headers={"content-type": "text/html; charset=utf-8"},
        body_sha256=digest,
        body_size=len(body),
        snapshot_path=relative_path,
        fetched_at=datetime.now(UTC),
    )
    page = extract_page(snapshot, body, start_url=url)
    return SiteContext(start_url=url, pages=(page,)), (snapshot,)
