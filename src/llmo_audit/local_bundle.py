from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field, model_validator

from .config import AuditConfig
from .extractor import extract_page
from .models import FetchError, FrozenModel, PageSnapshot, RedirectHop, SiteContext
from .storage import OutputStore
from .urls import is_in_scope, normalize_url

LOCAL_BUNDLE_SCHEMA_VERSION = "1.0"


class LocalBundlePage(FrozenModel):
    file: str
    requested_url: str
    final_url: str | None = None
    status_code: int = Field(default=200, ge=100, le=599)
    headers: dict[str, str] = Field(default_factory=dict)
    redirect_history: tuple[RedirectHop, ...] = ()


class LocalBundleManifest(FrozenModel):
    schema_version: str = LOCAL_BUNDLE_SCHEMA_VERSION
    start_url: str
    pages: tuple[LocalBundlePage, ...]
    robots_url: str | None = None
    robots_text: str | None = None
    robots_file: str | None = None
    sitemap_urls: tuple[str, ...] = ()
    fetch_errors: tuple[FetchError, ...] = ()

    @model_validator(mode="after")
    def validate_robots_source(self) -> LocalBundleManifest:
        if self.robots_text is not None and self.robots_file is not None:
            raise ValueError("Specify either robots_text or robots_file, not both")
        return self


def _resolve_local_file(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    if candidate == root or root not in candidate.parents:
        raise ValueError(f"Bundle file escapes its directory: {relative}")
    if not candidate.is_file():
        raise ValueError(f"Bundle file does not exist: {relative}")
    return candidate


def _normalized_headers(headers: dict[str, str]) -> dict[str, str]:
    normalized = {
        str(name).strip().lower(): str(value).strip()
        for name, value in headers.items()
        if str(name).strip()
    }
    normalized.setdefault("content-type", "text/html; charset=utf-8")
    return dict(sorted(normalized.items()))


def _normalize_redirects(
    history: tuple[RedirectHop, ...],
) -> tuple[RedirectHop, ...]:
    normalized: list[RedirectHop] = []
    for hop in history:
        if not 300 <= hop.status_code <= 399:
            raise ValueError(f"Redirect history contains non-redirect status: {hop.status_code}")
        url = normalize_url(hop.url)
        location = normalize_url(hop.location, base_url=url) if hop.location is not None else None
        normalized.append(
            RedirectHop(
                url=url,
                status_code=hop.status_code,
                location=location,
            )
        )
    return tuple(normalized)


def _normalize_fetch_errors(
    errors: tuple[FetchError, ...],
) -> tuple[FetchError, ...]:
    return tuple(
        sorted(
            (error.model_copy(update={"url": normalize_url(error.url)}) for error in errors),
            key=lambda error: (error.url, error.code, error.message),
        )
    )


def load_local_bundle(
    manifest_path: Path,
    *,
    output: OutputStore,
    config: AuditConfig,
    captured_at: datetime | None = None,
) -> tuple[SiteContext, tuple[PageSnapshot, ...]]:
    manifest_path = manifest_path.resolve()
    try:
        manifest = LocalBundleManifest.model_validate_json(
            manifest_path.read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"Unable to read local bundle: {manifest_path}") from exc
    if manifest.schema_version != LOCAL_BUNDLE_SCHEMA_VERSION:
        raise ValueError(f"Unsupported local bundle schema_version: {manifest.schema_version}")
    if not manifest.pages:
        raise ValueError("Local bundle contains no pages")
    if len(manifest.pages) > config.max_pages:
        raise ValueError(
            f"Local bundle has {len(manifest.pages)} pages, exceeding max_pages={config.max_pages}"
        )

    root = manifest_path.parent
    start_url = normalize_url(
        manifest.start_url,
        strip_tracking_parameters=config.strip_tracking_parameters,
    )
    timestamp = captured_at or datetime.now(UTC)
    pages = []
    snapshots: list[PageSnapshot] = []
    requested_urls: set[str] = set()
    final_urls: set[str] = set()
    for definition in manifest.pages:
        requested_url = normalize_url(
            definition.requested_url,
            base_url=start_url,
            strip_tracking_parameters=config.strip_tracking_parameters,
        )
        final_url = normalize_url(
            definition.final_url or requested_url,
            base_url=requested_url,
            strip_tracking_parameters=config.strip_tracking_parameters,
        )
        for label, url in (("requested", requested_url), ("final", final_url)):
            if not is_in_scope(
                url,
                start_url,
                include_subdomains=config.include_subdomains,
            ):
                raise ValueError(f"Bundle {label} URL is outside site scope: {url}")
        if requested_url in requested_urls:
            raise ValueError(f"Duplicate requested URL in bundle: {requested_url}")
        if final_url in final_urls:
            raise ValueError(f"Duplicate final URL in bundle: {final_url}")
        requested_urls.add(requested_url)
        final_urls.add(final_url)

        source = _resolve_local_file(root, definition.file)
        body = source.read_bytes()
        if len(body) > config.max_response_bytes:
            raise ValueError(f"Bundle page exceeds max_response_bytes: {definition.file}")
        digest, snapshot_path = output.save_snapshot(body)
        snapshot = PageSnapshot(
            requested_url=requested_url,
            final_url=final_url,
            status_code=definition.status_code,
            headers=_normalized_headers(definition.headers),
            redirect_history=_normalize_redirects(definition.redirect_history),
            body_sha256=digest,
            body_size=len(body),
            snapshot_path=snapshot_path,
            fetched_at=timestamp,
        )
        snapshots.append(snapshot)
        pages.append(
            extract_page(
                snapshot,
                body,
                start_url=start_url,
                include_subdomains=config.include_subdomains,
            )
        )

    robots_text = manifest.robots_text
    if manifest.robots_file is not None:
        robots_text = _resolve_local_file(root, manifest.robots_file).read_text(encoding="utf-8")
    robots_url = (
        normalize_url(manifest.robots_url, base_url=start_url) if manifest.robots_url else None
    )
    sitemap_urls = tuple(
        sorted(
            {
                normalize_url(
                    url,
                    base_url=start_url,
                    strip_tracking_parameters=config.strip_tracking_parameters,
                )
                for url in manifest.sitemap_urls
            }
        )
    )
    ordered_pages = tuple(sorted(pages, key=lambda page: (page.url, page.requested_url)))
    ordered_snapshots = tuple(
        sorted(
            snapshots,
            key=lambda snapshot: (snapshot.final_url, snapshot.requested_url),
        )
    )
    return (
        SiteContext(
            start_url=start_url,
            pages=ordered_pages,
            robots_url=robots_url,
            robots_text=robots_text,
            sitemap_urls=sitemap_urls,
            fetch_errors=_normalize_fetch_errors(manifest.fetch_errors),
        ),
        ordered_snapshots,
    )


def _directory_url(root: Path, source: Path, base_url: str) -> str:
    relative = source.relative_to(root)
    if relative.name.lower() in {"index.html", "index.htm"}:
        url_path = relative.parent.as_posix()
        value = f"{url_path}/" if url_path != "." else "./"
    else:
        value = relative.with_suffix("").as_posix()
    return normalize_url(value, base_url=base_url)


def load_local_directory(
    directory: Path,
    *,
    base_url: str,
    output: OutputStore,
    config: AuditConfig,
    captured_at: datetime | None = None,
) -> tuple[SiteContext, tuple[PageSnapshot, ...]]:
    directory = directory.resolve()
    if not directory.is_dir():
        raise ValueError(f"Local HTML directory does not exist: {directory}")
    if output.root == directory or directory in output.root.parents:
        raise ValueError("Output directory must be outside the recursively scanned HTML directory")
    normalized_base = normalize_url(base_url)
    if not normalized_base.endswith("/"):
        normalized_base = f"{normalized_base}/"
    sources = tuple(
        sorted(
            (
                path
                for path in directory.rglob("*")
                if path.is_file() and path.suffix.lower() in {".html", ".htm"}
            ),
            key=lambda path: path.relative_to(directory).as_posix(),
        )
    )
    if not sources:
        raise ValueError(f"No HTML files found in directory: {directory}")
    root_index = any(
        source.parent == directory and source.name.lower() in {"index.html", "index.htm"}
        for source in sources
    )
    if not root_index:
        raise ValueError("Directory mode requires index.html or index.htm at the directory root")
    definitions = tuple(
        LocalBundlePage(
            file=source.relative_to(directory).as_posix(),
            requested_url=_directory_url(directory, source, normalized_base),
        )
        for source in sources
    )
    generated_manifest = LocalBundleManifest(
        start_url=normalized_base,
        pages=definitions,
    )

    if len(definitions) > config.max_pages:
        raise ValueError(
            f"Local directory has {len(definitions)} pages, exceeding max_pages={config.max_pages}"
        )
    timestamp = captured_at or datetime.now(UTC)
    pages = []
    snapshots = []
    seen_urls: set[str] = set()
    for definition in generated_manifest.pages:
        url = normalize_url(definition.requested_url)
        if url in seen_urls:
            raise ValueError(f"Multiple HTML files map to the same URL: {url}")
        seen_urls.add(url)
        source = _resolve_local_file(directory, definition.file)
        body = source.read_bytes()
        if len(body) > config.max_response_bytes:
            raise ValueError(f"Directory page exceeds max_response_bytes: {definition.file}")
        digest, snapshot_path = output.save_snapshot(body)
        snapshot = PageSnapshot(
            requested_url=url,
            final_url=url,
            status_code=200,
            headers={"content-type": "text/html; charset=utf-8"},
            body_sha256=digest,
            body_size=len(body),
            snapshot_path=snapshot_path,
            fetched_at=timestamp,
        )
        snapshots.append(snapshot)
        pages.append(
            extract_page(
                snapshot,
                body,
                start_url=normalized_base,
                include_subdomains=config.include_subdomains,
            )
        )
    return (
        SiteContext(
            start_url=normalized_base,
            pages=tuple(sorted(pages, key=lambda page: page.url)),
        ),
        tuple(sorted(snapshots, key=lambda snapshot: snapshot.final_url)),
    )
