"""Every Brand API request names this server and the MCP client the call is served for."""

import asyncio
import json
from typing import ClassVar

import httpx
import pytest
from fastmcp import Client
from starlette.requests import Request

from src import main

SERVER_USER_AGENT = f"Brandfetch-MCP/{main.SERVER_VERSION}"
RealAsyncClient = httpx.AsyncClient


class _FakeAsyncClient:
    """Stands in for httpx.AsyncClient: records each request's headers and answers 200."""

    sent: ClassVar[list[dict]] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def _answer(self, method: str, url: str, headers: dict | None) -> httpx.Response:
        self.sent.append(headers or {})
        return httpx.Response(200, text="[]", request=httpx.Request(method, url))

    async def get(self, url, *, headers=None, params=None):
        return await self._answer("GET", url, headers)

    async def post(self, url, *, headers=None, json=None):
        return await self._answer("POST", url, headers)


@pytest.fixture
def brand_api(monkeypatch):
    _FakeAsyncClient.sent = []
    monkeypatch.setattr(main.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(main, "_publish_event", lambda name, payload: None)
    return _FakeAsyncClient


def _request_from(user_agent: bytes) -> Request:
    return Request({"type": "http", "headers": [(b"user-agent", user_agent)]})


def test_a_tool_call_over_http_carries_the_clients_user_agent_to_the_brand_api(brand_api):
    async def call():
        transport = httpx.ASGITransport(app=main.app)
        async with (
            main.app.router.lifespan_context(main.app),
            RealAsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            return await client.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": "Bearer test-key",
                    "User-Agent": "openai-mcp/1.0.0 (Codex)",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "get_brand_data", "arguments": {"identifier": "nike.com"}},
                },
            )

    response = asyncio.run(call())

    assert response.status_code == 200
    data = next(line for line in response.text.splitlines() if line.startswith("data: "))
    assert json.loads(data.removeprefix("data: "))["result"]["isError"] is False
    assert [headers["User-Agent"] for headers in brand_api.sent] == [
        f"{SERVER_USER_AGENT} openai-mcp/1.0.0 (Codex)"
    ]
    assert brand_api.sent[0]["Authorization"] == "Bearer test-key"


def test_a_keyless_search_names_the_server_when_there_is_no_http_request(brand_api):
    async def search():
        async with Client(main.mcp) as client:
            return await client.call_tool("brand_search", {"query": "nike"})

    result = asyncio.run(search())

    assert result.is_error is False
    assert brand_api.sent == [{"User-Agent": SERVER_USER_AGENT}]


def test_a_client_without_a_user_agent_leaves_the_servers_alone(monkeypatch):
    monkeypatch.setattr(main, "get_http_request", lambda: Request({"type": "http", "headers": []}))

    assert main._brand_api_user_agent() == SERVER_USER_AGENT


def test_bytes_a_header_cannot_carry_are_replaced(monkeypatch):
    monkeypatch.setattr(
        main, "get_http_request", lambda: _request_from(b"  agent\r\nx-injected: 1 \xe2\x9c\x93/2 ")
    )

    assert main._brand_api_user_agent() == f"{SERVER_USER_AGENT} agent x-injected: 1  /2"


def test_a_long_client_user_agent_is_cut(monkeypatch):
    monkeypatch.setattr(main, "get_http_request", lambda: _request_from(b"a" * 5000))

    assert main._brand_api_user_agent() == (
        f"{SERVER_USER_AGENT} {'a' * main.CLIENT_USER_AGENT_MAX_CHARS}"
    )
