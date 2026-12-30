import asyncio

import pytest


def test_app_loads():
    """Build the FastMCP app."""
    from src.main import app, mcp

    assert mcp.name == "brandfetch-mcp-server"
    assert app is not None
    # Server instructions steer clients to direct CDN fetch when egress allows
    assert "*.brandfetch.io" in (mcp.instructions or "")
    # ...and route visual/asset intents to the interactive card (PRD-5044)
    assert "interactive brand card" in (mcp.instructions or "")
    # ...and data-input intents to the card-free sibling, multi-brand ones to the batch
    assert "get_brand_data" in (mcp.instructions or "")
    assert "get_brands" in (mcp.instructions or "")
    # ...and toward proactive feedback (PRD-4952)
    assert "send_feedback" in (mcp.instructions or "")


def test_asset_resource_template_registered():
    """The bf://asset/{domain}/{type} resource template is exposed."""
    from src.main import mcp

    templates = asyncio.run(mcp.list_resource_templates())
    uris = {t.uri_template for t in templates}
    assert "bf://asset/{domain}/{type}" in uris


def test_brand_card_ui_resource_registered():
    """The MCP Apps brand-card resource is exposed with the ui profile and CSP."""
    from src.main import BRAND_CARD_URI, mcp

    resources = asyncio.run(mcp.list_resources())
    card = next(r for r in resources if str(r.uri) == BRAND_CARD_URI)

    assert card.mime_type == "text/html;profile=mcp-app"
    ui = (card.meta or {})["ui"]
    cdns = ["https://cdn.brandfetch.io", "https://asset.brandfetch.io"]
    assert ui["csp"]["connectDomains"] == cdns
    assert ui["csp"]["resourceDomains"] == cdns
    assert "domain" not in ui
    assert card.meta["openai/widgetDomain"] == "https://mcp.brandfetch.io"
    assert "clipboardWrite" in ui["permissions"]
    # one setting for every host: the host draws the border, with no ChatGPT-only override
    assert ui["prefersBorder"] is True
    assert "openai/widgetPrefersBorder" not in card.meta


def test_brand_card_uri_names_the_build_it_serves():
    """A rebuilt card gets a new URI, which ChatGPT fetches afresh."""
    import hashlib

    from src.main import _BRAND_CARD_PATH, BRAND_CARD_URI

    digest = hashlib.sha256(_BRAND_CARD_PATH.read_bytes()).hexdigest()[:12]
    assert BRAND_CARD_URI == f"ui://brandfetch/brand-card.{digest}.html"


@pytest.mark.parametrize(
    "uri",
    ["ui://brandfetch/brand-card.html", "ui://brandfetch/brand-card.0123456789ab.html"],
    ids=["unversioned", "earlier-build"],
)
def test_a_card_uri_a_host_kept_serves_the_current_card(uri):
    """Hosts holding a card URI from an earlier tools/list still get the card, framed alike."""
    from fastmcp import Client

    from src.main import BRAND_CARD_URI, mcp

    async def read(target: str):
        async with Client(mcp) as client:
            return (await client.read_resource_mcp(target)).contents[0]

    kept, current = asyncio.run(read(uri)), asyncio.run(read(BRAND_CARD_URI))
    assert kept.mimeType == current.mimeType == "text/html;profile=mcp-app"
    assert kept.text == current.text
    assert kept.meta == current.meta
    assert kept.meta["ui"]["csp"]["connectDomains"]


def test_brand_card_lets_chatgpt_open_its_links():
    """ChatGPT trusts openExternal targets only from openai/widgetCSP.redirect_domains."""
    from src.main import BRAND_CARD_URI, mcp

    resources = asyncio.run(mcp.list_resources())
    card = next(r for r in resources if str(r.uri) == BRAND_CARD_URI)

    widget_csp = (card.meta or {})["openai/widgetCSP"]
    ui_csp = card.meta["ui"]["csp"]
    assert widget_csp["connect_domains"] == ui_csp["connectDomains"]
    assert widget_csp["resource_domains"] == ui_csp["resourceDomains"]
    assert widget_csp["redirect_domains"] == [
        "https://brandfetch.com",
        "https://www.brandfetch.com",
        "https://fonts.google.com",
        "https://cdn.brandfetch.io",
        "https://asset.brandfetch.io",
    ]


def test_get_brand_declares_brand_card_app():
    """get_brand carries _meta.ui.resourceUri so Apps hosts render the card."""
    from src.main import BRAND_CARD_URI, mcp

    tools = asyncio.run(mcp.list_tools())
    get_brand = next(t for t in tools if t.name == "get_brand")

    assert (get_brand.meta or {})["ui"]["resourceUri"] == BRAND_CARD_URI
    assert get_brand.meta["openai/outputTemplate"] == BRAND_CARD_URI
    # The optional `view` deep-link opens the card on a specific tab.
    schema = get_brand.parameters
    view = schema["properties"]["view"]
    enum = view.get("enum") or next((o["enum"] for o in view.get("anyOf", []) if "enum" in o), [])
    assert "brand_voice" in enum
    assert schema["required"] == ["identifier"]


def test_get_brand_data_declares_no_app_and_no_view():
    """get_brand_data returns the same brand data with no card: no _meta.ui, no `view`."""
    from src.main import mcp

    tools = asyncio.run(mcp.list_tools())
    get_brand_data = next(t for t in tools if t.name == "get_brand_data")

    assert "ui" not in (get_brand_data.meta or {})
    schema = get_brand_data.parameters
    assert set(schema["properties"]) == {"identifier"}
    assert schema["required"] == ["identifier"]
    assert get_brand_data.annotations.readOnlyHint is True


def test_brand_card_resource_serves_built_html():
    """Guards against a missing/stale ui build artifact under src/ui/."""
    from src.main import BRAND_CARD_URI, mcp

    result = asyncio.run(mcp.read_resource(BRAND_CARD_URI))
    html = result.contents[0].content
    assert "<html" in html
    # single-file build: no external script/style references
    assert 'src="http' not in html
    # the card's panels, header controls, in-widget search and footer
    for marker in (
        "panel-colors",
        "panel-about",
        "panel-context",
        "View on Brandfetch",
        "claim-badge",
        "search-input",
        "search-close",
        "social-link",
        "carousel-btn",
        "format-chip",
        "Build with Brandfetch APIs",
    ):
        assert marker in html
    # the colour-name list is CC BY 2.5: its attribution ships with the card
    assert "https://chir.ag/projects/ntc" in html
    assert "Creative Commons Attribution 2.5" in html


def test_resolve_asset_src_picks_matching_type():
    from src.main import _resolve_asset_src

    brand = {
        "domain": "nike.com",
        "logos": [
            {"type": "icon", "formats": [{"src": "https://cdn/icon.webp"}]},
            {
                "type": "logo",
                "formats": [
                    {"src": "https://cdn/logo.svg", "format": "svg"},
                    {"src": "https://cdn/logo.png", "format": "png"},
                ],
            },
        ],
    }

    assert _resolve_asset_src(brand, "logo") == "https://cdn/logo.svg"
    assert _resolve_asset_src(brand, "icon") == "https://cdn/icon.webp"
    assert _resolve_asset_src(brand, "symbol") is None
    assert _resolve_asset_src({}, "logo") is None


def test_asset_resource_links_builds_unique_typed_links():
    from src.main import _asset_resource_links

    brand = {
        "domain": "nike.com",
        "logos": [
            {"type": "icon", "formats": [{"src": "x", "format": "png"}]},
            {"type": "logo", "formats": [{"src": "y", "format": "svg"}]},
            # duplicate type (e.g. light/dark) should not produce a second link
            {"type": "logo", "formats": [{"src": "z", "format": "png"}]},
            # "other" is not an exposed asset type
            {"type": "other", "formats": [{"src": "w", "format": "png"}]},
        ],
    }

    links = _asset_resource_links(brand)
    by_uri = {str(link.uri): link for link in links}

    assert set(by_uri) == {
        "bf://asset/nike.com/icon",
        "bf://asset/nike.com/logo",
    }
    assert all(link.type == "resource_link" for link in links)
    assert by_uri["bf://asset/nike.com/icon"].mimeType == "image/png"
    assert by_uri["bf://asset/nike.com/logo"].mimeType == "image/svg+xml"


def test_asset_resource_links_no_domain():
    from src.main import _asset_resource_links

    assert _asset_resource_links({}) == []
    assert _asset_resource_links({"logos": [{"type": "icon"}]}) == []


def test_validate_asset_url_preserves_format_extension():
    """Extension URLs from get_brand must be fetched as given — rewriting them
    to the extensionless type/{type} endpoint lets the CDN pick the format
    (WebP), silently replacing an explicitly requested SVG/PNG/JPEG."""
    from src.main import _validate_asset_url

    for url in (
        "https://cdn.brandfetch.io/id_0dwKPKT/theme/light/logo.svg?c=tok",
        "https://cdn.brandfetch.io/id_0dwKPKT/w/399/h/399/theme/dark/icon.jpeg?c=tok",
        "https://cdn.brandfetch.io/id_0dwKPKT/w/800/h/278/theme/light/logo.png?c=tok",
        "https://cdn.brandfetch.io/nike.com/w/400/h/400/theme/dark/type/icon?c=tok",
    ):
        assert _validate_asset_url(url) == url


def test_redirect_host_error_flags_hotlink_policy():
    import json

    from src.main import _redirect_host_error

    hotlink = json.loads(_redirect_host_error("docs.brandfetch.com"))
    assert hotlink["code"] == "hotlink_blocked"
    assert "?c=" in hotlink["message"]

    other = json.loads(_redirect_host_error("evil.example.com"))
    assert other["code"] == "fetch_failed"
    assert "evil.example.com" in other["message"]


def test_build_logo_urls_without_client_id_warns():
    from src.main import _client_id_var, build_logo_urls

    token = _client_id_var.set("")
    try:
        result = asyncio.run(build_logo_urls(identifiers=["nike.com"]))
    finally:
        _client_id_var.reset(token)

    assert set(result) == {"urls", "warning"}
    assert result["urls"] == ["https://cdn.brandfetch.io/nike.com/theme/dark/fallback/404"]
    assert "?c=" not in result["urls"][0]
    assert "hotlinking" in result["warning"]


def test_build_logo_urls_with_client_id_returns_plain_list():
    from src.main import _client_id_var, build_logo_urls

    token = _client_id_var.set("myClientId")
    try:
        result = asyncio.run(build_logo_urls(identifiers=["nike.com"], type="logo", width=400))
    finally:
        _client_id_var.reset(token)

    assert result == [
        "https://cdn.brandfetch.io/nike.com/w/400/theme/dark/fallback/404/type/logo?c=myClientId"
    ]


def test_openai_apps_challenge_served_as_plain_text():
    """ChatGPT domain verification fetches the token unauthenticated as text/plain."""
    from src.main import (
        OPENAI_APPS_CHALLENGE_PATH,
        OPENAI_APPS_CHALLENGE_TOKEN,
        app,
        openai_apps_challenge,
    )

    assert any(getattr(r, "path", None) == OPENAI_APPS_CHALLENGE_PATH for r in app.routes)

    response = asyncio.run(openai_apps_challenge(None))
    assert response.media_type == "text/plain"
    assert response.body.decode() == OPENAI_APPS_CHALLENGE_TOKEN


def test_the_401_challenge_leads_to_the_metadata_of_the_endpoint_the_client_called():
    """RFC 9728: a client uses the metadata only if its `resource` is the URL it called."""
    import re
    from urllib.parse import urlparse

    import httpx

    from src.main import MCP_BASE_URL, app

    async def discover():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            refusal = await client.post("/mcp", json={})
            challenge = refusal.headers["www-authenticate"]
            url = re.search(r'resource_metadata="([^"]+)"', challenge)[1]
            return refusal, url, await client.get(urlparse(url).path)

    refusal, url, metadata = asyncio.run(discover())

    assert refusal.status_code == 401
    assert url.startswith(f"{MCP_BASE_URL}/")
    assert metadata.json()["resource"] == f"{MCP_BASE_URL}/mcp"
