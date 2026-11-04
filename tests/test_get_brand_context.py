"""get_brand_context: how the tool answers the Brand Context API's 503s and 422."""

import asyncio
import json
from typing import ClassVar

import httpx
import pytest

from src import main

CONTEXT_URL = f"{main.BRANDFETCH_API_BASE}/context/nike.com"
CONTEXT = {"meta": {"domain": "nike.com", "canonical_name": "Nike"}}


def _response(status: int, body: dict | None = None, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        text="" if body is None else json.dumps(body),
        headers=headers,
        request=httpx.Request("GET", CONTEXT_URL),
    )


GENERATING = _response(
    503,
    {"message": "The brand context for this domain is still being generated. Retry in 30 seconds."},
    {"Retry-After": "30", "x-bf-error": "generation_in_progress"},
)
UNAVAILABLE = _response(
    503,
    {"message": "The Brand Context API is temporarily unavailable. Please retry."},
    {"x-bf-error": "temporarily_unavailable"},
)
BLOCKED = _response(
    422, {"message": "We couldn't read this domain (the site appears to block automated requests)."}
)
NOT_CACHED = _response(204)
HELD = _response(200, CONTEXT)


class _Clock:
    """The tool's monotonic clock, moved only by the fake requests and sleeps below."""

    now = 0.0

    @classmethod
    def monotonic(cls) -> float:
        return cls.now


class _FakeAsyncClient:
    """Stands in for httpx.AsyncClient: answers each GET with the next queued response, taking the
    seconds queued with it; a GET slower than its timeout times out instead."""

    answers: ClassVar[list[tuple[httpx.Response, float]]] = []
    gets: ClassVar[list[dict]] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        type(self).gets.append({"url": url, "params": kwargs.get("params")})
        response, seconds = type(self).answers.pop(0)
        timeout = kwargs.get("timeout")
        if timeout is not None and seconds > timeout:
            _Clock.now += timeout
            raise httpx.ReadTimeout("timed out", request=response.request)
        _Clock.now += seconds
        return response


@pytest.fixture
def api(monkeypatch):
    _Clock.now = 0.0
    _FakeAsyncClient.answers = []
    _FakeAsyncClient.gets = []
    monkeypatch.setattr(main.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(main, "_get_api_key", lambda: "test-key")
    monkeypatch.setattr(main, "_publish_event", lambda name, payload: None)
    monkeypatch.setattr(main, "time", _Clock)

    async def sleep(seconds: float) -> None:
        _Clock.now += seconds

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return _FakeAsyncClient


def _get_brand_context(domain: str = "nike.com") -> str:
    return asyncio.run(main.get_brand_context(domain))


def test_a_held_context_is_answered_at_once(api):
    api.answers = [(HELD, 1.0)]

    assert json.loads(_get_brand_context()) == CONTEXT
    assert len(api.gets) == 1


def test_a_context_still_generating_is_picked_up_from_the_cache_once_it_lands(api):
    api.answers = [(GENERATING, 29.0), (NOT_CACHED, 0.5), (HELD, 0.5)]

    assert json.loads(_get_brand_context()) == CONTEXT
    assert [get["params"] for get in api.gets] == [
        None,
        {"cachedOnly": "true"},
        {"cachedOnly": "true"},
    ]


def test_a_context_still_generating_when_the_budget_runs_out_asks_for_a_call_in_30_seconds(api):
    api.answers = [(GENERATING, 29.0)] + [(NOT_CACHED, 0.5)] * 10

    with pytest.raises(ValueError) as error:
        _get_brand_context()

    assert "still being generated" in str(error.value)
    assert "again in about 30 seconds" in str(error.value)
    assert main.FEEDBACK_NUDGE not in str(error.value)
    assert api.gets[-1]["params"] == {"cachedOnly": "true"}
    assert _Clock.now <= main.CONTEXT_CALL_BUDGET_SECONDS < 60


def test_a_slow_cache_lookup_is_cut_off_at_the_budget(api):
    api.answers = [(GENERATING, 29.0), (NOT_CACHED, 28.0)]

    with pytest.raises(ValueError) as error:
        _get_brand_context()

    assert "still being generated" in str(error.value)
    assert _Clock.now <= main.CONTEXT_CALL_BUDGET_SECONDS
    assert len(api.gets) == 2


def test_a_poll_the_service_cannot_answer_is_reported_as_the_503_it_is(api):
    api.answers = [(GENERATING, 29.0), (UNAVAILABLE, 0.5)]

    with pytest.raises(ValueError) as error:
        _get_brand_context()

    assert "Brandfetch API error (503)" in str(error.value)
    assert len(api.gets) == 2


def test_an_unavailable_service_is_not_polled(api):
    api.answers = [(UNAVAILABLE, 0.5)]

    with pytest.raises(ValueError) as error:
        _get_brand_context()

    assert "Brandfetch API error (503)" in str(error.value)
    assert len(api.gets) == 1


def test_a_site_that_blocks_automated_access_is_not_worth_retrying(api):
    api.answers = [(BLOCKED, 1.0)]

    with pytest.raises(ValueError) as error:
        _get_brand_context("blocked.example")

    message = str(error.value)
    assert '"blocked.example"' in message
    assert "blocks automated access" in message
    assert "Do not retry" in message
    assert "get_brand_data" in message
    assert len(api.gets) == 1


def test_the_docstring_tells_the_model_what_each_answer_means():
    tools = {t.name: t for t in asyncio.run(main.mcp.list_tools())}
    description = tools["get_brand_context"].description or ""

    assert "about 30 seconds" in description
    assert "422" in description and "blocks automated access" in description
