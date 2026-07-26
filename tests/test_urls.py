from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from llmo_audit.urls import (
    UnsafeUrlError,
    is_in_scope,
    normalize_url,
    validate_resolved_addresses,
)


def test_normalize_url_removes_fragment_and_tracking_parameters() -> None:
    assert (
        normalize_url("HTTPS://Example.COM:443/a/../guide/?utm_source=x&b=2&a=1#top")
        == "https://example.com/guide/?a=1&b=2"
    )


def test_scope_is_host_specific_by_default() -> None:
    assert is_in_scope(
        "https://example.com/a",
        "https://example.com/",
        include_subdomains=False,
    )
    assert not is_in_scope(
        "https://docs.example.com/a",
        "https://example.com/",
        include_subdomains=False,
    )
    assert is_in_scope(
        "https://docs.example.com/a",
        "https://example.com/",
        include_subdomains=True,
    )


@given(st.sampled_from(["127.0.0.1", "10.0.0.1", "169.254.1.1", "::1"]))
def test_private_addresses_are_rejected(address: str) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_resolved_addresses([address])


def test_url_normalization_is_idempotent() -> None:
    url = "https://example.com/a/b/?z=2&a=1"
    assert normalize_url(normalize_url(url)) == normalize_url(url)
