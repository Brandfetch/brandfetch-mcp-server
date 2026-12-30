"""get_brands: several brands in one call to the batch Brand API, answered as compact records."""

import asyncio
import json
from typing import ClassVar

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from src import main

BATCH_URL = f"{main.BRANDFETCH_API_BASE}/brands/batch"


def _brand(domain: str, brand_id: str) -> dict:
    """A brand as the batch API serves it: every field GET /v2/brands returns."""
    cdn = f"https://cdn.brandfetch.io/{brand_id}"
    return {
        "id": brand_id,
        "name": domain.split(".")[0].title(),
        "domain": domain,
        "claimed": True,
        "description": f"What {domain} does, in a sentence.",
        "longDescription": f"What {domain} does, at length. " * 20,
        "links": [{"name": "twitter", "url": f"https://twitter.com/{brand_id}"}],
        "logos": [
            {
                "type": "logo",
                "theme": "dark",
                "tags": ["wordmark"],
                "formats": [
                    {
                        "src": f"{cdn}/theme/dark/logo.svg?c=1bxtoken",
                        "background": "transparent",
                        "format": "svg",
                        "height": None,
                        "width": None,
                        "size": 1186,
                    },
                    {
                        "src": f"{cdn}/w/800/h/286/theme/dark/logo.png?c=1bxtoken",
                        "background": "transparent",
                        "format": "png",
                        "height": 286,
                        "width": 800,
                        "size": 9876,
                    },
                ],
            },
            {
                "type": "icon",
                "theme": None,
                "tags": [],
                "formats": [
                    {
                        "src": f"{cdn}/w/400/h/400/icon.jpeg?c=1bxtoken",
                        "background": None,
                        "format": "jpeg",
                        "height": 400,
                        "width": 400,
                        "size": 22014,
                    }
                ],
            },
            {
                "type": "other",
                "theme": "light",
                "tags": ["emblem"],
                "formats": [
                    {
                        "src": f"{cdn}/theme/light/idOther.svg?c=1bxtoken",
                        "background": "transparent",
                        "format": "svg",
                        "height": None,
                        "width": None,
                        "size": 2048,
                    }
                ],
            },
        ],
        "colors": [
            {"hex": "#111111", "type": "dark", "brightness": 17},
            {"hex": "#f5f5f5", "type": "light", "brightness": 245},
        ],
        "fonts": [
            {
                "name": "Inter",
                "type": "title",
                "origin": "google",
                "originId": "Inter",
                "weights": [],
            }
        ],
        "images": [
            {
                "type": "banner",
                "tags": ["photographic"],
                "formats": [
                    {
                        "src": f"{cdn}/w/1500/h/500/banner.jpeg?c=1bxtoken",
                        "background": None,
                        "format": "jpeg",
                        "height": 500,
                        "width": 1500,
                        "size": 104857,
                    }
                ],
            }
        ],
        "qualityScore": 0.92,
        "company": {
            "employees": 10001,
            "financialIdentifiers": {"isin": [], "ticker": []},
            "foundedYear": 1964,
            "industries": [
                {
                    "score": 0.91,
                    "id": "footwear",
                    "name": "Footwear",
                    "emoji": "👟",
                    "parent": {
                        "id": "apparel",
                        "name": "Apparel",
                        "emoji": "👕",
                        "slug": "apparel",
                    },
                    "slug": "footwear",
                }
            ],
            "kind": "PUBLIC_COMPANY",
            "location": {
                "city": "Beaverton",
                "country": "United States",
                "countryCode": "US",
                "region": "Americas",
                "state": "Oregon",
                "subregion": "Northern America",
            },
        },
        "isNsfw": False,
        "urn": f"urn:brandfetch:brand:{brand_id}",
    }


def _served(identifier, domain: str, brand_id: str) -> dict:
    return {"identifier": identifier, "status": 200, "brand": _brand(domain, brand_id)}


QUEUED = {"code": "crawl_queued", "message": "This brand is being indexed. Request it again later."}


class _FakeAsyncClient:
    """Stands in for httpx.AsyncClient: records each POST and answers it with `response`."""

    posts: ClassVar[list[dict]] = []
    response: httpx.Response

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, headers=None, json=None):
        type(self).posts.append({"url": url, "headers": headers, "json": json})
        return type(self).response

    @classmethod
    def answer(cls, status: int, body: dict, headers: dict | None = None) -> None:
        cls.response = httpx.Response(
            status,
            text=json.dumps(body),
            headers=headers,
            request=httpx.Request("POST", BATCH_URL),
        )


@pytest.fixture
def api(monkeypatch):
    """The batch Brand API, answering whatever `api.answer(...)` sets up."""
    _FakeAsyncClient.posts = []
    monkeypatch.setattr(main.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(main, "_get_api_key", lambda: "test-key")
    return _FakeAsyncClient


@pytest.fixture
def published(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        main, "_publish_event", lambda name, payload: events.append((name, payload))
    )
    return events


def _get_brands(*identifiers: str, **kwargs) -> dict:
    return json.loads(asyncio.run(main.get_brands(list(identifiers), **kwargs)))


def _refusal(*identifiers: str) -> str:
    with pytest.raises(ValueError) as refused:
        asyncio.run(main.get_brands(list(identifiers)))
    return str(refused.value)


class TestRequest:
    def test_sends_every_identifier_to_the_batch_api_with_the_callers_key(self, api, published):
        api.answer(200, {"results": [_served("nike.com", "nike.com", "idNike")]})

        _get_brands("nike.com")

        assert api.posts == [
            {
                "url": BATCH_URL,
                "headers": {
                    "Authorization": "Bearer test-key",
                    "User-Agent": f"Brandfetch-MCP/{main.SERVER_VERSION}",
                },
                "json": {"identifiers": ["nike.com"]},
            }
        ]

    def test_names_the_kind_of_every_identifier_when_identifier_type_is_set(self, api, published):
        api.answer(
            200,
            {
                "results": [
                    _served({"type": "ticker", "value": "BHP.AX"}, "bhp.com", "idBhp"),
                    {"identifier": {"type": "ticker", "value": "VOD.L"}, "status": 202, **QUEUED},
                ]
            },
        )

        result = _get_brands("BHP.AX", "VOD.L", identifier_type="ticker")

        assert api.posts[0]["json"] == {
            "identifiers": [
                {"type": "ticker", "value": "BHP.AX"},
                {"type": "ticker", "value": "VOD.L"},
            ]
        }
        assert [r["identifier"] for r in result["results"]] == ["BHP.AX", "VOD.L"]
        assert result["askAgainLater"] == ["VOD.L"]


class TestResults:
    def test_answers_each_identifier_in_its_position(self, api, published):
        api.answer(
            200,
            {
                "results": [
                    _served("nike.com", "nike.com", "idNike"),
                    {"identifier": "new-brand.example", "status": 202, **QUEUED},
                    {"identifier": "not a domain", "status": 400, "message": "Bad Request"},
                    {"identifier": "gone.example", "status": 404, "message": "Not Found"},
                    _served("owner@brandfetch.test", "brandfetch.test", "idBrandfetch"),
                    {
                        "identifier": "slow.example",
                        "status": 504,
                        "code": "timeout",
                        "message": "This brand could not be looked up in time. Request it again.",
                    },
                    {
                        "identifier": "large.example",
                        "status": 413,
                        "code": "response_too_large",
                        "message": "This brand did not fit in the response. Request it again in a smaller batch.",
                    },
                    {
                        "identifier": "broken.example",
                        "status": 500,
                        "message": "Internal Server Error",
                    },
                ]
            },
        )

        result = _get_brands(
            "nike.com",
            "new-brand.example",
            "not a domain",
            "gone.example",
            "owner@brandfetch.test",
            "slow.example",
            "large.example",
            "broken.example",
        )

        results = result["results"]
        assert [(r["identifier"], r["status"]) for r in results] == [
            ("nike.com", 200),
            ("new-brand.example", 202),
            ("not a domain", 400),
            ("gone.example", 404),
            ("owner@brandfetch.test", 200),
            ("slow.example", 504),
            ("large.example", 413),
            ("broken.example", 500),
        ]
        assert results[0]["brand"]["domain"] == "nike.com"
        assert results[4]["brand"]["domain"] == "brandfetch.test"
        assert results[1] == {"identifier": "new-brand.example", "status": 202, **QUEUED}
        assert results[2] == {"identifier": "not a domain", "status": 400, "message": "Bad Request"}
        assert results[3] == {"identifier": "gone.example", "status": 404, "message": "Not Found"}
        assert all("brand" not in r for r in results if r["status"] != 200)
        assert result["askAgainLater"] == ["new-brand.example"]
        assert result["retryNow"] == ["slow.example", "large.example", "broken.example"]

    def test_a_brand_not_held_under_cached_only_carries_no_brand(self, api, published):
        api.answer(200, {"results": [{"identifier": "unheld.example", "status": 204}]})

        assert _get_brands("unheld.example") == {
            "results": [{"identifier": "unheld.example", "status": 204}]
        }

    def test_a_batch_with_nothing_left_to_ask_for_lists_no_follow_ups(self, api, published):
        api.answer(200, {"results": [_served("nike.com", "nike.com", "idNike")]})

        assert set(_get_brands("nike.com")) == {"results"}

    def test_a_brand_is_answered_as_its_compact_record(self, api, published):
        api.answer(200, {"results": [_served("nike.com", "nike.com", "idNike")]})

        brand = _get_brands("nike.com")["results"][0]["brand"]

        cdn = "https://cdn.brandfetch.io/idNike"
        assert brand == {
            "id": "idNike",
            "name": "Nike",
            "domain": "nike.com",
            "claimed": True,
            "description": "What nike.com does, in a sentence.",
            "logos": [
                {
                    "type": "logo",
                    "theme": "dark",
                    "formats": [
                        {
                            "format": "svg",
                            "src": f"{cdn}/theme/dark/logo.svg?c=1bxtoken",
                            "background": "transparent",
                        },
                        {
                            "format": "png",
                            "src": f"{cdn}/w/800/h/286/theme/dark/logo.png?c=1bxtoken",
                            "width": 800,
                            "height": 286,
                            "background": "transparent",
                        },
                    ],
                },
                {
                    "type": "icon",
                    "formats": [
                        {
                            "format": "jpeg",
                            "src": f"{cdn}/w/400/h/400/icon.jpeg?c=1bxtoken",
                            "width": 400,
                            "height": 400,
                        }
                    ],
                },
            ],
            "colors": [{"hex": "#111111", "type": "dark"}, {"hex": "#f5f5f5", "type": "light"}],
            "fonts": [{"name": "Inter", "type": "title", "origin": "google"}],
            "company": {
                "employees": 10001,
                "foundedYear": 1964,
                "kind": "PUBLIC_COMPANY",
                "location": {
                    "city": "Beaverton",
                    "state": "Oregon",
                    "country": "United States",
                    "countryCode": "US",
                },
                "industries": ["Footwear"],
            },
        }

    def test_a_brand_with_no_company_or_assets_keeps_the_record_shape(self, api, published):
        sparse = {
            **_brand("tiny.example", "idTiny"),
            "description": None,
            "logos": [],
            "colors": [],
            "fonts": [],
            "company": None,
        }
        api.answer(
            200, {"results": [{"identifier": "tiny.example", "status": 200, "brand": sparse}]}
        )

        assert _get_brands("tiny.example")["results"][0]["brand"] == {
            "id": "idTiny",
            "name": "Tiny",
            "domain": "tiny.example",
            "claimed": True,
            "logos": [],
            "colors": [],
            "fonts": [],
            "company": {"industries": []},
        }

    def test_a_brand_answer_is_a_fraction_of_the_full_record(self, api, published):
        full = _brand("nike.com", "idNike")
        api.answer(200, {"results": [{"identifier": "nike.com", "status": 200, "brand": full}]})

        compact = _get_brands("nike.com")["results"][0]["brand"]

        assert len(json.dumps(compact)) < len(json.dumps(full)) / 2


class TestRefusals:
    def test_a_free_plan_is_pointed_at_one_get_brand_data_call_per_brand(self, api, published):
        api.answer(
            403,
            {"message": "The batch Brand API requires a paid plan."},
            headers={"x-bf-error": "paid_plan_required"},
        )

        message = _refusal("nike.com", "adidas.com")

        assert "get_brand_data" in message
        assert "one call per brand" in message
        assert "nothing was looked up or charged" in message
        assert "do not report it with send_feedback" in message
        assert main.DASHBOARD_URL in message
        assert main.FEEDBACK_NUDGE not in message

    def test_any_other_403_reads_as_the_plan_or_the_key(self, api, published):
        api.answer(403, {"message": "Forbidden"})

        message = _refusal("nike.com")

        assert message.startswith("Forbidden: the plan behind this API key includes no API credits")
        assert "get_brand_data" not in message

    def test_a_429_names_the_credits_remaining_against_those_the_batch_could_use(
        self, api, published
    ):
        api.answer(
            429,
            {
                "message": "Not enough API credits remain for this batch.",
                "quota": 100,
                "used": 95,
                "remaining": 5,
                "required": 12,
            },
        )

        message = _refusal(*[f"brand{n}.example" for n in range(12)])

        assert "it could use up to 12 credits and 5 remain" in message
        assert "with at most 5 of these brands" in message
        assert "do not report it with send_feedback" in message
        assert main.FEEDBACK_NUDGE not in message

    def test_a_429_with_no_credits_left_reads_as_quota_exhausted(self, api, published):
        api.answer(
            429,
            {
                "message": "Not enough API credits remain for this batch.",
                "quota": 100,
                "used": 100,
                "remaining": 0,
                "required": 2,
            },
        )

        message = _refusal("nike.com", "adidas.com")

        assert message.startswith("API quota exhausted (used 100 of 100 credits)")
        assert "Do not retry" in message

    def test_a_429_without_credit_figures_reads_as_quota_exhausted(self, api, published):
        api.answer(429, {"message": "Too Many Requests"})

        assert _refusal("nike.com").startswith("API quota exhausted:")

    def test_a_missing_or_invalid_key_reads_as_unauthorized(self, api, published):
        api.answer(401, {"message": "Unauthorized. Please provide a valid authorization header"})

        assert _refusal("nike.com").startswith("Unauthorized: invalid or missing API key.")

    def test_a_malformed_batch_is_relayed_as_a_usage_mistake(self, api, published):
        api.answer(400, {"message": '"identifiers[1]" is not allowed to be empty'})

        message = _refusal("nike.com", "")

        assert '"identifiers[1]" is not allowed to be empty' in message
        assert "nothing was charged" in message
        assert main.FEEDBACK_NUDGE not in message

    def test_an_upstream_failure_is_reported_with_a_feedback_nudge(self, api, published):
        api.answer(502, {"message": "Internal server error"})

        message = _refusal("nike.com")

        assert message.startswith("Brandfetch API error (502)")
        assert main.FEEDBACK_NUDGE in message

    def test_a_success_whose_body_is_no_batch_is_reported_as_an_upstream_failure(
        self, api, published
    ):
        api.answer(200, {"message": "Not a batch"})

        message = _refusal("nike.com")

        assert message.startswith("Brandfetch API error (200)")
        assert main.FEEDBACK_NUDGE in message


class TestEvents:
    def test_publishes_the_batch_with_the_count_of_each_status(self, api, published):
        api.answer(
            200,
            {
                "results": [
                    _served("nike.com", "nike.com", "idNike"),
                    {"identifier": "new-brand.example", "status": 202, **QUEUED},
                    _served("owner@brandfetch.test", "brandfetch.test", "idBrandfetch"),
                ]
            },
        )

        _get_brands("nike.com", "new-brand.example", "owner@brandfetch.test")

        assert published == [
            (
                main.BRAND_BATCH_FETCHED_EVENT,
                {
                    "count": 3,
                    "identifierType": None,
                    "success": True,
                    "statusCode": 200,
                    "statuses": {"200": 2, "202": 1},
                },
            )
        ]

    def test_publishes_a_refused_batch_without_status_counts(self, api, published):
        api.answer(
            403,
            {"message": "The batch Brand API requires a paid plan."},
            headers={"x-bf-error": "paid_plan_required"},
        )

        _refusal("nike.com")

        assert published == [
            (
                main.BRAND_BATCH_FETCHED_EVENT,
                {"count": 1, "identifierType": None, "success": False, "statusCode": 403},
            )
        ]


class TestTool:
    def _tool(self):
        tools = {t.name: t for t in asyncio.run(main.mcp.list_tools())}
        return tools["get_brands"]

    def test_declares_no_card_and_bounds_the_list(self):
        tool = self._tool()

        assert "ui" not in (tool.meta or {})
        assert tool.annotations.readOnlyHint is True
        schema = tool.parameters
        assert schema["required"] == ["identifiers"]
        assert schema["properties"]["identifiers"]["minItems"] == 1
        assert schema["properties"]["identifiers"]["maxItems"] == 25
        kinds = next(
            option["enum"]
            for option in schema["properties"]["identifier_type"]["anyOf"]
            if "enum" in option
        )
        assert kinds == ["domain", "ticker", "isin", "crypto"]

    def test_a_list_past_the_limit_is_refused_before_any_request(self, api, published):
        async def call():
            async with Client(main.mcp) as client:
                await client.call_tool(
                    "get_brands", {"identifiers": [f"brand{n}.example" for n in range(26)]}
                )

        with pytest.raises(ToolError):
            asyncio.run(call())
        assert api.posts == []

    def test_answers_an_mcp_call_with_the_batch_as_json_text(self, api, published):
        api.answer(200, {"results": [_served("nike.com", "nike.com", "idNike")]})

        async def call():
            async with Client(main.mcp) as client:
                return await client.call_tool("get_brands", {"identifiers": ["nike.com"]})

        result = asyncio.run(call())

        assert len(result.content) == 1
        assert json.loads(result.content[0].text)["results"][0]["brand"]["id"] == "idNike"

    def test_shares_the_url_rules_but_promises_no_resource_links(self):
        description = self._tool().description or ""

        assert main._BRAND_URL_VERBATIM_DOC in description
        assert main._BRAND_ASSET_DOWNLOAD_DOC in description
        assert "resource_link" not in description
