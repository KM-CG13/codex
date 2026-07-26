from __future__ import annotations

import ipaddress
import posixpath
import socket
from collections.abc import Iterable
from urllib.parse import (
    parse_qsl,
    quote,
    urlencode,
    urljoin,
    urlsplit,
    urlunsplit,
)

import tldextract

_TLD_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())
_TRACKING_PARAMETERS = {
    "fbclid",
    "gclid",
    "msclkid",
    "yclid",
    "_ga",
    "_gl",
}


class UnsafeUrlError(ValueError):
    pass


def normalize_url(
    value: str,
    *,
    base_url: str | None = None,
    strip_tracking_parameters: bool = True,
) -> str:
    joined = urljoin(base_url, value) if base_url else value
    parts = urlsplit(joined.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parts.scheme or '(missing)'}")
    if not parts.hostname:
        raise ValueError("URL has no host")

    host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    port = parts.port
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = host
    else:
        netloc = f"{host}:{port}"

    path = parts.path or "/"
    had_trailing_slash = path.endswith("/")
    path = posixpath.normpath(path)
    if not path.startswith("/"):
        path = f"/{path}"
    if had_trailing_slash and path != "/":
        path = f"{path}/"
    path = quote(path, safe="/:@!$&'()*+,;=-._~%")

    query_items = parse_qsl(parts.query, keep_blank_values=True)
    if strip_tracking_parameters:
        query_items = [
            (key, value)
            for key, value in query_items
            if key.lower() not in _TRACKING_PARAMETERS and not key.lower().startswith("utm_")
        ]
    query = urlencode(sorted(query_items), doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def registrable_domain(url: str) -> str:
    parts = urlsplit(url)
    extracted = _TLD_EXTRACT(parts.hostname or "")
    return extracted.top_domain_under_public_suffix or (parts.hostname or "").lower()


def is_in_scope(candidate: str, start_url: str, *, include_subdomains: bool) -> bool:
    candidate_host = (urlsplit(candidate).hostname or "").lower()
    start_host = (urlsplit(start_url).hostname or "").lower()
    if include_subdomains:
        return registrable_domain(candidate) == registrable_domain(start_url)
    return candidate_host == start_host


def is_html_content_type(content_type: str | None) -> bool:
    if not content_type:
        return True
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in {"text/html", "application/xhtml+xml"}


def validate_resolved_addresses(addresses: Iterable[str]) -> None:
    found = False
    for address in addresses:
        found = True
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise UnsafeUrlError(f"URL resolves to a non-public address: {ip}")
    if not found:
        raise UnsafeUrlError("Host did not resolve to an address")


def validate_public_url(url: str) -> None:
    normalized = normalize_url(url, strip_tracking_parameters=False)
    parts = urlsplit(normalized)
    host = parts.hostname
    if host is None:
        raise UnsafeUrlError("URL has no host")
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        raise UnsafeUrlError("Localhost is not allowed")

    try:
        validate_resolved_addresses([host])
        return
    except ValueError:
        pass

    try:
        results = socket.getaddrinfo(
            host,
            parts.port or (443 if parts.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"Unable to resolve host: {host}") from exc
    validate_resolved_addresses(result[4][0] for result in results)
