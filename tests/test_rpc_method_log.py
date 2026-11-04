"""MCP_DEBUG_RPC logging names each /mcp call's method and never stands in the request's way."""

import asyncio

import pytest
from starlette.requests import Request
from starlette.responses import Response

from src.main import RpcMethodLogMiddleware


def _post_mcp(*messages: dict) -> Request:
    """A POST /mcp request whose ASGI receive channel yields `messages` in order."""
    pending = list(messages)

    async def receive():
        return pending.pop(0)

    scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": [], "query_string": b""}
    return Request(scope, receive)


def _body(raw: bytes) -> dict:
    return {"type": "http.request", "body": raw, "more_body": False}


def _passes_on(request: Request) -> bool:
    """Run the middleware; True when it answered with whatever the app behind it answered."""
    downstream = Response("downstream")

    async def call_next(_request):
        return downstream

    middleware = RpcMethodLogMiddleware(app=None)
    return asyncio.run(middleware.dispatch(request, call_next)) is downstream


def test_logs_the_tool_a_call_names(capsys):
    body = b'{"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "get_brand"}}'

    assert _passes_on(_post_mcp(_body(body)))
    assert capsys.readouterr().out == "[rpc] tools/call name=get_brand\n"


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b"{", id="not json"),
        pytest.param(b'{"method": "\xff"}', id="not utf-8"),
        pytest.param(b'[{"method": "tools/list"}]', id="batch"),
        pytest.param(b'{"method": "tools/call", "params": ["get_brand"]}', id="positional params"),
        pytest.param(b"[" * 100_000, id="nested past the recursion limit"),
    ],
)
def test_a_body_it_cannot_describe_is_logged_as_such_and_passed_on(capsys, raw):
    assert _passes_on(_post_mcp(_body(raw)))
    assert capsys.readouterr().out == "[rpc] <unparseable body>\n"


def test_a_client_that_disconnects_before_its_body_is_passed_on(capsys):
    assert _passes_on(_post_mcp({"type": "http.disconnect"}))
    assert capsys.readouterr().out == "[rpc] <unparseable body>\n"
