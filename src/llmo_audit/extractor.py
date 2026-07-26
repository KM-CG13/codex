from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

import extruct
import trafilatura
from lxml import etree, html

from .models import (
    ExtractedPage,
    Heading,
    Link,
    PageSnapshot,
    StructuredDataBlock,
)
from .urls import is_in_scope, normalize_url

_SPACE_RE = re.compile(r"\s+")
_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([^;\"'\s]+)", re.IGNORECASE)
_META_CHARSET_RE = re.compile(
    rb"<meta\b[^>]*\bcharset\s*=\s*[\"']?\s*([a-zA-Z0-9._-]+)",
    re.IGNORECASE,
)
_META_HTTP_EQUIV_RE = re.compile(
    rb"<meta\b[^>]*\bcontent\s*=\s*[\"'][^\"']*charset\s*=\s*([a-zA-Z0-9._-]+)",
    re.IGNORECASE,
)
_META_NAME_XPATH = (
    "//meta[translate(@name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
    "'abcdefghijklmnopqrstuvwxyz')=$name]/@content"
)
_META_PROPERTY_XPATH = (
    "//meta[translate(@property, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
    "'abcdefghijklmnopqrstuvwxyz')=$name]/@content"
)


def normalize_whitespace(value: str | None) -> str:
    return _SPACE_RE.sub(" ", value or "").strip()


def _first(values: Iterable[str]) -> str | None:
    for value in values:
        normalized = normalize_whitespace(value)
        if normalized:
            return normalized
    return None


def decode_html(body: bytes, content_type: str | None) -> tuple[str, str | None]:
    candidates: list[str] = []
    if content_type:
        match = _CHARSET_RE.search(content_type)
        if match:
            candidates.append(match.group(1))
    header = body[:8192]
    for pattern in (_META_CHARSET_RE, _META_HTTP_EQUIV_RE):
        match = pattern.search(header)
        if match:
            candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates.extend(["utf-8-sig", "utf-8", "cp932", "euc-jp"])
    seen: set[str] = set()
    for encoding in candidates:
        if encoding.lower() in seen:
            continue
        seen.add(encoding.lower())
        try:
            return body.decode(encoding), None
        except (LookupError, UnicodeDecodeError):
            continue
    warning = "Unable to determine encoding; used UTF-8 replacement"
    return body.decode("utf-8", errors="replace"), warning


def discover_links(
    body: bytes,
    *,
    page_url: str,
    start_url: str,
    include_subdomains: bool,
    content_type: str | None,
) -> tuple[str, ...]:
    source, _ = decode_html(body, content_type)
    try:
        tree = html.fromstring(source, base_url=page_url)
    except (etree.ParserError, ValueError):
        return ()
    links: set[str] = set()
    for href in tree.xpath("//a[@href]/@href"):
        try:
            url = normalize_url(str(href), base_url=page_url)
        except (TypeError, ValueError):
            continue
        if is_in_scope(url, start_url, include_subdomains=include_subdomains):
            links.add(url)
    return tuple(sorted(links))


def _meta(tree: html.HtmlElement, name: str) -> str | None:
    by_name = tree.xpath(_META_NAME_XPATH, name=name.lower())
    if by_name:
        return _first(str(value) for value in by_name)
    by_property = tree.xpath(_META_PROPERTY_XPATH, name=name.lower())
    return _first(str(value) for value in by_property)


def _jsonld_blocks(tree: html.HtmlElement) -> list[StructuredDataBlock]:
    blocks: list[StructuredDataBlock] = []
    scripts = tree.xpath(
        "//script[contains("
        "translate(@type, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), "
        "'ld+json')]"
    )
    for script in scripts:
        raw = script.text or ""
        try:
            blocks.append(StructuredDataBlock(syntax="json-ld", data=json.loads(raw)))
        except json.JSONDecodeError as exc:
            blocks.append(
                StructuredDataBlock(
                    syntax="json-ld",
                    parse_error=f"{exc.msg} at line {exc.lineno}, column {exc.colno}",
                )
            )
    return blocks


def _other_structured_data(source: str, url: str) -> list[StructuredDataBlock]:
    blocks: list[StructuredDataBlock] = []
    try:
        extracted = extruct.extract(
            source,
            base_url=url,
            syntaxes=["microdata", "rdfa", "opengraph"],
            uniform=True,
        )
    except Exception as exc:  # third-party parser failures become evidence, not scan failures
        return [
            StructuredDataBlock(
                syntax="embedded-metadata",
                parse_error=f"{type(exc).__name__}: {exc}",
            )
        ]
    for syntax in ("microdata", "rdfa", "opengraph"):
        data = extracted.get(syntax)
        if data:
            blocks.append(StructuredDataBlock(syntax=syntax, data=data))
    return blocks


def _structured_types(blocks: Iterable[StructuredDataBlock]) -> tuple[str, ...]:
    found: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            item_type = value.get("@type")
            if isinstance(item_type, str):
                found.add(item_type)
            elif isinstance(item_type, list):
                found.update(str(item) for item in item_type)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for block in blocks:
        if block.data is not None:
            visit(block.data)
    return tuple(sorted(found))


def _structured_property(
    blocks: Iterable[StructuredDataBlock],
    property_name: str,
) -> str | None:
    found: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if property_name in value:
                candidate = value[property_name]
                if isinstance(candidate, str):
                    found.append(candidate)
                elif isinstance(candidate, dict):
                    name = candidate.get("name")
                    if isinstance(name, str):
                        found.append(name)
                elif isinstance(candidate, list):
                    for item in candidate:
                        if isinstance(item, str):
                            found.append(item)
                        elif isinstance(item, dict) and isinstance(item.get("name"), str):
                            found.append(item["name"])
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for block in blocks:
        if block.data is not None:
            visit(block.data)
    return _first(found)


def extract_page(
    snapshot: PageSnapshot,
    body: bytes,
    *,
    start_url: str,
    include_subdomains: bool = False,
) -> ExtractedPage:
    content_type = snapshot.headers.get("content-type")
    source, encoding_warning = decode_html(body, content_type)
    warnings: list[str] = []
    if encoding_warning:
        warnings.append(encoding_warning)

    try:
        parser = html.HTMLParser(recover=True, no_network=True, remove_comments=False)
        tree = html.fromstring(source, base_url=snapshot.final_url, parser=parser)
    except (etree.ParserError, ValueError) as exc:
        empty_hash = hashlib.sha256(b"").hexdigest()
        return ExtractedPage(
            url=snapshot.final_url,
            requested_url=snapshot.requested_url,
            status_code=snapshot.status_code,
            headers=snapshot.headers,
            redirect_history=snapshot.redirect_history,
            source_sha256=snapshot.body_sha256,
            normalized_content_sha256=empty_hash,
            extraction_warnings=(f"HTML parse failed: {exc}",),
        )

    title = _first(str(value) for value in tree.xpath("//title/text()"))
    description = _meta(tree, "description")
    language = _first([str(value) for value in tree.xpath("/html/@lang")])

    canonical_urls: set[str] = set()
    for value in tree.xpath(
        "//link[contains(concat(' ', normalize-space(@rel), ' '), ' canonical ')]/@href"
    ):
        try:
            canonical_urls.add(normalize_url(str(value), base_url=snapshot.final_url))
        except ValueError:
            warnings.append(f"Invalid canonical URL: {value}")

    robots_directives: set[str] = set()
    for meta_name in ("robots", "googlebot", "bingbot", "oai-searchbot"):
        value = _meta(tree, meta_name)
        if value:
            robots_directives.update(
                directive.strip().lower()
                for directive in re.split(r"[,;]", value)
                if directive.strip()
            )
    x_robots = snapshot.headers.get("x-robots-tag")
    if x_robots:
        robots_directives.update(
            directive.strip().lower()
            for directive in re.split(r"[,;]", x_robots)
            if directive.strip()
        )

    headings = tuple(
        Heading(level=int(element.tag[1]), text=normalize_whitespace(element.text_content()))
        for element in tree.xpath("//h1|//h2|//h3|//h4|//h5|//h6")
        if normalize_whitespace(element.text_content())
    )

    links_by_url: dict[str, Link] = {}
    for element in tree.xpath("//a[@href]"):
        href = element.get("href")
        try:
            link_url = normalize_url(href, base_url=snapshot.final_url)
        except (TypeError, ValueError):
            continue
        rel = tuple(sorted(set((element.get("rel") or "").lower().split())))
        links_by_url.setdefault(
            link_url,
            Link(
                url=link_url,
                text=normalize_whitespace(element.text_content()),
                rel=rel,
                internal=is_in_scope(
                    link_url,
                    start_url,
                    include_subdomains=include_subdomains,
                ),
            ),
        )

    body_text = normalize_whitespace(tree.text_content())
    try:
        main_text = normalize_whitespace(
            trafilatura.extract(
                source,
                url=snapshot.final_url,
                include_comments=False,
                include_tables=True,
                favor_recall=True,
            )
        )
    except Exception as exc:
        warnings.append(f"Main-content extraction failed: {type(exc).__name__}: {exc}")
        main_text = ""
    if not main_text:
        main_nodes = tree.xpath("//main|//article")
        main_text = normalize_whitespace(" ".join(node.text_content() for node in main_nodes))

    author = _meta(tree, "author") or _meta(tree, "article:author")
    published_at = _meta(tree, "article:published_time") or _first(
        str(value) for value in tree.xpath("//time[@datetime]/@datetime")
    )
    modified_at = _meta(tree, "article:modified_time")
    try:
        metadata = trafilatura.extract_metadata(tree, default_url=snapshot.final_url)
        if metadata is not None:
            author = author or normalize_whitespace(getattr(metadata, "author", None)) or None
            published_at = published_at or getattr(metadata, "date", None)
    except Exception as exc:
        warnings.append(f"Metadata extraction failed: {type(exc).__name__}: {exc}")

    structured_data = _jsonld_blocks(tree)
    structured_data.extend(_other_structured_data(source, snapshot.final_url))
    structured_types = _structured_types(structured_data)
    author = author or _structured_property(structured_data, "author")
    published_at = published_at or _structured_property(structured_data, "datePublished")
    modified_at = modified_at or _structured_property(structured_data, "dateModified")
    og_type = _meta(tree, "og:type")
    page_type = structured_types[0] if structured_types else og_type

    normalized_content = normalize_whitespace(main_text or body_text)
    normalized_hash = hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()
    return ExtractedPage(
        url=snapshot.final_url,
        requested_url=snapshot.requested_url,
        status_code=snapshot.status_code,
        headers=dict(sorted(snapshot.headers.items())),
        redirect_history=snapshot.redirect_history,
        source_sha256=snapshot.body_sha256,
        normalized_content_sha256=normalized_hash,
        title=title,
        description=description,
        canonical_urls=tuple(sorted(canonical_urls)),
        robots_directives=tuple(sorted(robots_directives)),
        language=language,
        headings=headings,
        links=tuple(sorted(links_by_url.values(), key=lambda item: item.url)),
        main_text=main_text,
        body_text=body_text,
        author=author,
        published_at=published_at,
        modified_at=modified_at,
        page_type=page_type,
        structured_data=tuple(structured_data),
        extraction_warnings=tuple(sorted(set(warnings))),
    )
