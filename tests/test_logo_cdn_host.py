"""The Logo CDN host comes from LOGO_CDN_DOMAIN_NAME, the asset CDN host from
ASSET_CDN_DOMAIN_NAME and the card's ChatGPT widget domain from MCP_BASE_URL.

A server outside production calls its own environment's REST API, whose asset URLs point at
that environment's CDNs, so the URLs it builds, the asset URLs it fetches and the brand
card's CSP all have to name the same hosts. The module reads the variables on import, hence a
fresh interpreter per configuration.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent
CONFIGURED = {"LOGO_CDN_DOMAIN_NAME", "ASSET_CDN_DOMAIN_NAME", "MCP_BASE_URL"}

PROBE = """
import asyncio, json
from src import main

main._client_id_var.set("clientId")
card = next(r for r in asyncio.run(main.mcp.list_resources()) if str(r.uri) == main.BRAND_CARD_URI)
refusals = []
for url in ("https://cdn.brandfetch.io/nike.com/icon?c=tok", "https://cdn.development.brandfetch.io/nike.com/icon?c=tok"):
    try:
        main._validate_asset_url(url)
    except ValueError as error:
        refusals.append(str(error))
print(json.dumps({
    "urls": asyncio.run(main.build_logo_urls(identifiers=["nike.com"], identifier_type="domain")),
    "csp": card.meta["ui"]["csp"],
    "domain": card.meta["openai/widgetDomain"],
    "widgetCSP": card.meta["openai/widgetCSP"],
    "refusals": refusals,
}))
"""


def _probe(environment: dict[str, str]) -> dict:
    completed = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=SERVICE_ROOT,
        env={**{k: v for k, v in os.environ.items() if k not in CONFIGURED}, **environment},
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout.splitlines()[-1])


def test_a_development_server_builds_fetches_and_frames_its_own_cdns():
    probe = _probe(
        {
            "LOGO_CDN_DOMAIN_NAME": "cdn.development.brandfetch.io",
            "ASSET_CDN_DOMAIN_NAME": "asset.development.brandfetch.io",
            "MCP_BASE_URL": "https://mcp.development.brandfetch.io",
        }
    )

    assert probe["urls"] == [
        "https://cdn.development.brandfetch.io/domain/nike.com/theme/dark/fallback/404?c=clientId"
    ]
    cdns = ["https://cdn.development.brandfetch.io", "https://asset.development.brandfetch.io"]
    assert probe["csp"]["connectDomains"] == cdns
    assert probe["csp"]["resourceDomains"] == cdns
    assert probe["widgetCSP"]["connect_domains"] == cdns
    assert probe["widgetCSP"]["redirect_domains"][-2:] == cdns
    assert probe["domain"] == "https://mcp.development.brandfetch.io"
    # Production's CDN is not this environment's, so its URLs are refused like any other host.
    assert probe["refusals"] == [
        "url host 'cdn.brandfetch.io' is not an allowed Brandfetch CDN host"
    ]


def test_without_the_variables_the_hosts_are_production_s():
    probe = _probe({})

    assert probe["urls"] == [
        "https://cdn.brandfetch.io/domain/nike.com/theme/dark/fallback/404?c=clientId"
    ]
    assert probe["csp"]["connectDomains"] == [
        "https://cdn.brandfetch.io",
        "https://asset.brandfetch.io",
    ]
    assert probe["domain"] == "https://mcp.brandfetch.io"
    assert probe["refusals"] == [
        "url host 'cdn.development.brandfetch.io' is not an allowed Brandfetch CDN host"
    ]
