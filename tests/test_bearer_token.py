"""A bf1 bearer token carries the API key, client id and org; any other token is the API key."""

import base64
import json

import pytest

from src.main import _decode_bearer_token


def _bf1(raw: bytes) -> str:
    """A bf1 token over `raw`, unpadded base64url as the frontend emits it."""
    return "bf1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def test_a_composite_token_yields_key_client_and_org():
    token = _bf1(json.dumps({"k": "test-key", "c": "test-client", "o": "urn:test:org"}).encode())

    assert _decode_bearer_token(token) == ("test-key", "test-client", "urn:test:org")


def test_a_composite_token_without_an_org_yields_an_empty_org():
    token = _bf1(json.dumps({"k": "test-key", "c": "test-client"}).encode())

    assert _decode_bearer_token(token) == ("test-key", "test-client", "")


def test_a_plain_token_is_the_api_key():
    assert _decode_bearer_token("test-key") == ("test-key", "", "")


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("bf1.a", id="truncated base64"),
        pytest.param("bf1.tést", id="not ascii"),
        pytest.param(_bf1(b"\xff\xfe"), id="not utf-8"),
        pytest.param(_bf1(b"not json"), id="not json"),
        pytest.param(_bf1(b'["test-key"]'), id="json array"),
        pytest.param(_bf1(b"null"), id="json null"),
        pytest.param(_bf1(b"[" * 100_000), id="nested past the recursion limit"),
    ],
)
def test_a_malformed_composite_token_is_the_api_key(token):
    assert _decode_bearer_token(token) == (token, "", "")
