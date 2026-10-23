"""The Logo CDN host comes from LOGO_CDN_DOMAIN_NAME.

A server outside production calls its own environment's REST API, whose asset URLs point at
that environment's Logo CDN, so the URLs it builds, the asset URLs it fetches and the brand
card's CSP all have to name the same host. The module reads the variable on import, hence a
fresh interpreter per configuration.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent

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
    "refusals": refusals,
}))
"""


def _probe(environment: dict[str, str]) -> dict:
    completed = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=SERVICE_ROOT,
        env={**{k: v for k, v in os.environ.items() if k != "LOGO_CDN_DOMAIN_NAME"}, **environment},
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout.splitlines()[-1])


def test_a_development_server_builds_fetches_and_frames_its_own_cdn():
    probe = _probe({"LOGO_CDN_DOMAIN_NAME": "cdn.development.brandfetch.io"})

    assert probe["urls"] == [
        "https://cdn.development.brandfetch.io/domain/nike.com/theme/dark/fallback/404?c=clientId"
    ]
    assert probe["csp"]["connectDomains"] == ["https://cdn.development.brandfetch.io"]
    assert probe["csp"]["resourceDomains"] == ["https://cdn.development.brandfetch.io"]
    # Production's CDN is not this environment's, so its URLs are refused like any other host.
    assert probe["refusals"] == [
        "url host 'cdn.brandfetch.io' is not an allowed Brandfetch CDN host"
    ]


def test_without_the_variable_the_host_is_production_s_cdn():
    probe = _probe({})

    assert probe["urls"] == [
        "https://cdn.brandfetch.io/domain/nike.com/theme/dark/fallback/404?c=clientId"
    ]
    assert probe["csp"]["connectDomains"] == ["https://cdn.brandfetch.io"]
    assert probe["refusals"] == [
        "url host 'cdn.development.brandfetch.io' is not an allowed Brandfetch CDN host"
    ]
