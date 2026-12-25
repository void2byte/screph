"""Evidence facts must not keep credentials that are part of a URL."""

import pytest

from capability_registry.contracts import CapabilityEvidence


def fact(value):
    return CapabilityEvidence("synthetic", {"detail": value}).facts["detail"]


def test_plain_url_keeps_only_scheme_host_port_and_path():
    value = "https://user:pass@example.test:8443/models?token=abc#part"
    assert fact(value) == "https://example.test:8443/models"


def test_url_nested_in_query_is_dropped_with_the_query():
    value = "https://example.test/login?next=https://user:pass@other.test/"
    assert fact(value) == "https://example.test/login"


@pytest.mark.parametrize("value", [
    "request to https://user:pass@example.test/models failed",
    "error: https://user:pass@example.test/models",
    "url=https://user:pass@example.test/models",
    "https://example.test/a https://user:pass@other.test/b",
    "https://example.test, https://user:pass@other.test",
])
def test_url_inside_other_text_does_not_expose_credentials(value):
    assert fact(value) == "<url-redacted>"


def test_text_without_url_is_unchanged():
    assert fact("detect model is missing") == "detect model is missing"
