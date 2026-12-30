"""The annotations `tools/list` sends, which a host reads to decide how to frame each call."""

import asyncio

import pytest
from fastmcp import Client

from src import main

READ_ONLY_TOOLS = [
    "brand_search",
    "get_brand",
    "get_brand_data",
    "get_brands",
    "enrich_transaction",
    "get_brand_context",
    "build_logo_urls",
]


def _listed_tools() -> dict:
    async def list_tools():
        async with Client(main.mcp) as client:
            return await client.list_tools()

    return {tool.name: tool for tool in asyncio.run(list_tools())}


@pytest.fixture(scope="module")
def tools(monkeypatch_module):
    return _listed_tools()


@pytest.fixture(scope="module")
def monkeypatch_module():
    patch = pytest.MonkeyPatch()
    patch.setattr(main, "_publish_event", lambda name, payload: None)
    yield patch
    patch.undo()


def test_every_tool_is_listed_with_annotations(tools):
    assert set(tools) == {*READ_ONLY_TOOLS, "send_feedback"}
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.destructiveHint is False


@pytest.mark.parametrize("name", READ_ONLY_TOOLS)
def test_lookup_tools_are_read_only(tools, name):
    annotations = tools[name].annotations

    assert annotations.readOnlyHint is True
    assert annotations.idempotentHint is True


def test_only_the_local_url_builder_is_closed_world(tools):
    closed = {name for name, tool in tools.items() if tool.annotations.openWorldHint is False}

    assert closed == {"build_logo_urls"}


def test_send_feedback_is_the_one_tool_that_writes(tools):
    annotations = tools["send_feedback"].annotations

    assert annotations.readOnlyHint is False
    assert annotations.idempotentHint is False


@pytest.mark.parametrize("name", READ_ONLY_TOOLS)
def test_a_read_only_tool_does_not_describe_itself_as_writing(tools, name):
    description = tools[name].description.lower()

    for wording in ("queued", "is charged", "nothing is charged", "generated on the spot"):
        assert wording not in description
