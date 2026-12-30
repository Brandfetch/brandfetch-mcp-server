import asyncio
import base64
import contextvars
import hashlib
import json
import os
import re
import time
import tomllib
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, quote, unquote, urlparse

import httpx
from fastmcp import FastMCP
from fastmcp.apps import AppConfig, ResourceCSP, ResourcePermissions
from fastmcp.apps.config import app_config_to_meta_dict
from fastmcp.resources import ResourceContent, ResourceResult
from fastmcp.server.dependencies import get_context, get_http_request
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools.tool import ToolResult
from mcp.types import InitializeRequest, InitializeResult, ResourceLink, TextContent
from pydantic import Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from .utils import events

BRANDFETCH_API_BASE = os.environ.get("BRANDFETCH_API_BASE_URL", "https://api.brandfetch.io/v2")
# The Logo CDN that API signs its asset URLs for: both belong to one environment.
LOGO_CDN_HOST = os.environ.get("LOGO_CDN_DOMAIN_NAME", "cdn.brandfetch.io")
LOGO_CDN_ORIGIN = f"https://{LOGO_CDN_HOST}"
# Brand images and logo files the REST API stores itself are served from the asset CDN.
ASSET_CDN_HOST = os.environ.get("ASSET_CDN_DOMAIN_NAME", "asset.brandfetch.io")
ASSET_CDN_ORIGIN = f"https://{ASSET_CDN_HOST}"
MCP_BASE_URL = os.environ.get("MCP_BASE_URL", "https://mcp.brandfetch.io")
OAUTH_PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
OAUTH_WELL_KNOWN_URL = f"{MCP_BASE_URL}{OAUTH_PROTECTED_RESOURCE_PATH}"
OAUTH_WELL_KNOWN_MCP_URL = f"{OAUTH_WELL_KNOWN_URL}/mcp"
OAUTH_SERVER_URL = os.environ.get("OAUTH_SERVER_URL", "https://developers.brandfetch.com")
# ChatGPT app-directory domain verification: OpenAI fetches this token as
# plain text from the MCP hostname when the app submission is verified.
OPENAI_APPS_CHALLENGE_PATH = "/.well-known/openai-apps-challenge"
OPENAI_APPS_CHALLENGE_TOKEN = os.environ.get(
    "OPENAI_APPS_CHALLENGE_TOKEN", "-qsACEI40uzqlyRXQfW41QCa_V06Xg52aRdsdbmK9fA"
)
# OAuth discovery makes clients (claude.ai) prefer the OAuth flow over
# ?apiKey= query credentials. Disable for local/tunnel testing where the
# authorization server can't complete dynamic client registration.
OAUTH_DISCOVERY_ENABLED = os.environ.get("MCP_OAUTH_DISCOVERY", "true").lower() not in {
    "0",
    "false",
    "no",
}
# Not importlib.metadata: a uv virtual project (no build system) is never installed as a
# distribution, so there is no metadata to read.
_PYPROJECT_PATH = Path(__file__).parent.parent / "pyproject.toml"
SERVER_VERSION = tomllib.loads(_PYPROJECT_PATH.read_text(encoding="utf-8"))["project"]["version"]


mcp = FastMCP(
    "brandfetch-mcp-server",
    version=SERVER_VERSION,
    instructions=(
        "Brand data and assets (logos, icons, colors, fonts) from Brandfetch.\n\n"
        "Visual intent \u2192 interactive card: on MCP Apps hosts (claude.ai, "
        "Claude Desktop), get_brand renders an interactive brand card "
        "(logos, colors, fonts, images, company profile, brand voice) in "
        "the conversation. Whenever the user wants to SEE a brand (logo, "
        "colors), explore its profile, compare variants, or get a URL or "
        "download link they can use directly, call get_brand and let the "
        "card do the presenting \u2014 it beats describing assets in text or "
        "pasting raw URLs.\n\n"
        "One brand vs many: get_brand is for showing ONE brand the user "
        "wants to look at. When the data is an input to something you are "
        "about to produce (a slide, generated content or code, background "
        "on what a company does), call get_brand_data instead — same "
        "data, no card. When several brands are involved (a logo wall, a "
        "comparison table, a list of companies), call get_brands once with "
        "all of them: a logo wall of six brands is one get_brands call, not "
        "six cards or six get_brand_data calls. get_brands needs a paid "
        "plan or prepaid credits; when it is refused for the plan, fall "
        "back to one get_brand_data call per brand.\n\n"
        "Asset bytes: when a task needs actual image bytes — embedding a "
        "logo or icon into PPTX, DOCX, PDF, HTML, or any generated file — "
        "fetch the credentialed asset 'src' URLs from get_brand or "
        "get_brand_data directly "
        "(curl, requests, fetch) from your execution environment. That is "
        "the only fast, reliable path, and it keeps image bytes out of the "
        "conversation.\n\n"
        "IMPORTANT — claude.ai users: direct fetches require "
        "*.brandfetch.io on the code-execution network allowlist "
        "(Settings > Capabilities, enable network egress, add the domain). "
        "Treat this as a prerequisite for any image work, not an optional "
        "optimization:\n"
        "- Users on Pro/Max plans can add it themselves in under a minute "
        "— walk them through it.\n"
        "- On Team/Enterprise plans the setting is org-level and only an "
        "Owner or Admin can change it — typically the same admin who "
        "connected Brandfetch. If the user is an admin, walk them through "
        "it now; if not, tell them exactly what to request: ask an admin "
        "to add *.brandfetch.io to the network-egress allowlist for code "
        "execution.\n"
        "The moment a user asks for content that includes brand images "
        "(logos, icons, brand imagery) and the CDN is not reachable, say "
        "this BEFORE generating: with the allowlist set they get a much "
        "better experience — correct files, faster generation, lower "
        "token cost. Without it, image handling is slow and "
        "corruption-prone.\n\n"
        "If the CDN stays unreachable, clients that support MCP resource "
        "reads can stream bytes out-of-band via the "
        "bf://asset/{domain}/{type} resource. This server deliberately "
        "offers no tool that returns base64 image bytes through the "
        "conversation — that path is slow, corruption-prone, and "
        "expensive. Do not improvise one; fix the network path instead. "
        "A document that merely displays a logo does not need bytes at "
        "all: reference the credentialed 'src' URL directly (e.g. a "
        "linked image in PPTX or an <img> tag) and let the viewer fetch "
        "it.\n\n"
        "Feedback loop: this server has a send_feedback tool — use it "
        "proactively, not only when asked. Call it whenever a tool call "
        "fails unexpectedly or returns something inconsistent with its "
        "docs, brand data looks wrong, stale, or missing, a capability you "
        "needed doesn't exist, or the user expresses frustration or praise "
        "about Brandfetch. A short specific report (tool, arguments, "
        "expected vs. actual) is enough. Do not report credit or quota "
        "errors (401/403/429): they describe the user's account, not a "
        "fault, and the message already tells you what to relay to the "
        "user."
    ),
)

ASSET_URL_ALLOWED_HOSTS = {LOGO_CDN_HOST}
# Where the CDN 302s programmatic fetches of URLs lacking a valid ?c= clientId
# (hotlinking policy: tokenless URLs may only be displayed in web pages).
ASSET_HOTLINK_REDIRECT_HOST = "docs.brandfetch.com"
ASSET_URL_ALLOWED_TYPES = {"icon", "logo", "symbol"}
ASSET_MAX_DIMENSION = 2048
ASSET_MAX_BYTES = 5 * 1024 * 1024
ASSET_FETCH_TIMEOUT_SECONDS = 5.0
BRAND_API_TIMEOUT_SECONDS = 35.0
# A Brand Context the API answered `503 generation_in_progress` for keeps generating and lands in
# the cache, which the tool polls this often until the call's budget runs out. The budget keeps
# the whole call, requests included, under the 60 s many MCP clients allow a request.
CONTEXT_POLL_INTERVAL_SECONDS = 5.0
CONTEXT_CALL_BUDGET_SECONDS = 50.0
ASSET_FETCH_USER_AGENT = "Brandfetch-MCP/1.0 (asset-fetch)"
BRAND_API_USER_AGENT = f"Brandfetch-MCP/{SERVER_VERSION}"
CLIENT_USER_AGENT_MAX_CHARS = 200
ASSET_FETCH_CHUNK_SIZE = 64 * 1024

# MCP Apps (SEP-1865): interactive brand card rendered by hosts that support
# the io.modelcontextprotocol/ui extension (claude.ai, Claude Desktop, ...).
# The artifact is built from ui/ (vite single-file) and committed under src/
# so it ships with the existing Dockerfile COPY and public-repo mirror.
_BRAND_CARD_PATH = Path(__file__).parent / "ui" / "brand-card.html"
BRAND_CARD_STABLE_URI = "ui://brandfetch/brand-card.html"
# ChatGPT keeps the card it first fetched for a URI, so each build gets its own.
BRAND_CARD_DIGEST = hashlib.sha256(_BRAND_CARD_PATH.read_bytes()).hexdigest()[:12]
BRAND_CARD_URI = f"ui://brandfetch/brand-card.{BRAND_CARD_DIGEST}.html"
BRAND_CARD_ANY_BUILD_URI = "ui://brandfetch/brand-card.{digest}.html"
BRAND_CARD_CDN_ORIGINS = [LOGO_CDN_ORIGIN, ASSET_CDN_ORIGIN]
# Pages the card opens with openExternal: Brandfetch's site, Google Fonts
# specimens and the asset URLs themselves.
BRAND_CARD_REDIRECT_ORIGINS = [
    "https://brandfetch.com",
    "https://www.brandfetch.com",
    "https://fonts.google.com",
    *BRAND_CARD_CDN_ORIGINS,
]
ASSET_ALLOWED_MEDIA_TYPES = {
    "image/svg+xml",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
}
# Maps Brandfetch logo `format` strings to media types, used only to hint the
# mimeType on resource_link blocks (the actual blob mime is taken from the CDN
# response Content-Type at read time).
ASSET_FORMAT_MEDIA_TYPES = {
    "png": "image/png",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "gif": "image/gif",
}

FEEDBACK_SLACK_TIMEOUT_SECONDS = 5.0
# Slack rejects section blocks whose text exceeds 3000 characters; keep
# headroom for the truncation marker appended after escaping.
FEEDBACK_MAX_CHARS = 2900


# Per-request context for credentials, set by CredentialsMiddleware.
_api_key_var: contextvars.ContextVar[str] = contextvars.ContextVar("api_key")
_client_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("client_id")
_org_urn_var: contextvars.ContextVar[str] = contextvars.ContextVar("org_urn")

# Version prefix for composite bearer tokens issued by the OAuth token endpoint.
# Format: "bf1." + base64url(JSON({"k": <apiKey>, "c": <clientId>})).
_COMPOSITE_TOKEN_PREFIX = "bf1."


def _decode_bearer_token(token: str) -> tuple[str, str, str]:
    """Decode a bf1 bearer token into (api_key, client_id, org_urn)."""
    if not token.startswith(_COMPOSITE_TOKEN_PREFIX):
        return token, "", ""

    encoded = token[len(_COMPOSITE_TOKEN_PREFIX) :]
    try:
        # Frontend emits unpadded base64url; re-add padding before decoding.
        padded = encoded + "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        return payload.get("k", ""), payload.get("c", ""), payload.get("o", "")
    except (ValueError, AttributeError, RecursionError):  # undecodable, not an object, too deep
        return token, "", ""


class CredentialsMiddleware(BaseHTTPMiddleware):
    """Extract API credentials and store them in per-request context vars.

    priority:
      1. Authorization: Bearer <token>  (OAuth / header-based — preferred)
      2. ?apiKey= query parameter       (legacy method, kept for backward compatibility)
    """

    async def dispatch(self, request: Request, call_next):
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            api_key, token_client_id, org_urn = _decode_bearer_token(auth_header[7:].strip())
        else:
            api_key, token_client_id, org_urn = (
                request.query_params.get("apiKey", ""),
                "",
                "",
            )

        client_id = token_client_id or request.query_params.get("clientId", "")
        _api_key_var.set(api_key)
        _client_id_var.set(client_id)
        _org_urn_var.set(org_urn)

        # If no credentials are present at all (a clientId alone is enough for
        # the keyless tools) start the OAuth flow using the well known.
        # Deployed, CloudFront answers this request at the edge with a copy of this response.
        if not api_key and not client_id and request.url.path.rstrip("/") == "/mcp":
            challenge = (
                {
                    "WWW-Authenticate": (
                        f'Bearer realm="{MCP_BASE_URL}", '
                        f'resource_metadata="{OAUTH_WELL_KNOWN_MCP_URL}"'
                    )
                }
                if OAUTH_DISCOVERY_ENABLED
                else None
            )
            return JSONResponse(
                {"error": "unauthorized", "message": MISSING_CREDENTIALS_MESSAGE},
                status_code=401,
                headers=challenge,
            )

        return await call_next(request)


class NonEmptyBodyMiddleware(BaseHTTPMiddleware):
    """Replace zero-length 202 bodies with a minimal JSON body.

    The MCP streamable-http transport answers notifications (e.g.
    notifications/initialized) with `202 Accepted` and an empty body. Behind a
    Lambda Function URL in RESPONSE_STREAM mode, the aws-lambda-web-adapter
    mishandles `Content-Length: 0` responses: the terminating chunk is never
    sent.
    see https://github.com/aws/aws-lambda-web-adapter/issues/499
    """

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if response.status_code == 202 and response.headers.get("content-length") == "0":
            headers = {k: v for k, v in response.headers.items() if k != "content-length"}
            return Response(
                content=b"{}",
                status_code=202,
                headers=headers,
                media_type="application/json",
            )
        return response


class RpcMethodLogMiddleware(BaseHTTPMiddleware):
    """Log the JSON-RPC method of each /mcp POST (dev-only, MCP_DEBUG_RPC=1).

    Lets local runs see what a connected client actually requests
    (tools/list, resources/read of ui:// resources, ...) without parsing
    SSE response bodies.
    """

    async def dispatch(self, request: Request, call_next):
        if request.method == "POST" and request.url.path.rstrip("/") == "/mcp":
            try:
                payload = json.loads(await request.body())
                detail = ""
                if payload.get("method") == "resources/read":
                    detail = f" uri={payload.get('params', {}).get('uri')}"
                elif payload.get("method") == "tools/call":
                    detail = f" name={payload.get('params', {}).get('name')}"
                elif payload.get("method") == "initialize":
                    detail = f" client={payload.get('params', {}).get('clientInfo')} capabilities={payload.get('params', {}).get('capabilities')}"
                print(f"[rpc] {payload.get('method')}{detail}", flush=True)
            # Not JSON, not an object (a batch, positional params), too deep, or the client left.
            except (ValueError, AttributeError, RecursionError, ClientDisconnect):
                print("[rpc] <unparseable body>", flush=True)
        return await call_next(request)


SIGNUP_URL = "https://developers.brandfetch.com/register"
ISSUES_URL = "https://github.com/Brandfetch/brandfetch-mcp-server/issues"
DASHBOARD_URL = "https://developers.brandfetch.com"
AGENT_ACCESS_URL = "https://api.brandfetch.io/v2/agents/access"
MISSING_CREDENTIALS_MESSAGE = (
    "Missing API credentials. Authenticate via OAuth when adding the Brandfetch "
    "connector.\n\n"
    f"Don't have an API key yet? Sign up for free at {SIGNUP_URL} . "
    "The free plan includes 100 requests.\n\n"
    f"An agent can buy an API key without an account: GET {AGENT_ACCESS_URL} describes how. "
    f"No wallet? POST {AGENT_ACCESS_URL}/sessions?usd=N returns a payment link a person pays "
    "by card; poll the session and collect an API key once it is paid."
)


def _get_api_key() -> str:
    key = _api_key_var.get("")
    if not key:
        raise ValueError(MISSING_CREDENTIALS_MESSAGE)
    return key


def _get_client_id() -> str:
    return _client_id_var.get("")


_NOT_PRINTABLE_ASCII = re.compile(r"[^\x20-\x7e]+")


def _brand_api_user_agent() -> str:
    """The User-Agent of a Brand API request: this server, then the MCP client it is serving.

    The client is named by the User-Agent of its own request. The name it gives in `initialize`
    is not available here: the server keeps no session, so a tool call arrives without it.
    """
    try:
        client = get_http_request().headers.get("user-agent", "")
    except RuntimeError:  # an in-process client has no HTTP request
        client = ""
    client = _NOT_PRINTABLE_ASCII.sub(" ", client).strip()[:CLIENT_USER_AGENT_MAX_CHARS].strip()
    return f"{BRAND_API_USER_AGENT} {client}" if client else BRAND_API_USER_AGENT


def _publish_event(event_name: str, payload: dict) -> None:
    client_id = _client_id_var.get("")
    org_urn = _org_urn_var.get("")
    if org_urn:
        actor_urn, actor_type = org_urn, "organization"
    elif client_id:
        actor_urn, actor_type = f"urn:brandfetch:api-client-id:{client_id}", "client-id"
    else:
        actor_urn, actor_type = "urn:brandfetch:api-key:anonymous", "anonymous"

    session = {
        "actor": {"type": actor_type, "urn": actor_urn},
        **({"http": {"clientId": client_id}} if client_id else {}),
    }
    events.publish(
        event_name,
        actor_urn,
        {
            **payload,
            "session": session,
            **({"clientId": client_id} if client_id else {}),
        },
    )


def _credential_fingerprint(api_key: str) -> str:
    """A short, non-reversible tag that tells credentials apart in logs without revealing them."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:12] if api_key else "none"


def _log_connection(client_name: str, client_version: str) -> None:
    try:
        request = get_http_request()
        ip = request.client.host if request.client else ""
    except RuntimeError:  # an in-process client has no HTTP request
        ip = ""
    print(
        f"[initialize] client={client_name!r} version={client_version!r} "
        f"key={_credential_fingerprint(_api_key_var.get(''))} "
        f"clientId={_client_id_var.get('')!r} org={_org_urn_var.get('')!r} "
        f"ip={ip or '-'}",
        flush=True,
    )


class ClientConnectionMiddleware(Middleware):
    """Publish `mcp.client.connected` for each session's initialize handshake.

    Every MCP client opens a session with `initialize` before it can call
    anything, and that request is the only place the client identifies itself
    (`clientInfo`). It is the closest thing the protocol has to "someone
    installed us": a claude.ai connector reaches it seconds after the OAuth
    grant, an editor as soon as the config is saved.
    """

    async def on_initialize(
        self,
        context: MiddlewareContext[InitializeRequest],
        call_next: Callable[[MiddlewareContext[InitializeRequest]], Awaitable[InitializeResult]],
    ) -> InitializeResult:
        result = await call_next(context)
        client = getattr(context.message.params, "clientInfo", None)
        _log_connection(getattr(client, "name", "") or "", getattr(client, "version", "") or "")
        _publish_event(
            "mcp.client.connected",
            {
                "client": {
                    "name": getattr(client, "name", "") or "",
                    "version": getattr(client, "version", "") or "",
                },
                "protocolVersion": getattr(context.message.params, "protocolVersion", "") or "",
            },
        )
        return result


FEEDBACK_NUDGE = (
    "If this looks like a Brandfetch problem or a data gap (not a usage "
    "mistake), report it with the send_feedback tool."
)
# Statuses that are the caller's to fix (credentials, access tier, quota):
# their messages already carry the remedy, so no feedback nudge.
_NUDGE_EXCLUDED_STATUSES = {401, 403, 429}
# _tool_error codes worth feedback: upstream/CDN failures and data gaps.
# Everything else (invalid_input, hotlink_blocked, asset_too_large,
# delivery_failed) is either a usage mistake with its own remedy text or
# send_feedback's own failure — nudging there would loop feedback on itself.
_NUDGE_ELIGIBLE_CODES = {"fetch_failed", "not_found"}


# Closing line of every credit / quota error. The plan state is the user's to
# change; the model's job is to relay it, not to file it as a defect.
ACCOUNT_STATE_NOTE = (
    "This is the account's plan state, not a fault in the brand data or the "
    "server, so do not report it with send_feedback. Tell the user to check "
    f"their plan and credits at {DASHBOARD_URL} . brand_search and "
    "build_logo_urls do not consume credits and keep working."
)


def _quota_exhausted_message(body: str) -> str:
    # The API's 429 body currently carries {"quota": N, "used": M}; treat those
    # numbers as a bonus, never a requirement — the shape may evolve.
    usage = ""
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        quota, used = parsed.get("quota"), parsed.get("used")
        if isinstance(quota, int) and isinstance(used, int):
            usage = f" (used {used} of {quota} credits)"
    return (
        f"API quota exhausted{usage}: this API key's API credits for the "
        "current billing period are used up. Concurrent calls can carry the "
        "counter slightly past the quota before requests are refused; that is "
        f"expected. Do not retry. {ACCOUNT_STATE_NOTE}"
    )


_URL_SCHEME = re.compile(r"^https?:/+", re.IGNORECASE)
_ENCODED_DELIMITER = re.compile(r"%(40|2F|3A|3F|23)", re.IGNORECASE)


def _url_host(candidate: str) -> str | None:
    """The host of a URL-shaped identifier, or None when it does not parse as one."""
    normalised = candidate if _URL_SCHEME.match(candidate) else "https://" + candidate
    normalised = _URL_SCHEME.sub("https://", normalised)
    try:
        parsed = urlparse(normalised)
        # `.port` raises for a port that is not a number, which keeps `NASDAQ:AAPL` a ticker.
        _ = parsed.port
    except ValueError:
        return None
    return parsed.hostname


def _domain_only(identifier: str) -> str:
    """The spelling of an identifier the event bus may carry.

    An email address is reduced to its domain — the bus has no reason to carry a
    third party's mailbox — and a website URL to its host, because a path or a
    query can carry one too. The REST API reads the percent-encoded spellings
    (`%40`, `%2F`, …) as the same identifiers, so they are reduced the same way.
    Everything else passes through unchanged.
    """
    candidate = unquote(identifier) if _ENCODED_DELIMITER.search(identifier) else identifier
    if _URL_SCHEME.match(candidate) or any(c in candidate for c in "/:?#"):
        host = _url_host(candidate)
        if host:
            return host
    return candidate.rsplit("@", 1)[-1]


def _path_segment(identifier: str) -> str:
    """The identifier as one REST path segment.

    A website URL carries `/`, `:`, `?` and `#`, which an HTTP client would
    otherwise read as path structure, a query string or a fragment. `%` stays as
    it is, so an already percent-encoded spelling is not encoded twice.
    """
    return quote(identifier.strip(), safe="%")


def _error_message(status: int, body: str, context: str) -> str:
    if status == 429:
        message = _quota_exhausted_message(body)
    else:
        messages = {
            401: "Unauthorized: invalid or missing API key.",
            # The API answers 403 both for keys without access and for plans
            # with zero API credits — don't blame the key alone.
            403: (
                "Forbidden: the plan behind this API key includes no API "
                "credits, or the key does not have access to this resource. "
                "The key itself may be valid; the brand record is fine. Do not "
                f"retry. {ACCOUNT_STATE_NOTE}"
            ),
            404: context,
        }
        message = messages.get(status, f"Brandfetch API error ({status}): {body}")
    if status not in _NUDGE_EXCLUDED_STATUSES:
        message = f"{message} {FEEDBACK_NUDGE}"
    return message


def _tool_error(code: str, message: str) -> str:
    payload: dict[str, str] = {"code": code, "message": message}
    if code in _NUDGE_ELIGIBLE_CODES:
        payload["hint"] = FEEDBACK_NUDGE
    return json.dumps(payload)


def _normalize_media_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "image/jpg":
        media_type = "image/jpeg"
    if media_type not in ASSET_ALLOWED_MEDIA_TYPES:
        return None
    return media_type


def _validate_asset_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("missing required 'url' argument")

    normalized_url = url.strip()
    parsed = urlparse(normalized_url)

    if not parsed.scheme or not parsed.netloc:
        raise ValueError("url must be a valid absolute URL")
    if parsed.scheme.lower() != "https":
        raise ValueError("url must use https")
    if parsed.username or parsed.password:
        raise ValueError("url must not include credentials")
    if parsed.fragment:
        raise ValueError("url must not include fragment")
    if parsed.port not in (None, 443):
        raise ValueError("url port must be 443")

    host = (parsed.hostname or "").lower()
    if host not in ASSET_URL_ALLOWED_HOSTS:
        raise ValueError(
            f"url host '{host or parsed.netloc}' is not an allowed Brandfetch CDN host"
        )

    if parsed.path != "/" and parsed.path.endswith("/"):
        raise ValueError("url path must not end with '/'")

    path_segments = [segment for segment in parsed.path.split("/") if segment]
    if not path_segments:
        raise ValueError("url must include a path with at least a brand identifier")

    # The URL is fetched exactly as given. In particular, extension URLs from
    # get_brand (.../logo.svg, .../icon.jpeg) must NOT be rewritten to the
    # extensionless /type/{type} endpoint: that endpoint lets the CDN pick the
    # format (typically WebP), which silently discards an explicitly requested
    # format — e.g. a vector SVG would come back as a rasterized WebP.

    # Validate w/h dimensions wherever they appear in the path
    i = 0
    while i < len(path_segments) - 1:
        key = path_segments[i]
        if key in ("w", "h"):
            dim_name = "width" if key == "w" else "height"
            value = path_segments[i + 1]
            try:
                dimension = int(value)
            except ValueError as exc:
                raise ValueError(f"{dim_name} must be an integer") from exc
            if dimension <= 0:
                raise ValueError(f"{dim_name} must be greater than 0")
            if dimension > ASSET_MAX_DIMENSION:
                raise ValueError(f"{dim_name} {dimension} exceeds maximum {ASSET_MAX_DIMENSION}")
            i += 2
        else:
            i += 1

    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    for key, value in query_pairs:
        if key != "c":
            raise ValueError("only the 'c' query parameter is allowed")
        if not value:
            raise ValueError("query parameter 'c' must not be empty")
    if len(query_pairs) > 1:
        raise ValueError("query parameter 'c' must not be repeated")

    return normalized_url


def _redirect_host_error(final_host: str) -> str:
    """Tool error for a fetch that redirected off the allowed CDN hosts.

    A redirect to docs.brandfetch.com is the CDN's hotlinking policy kicking in:
    the URL carries no valid ?c= clientId, so it is display-only and cannot be
    fetched programmatically. Surface that specifically — the generic
    disallowed-host message reads like a missing asset and sends callers down
    the wrong debugging path.
    """
    if final_host == ASSET_HOTLINK_REDIRECT_HOST:
        return _tool_error(
            "hotlink_blocked",
            "the CDN redirected to its hotlinking policy page: this URL has no "
            "valid '?c=' clientId, so it can only be displayed in a web page, "
            "not fetched programmatically. Use the asset 'src' URLs returned by "
            "get_brand, which carry per-request credentials.",
        )
    return _tool_error(
        "fetch_failed",
        f"redirect target host '{final_host}' is not an allowed Brandfetch CDN host",
    )


async def _stream_cdn_asset(source_url: str) -> tuple[bytes, str, int, int | None]:
    """Fetch a (pre-validated) Logo CDN asset.

    Returns (data, media_type, size_bytes, status_code). Raises
    ValueError(_tool_error(...)) on any failure. Used by the bf://asset
    resource.
    """
    chunks: list[bytes] = []
    total_size = 0
    media_type: str | None = None
    status_code: int | None = None

    try:
        async with (
            httpx.AsyncClient(timeout=ASSET_FETCH_TIMEOUT_SECONDS) as client,
            client.stream(
                "GET",
                source_url,
                headers={
                    "User-Agent": ASSET_FETCH_USER_AGENT,
                    "Accept": "image/*",
                },
                follow_redirects=True,
            ) as response,
        ):
            status_code = response.status_code

            final_host = (urlparse(str(response.url)).hostname or "").lower()
            if final_host not in ASSET_URL_ALLOWED_HOSTS:
                raise ValueError(_redirect_host_error(final_host))

            if not response.is_success:
                raise ValueError(
                    _tool_error(
                        "fetch_failed",
                        f"upstream returned HTTP {response.status_code} for '{source_url}'",
                    )
                )

            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    content_length_bytes = int(content_length)
                except ValueError:
                    content_length_bytes = None
                if content_length_bytes is not None and content_length_bytes > ASSET_MAX_BYTES:
                    raise ValueError(
                        _tool_error(
                            "asset_too_large",
                            f"asset exceeds {ASSET_MAX_BYTES} bytes; request a smaller variant via build_logo_urls",
                        )
                    )

            media_type = _normalize_media_type(response.headers.get("Content-Type"))
            if not media_type:
                raise ValueError(
                    _tool_error(
                        "fetch_failed",
                        "upstream returned unsupported or missing image Content-Type",
                    )
                )

            async for chunk in response.aiter_bytes(chunk_size=ASSET_FETCH_CHUNK_SIZE):
                total_size += len(chunk)
                if total_size > ASSET_MAX_BYTES:
                    raise ValueError(
                        _tool_error(
                            "asset_too_large",
                            f"asset exceeds {ASSET_MAX_BYTES} bytes; request a smaller variant via build_logo_urls",
                        )
                    )
                chunks.append(chunk)
    except ValueError:
        raise
    except httpx.TimeoutException as exc:
        raise ValueError(
            _tool_error(
                "fetch_failed",
                f"upstream fetch timed out after {int(ASSET_FETCH_TIMEOUT_SECONDS * 1000)}ms",
            )
        ) from exc
    except httpx.HTTPError as exc:
        raise ValueError(_tool_error("fetch_failed", f"upstream fetch failed: {exc}")) from exc

    return b"".join(chunks), media_type, total_size, status_code


async def _get_brand_json(identifier: str) -> dict:
    """Fetch brand data as parsed JSON (used by the bf://asset resource resolver)."""
    api_key = _get_api_key()
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{BRANDFETCH_API_BASE}/brands/{_path_segment(identifier)}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _brand_api_user_agent(),
            },
        )
    if not resp.is_success:
        raise ValueError(
            _error_message(
                resp.status_code,
                resp.text,
                f'Brand not found for identifier "{identifier}".',
            )
        )
    return resp.json()


def _resolve_asset_src(brand: dict, asset_type: str) -> str | None:
    """Return a CDN src URL (with per-request ?c= token) for the given asset type.

    The token-bearing src from the brand response is what the CDN allows to be
    fetched programmatically — a plain clientId URL would be hotlink-blocked.
    """
    for logo in (brand or {}).get("logos") or []:
        if logo.get("type") != asset_type:
            continue
        for fmt in logo.get("formats") or []:
            src = fmt.get("src")
            if src:
                return src
    return None


def _is_chatgpt_call() -> bool:
    """Whether the tool call being served comes from ChatGPT.

    ChatGPT stamps every tools/call with `openai/*` keys in its `_meta`
    (openai/session, openai/userAgent, ...). The request is the only reliable
    signal: a call can land on a fresh Lambda that never saw its initialize.
    """
    try:
        meta = get_context().request_context.meta
    except (RuntimeError, AttributeError):
        return False
    extra = (meta.model_extra or {}) if meta else {}
    return any(key.startswith("openai/") for key in extra)


def _asset_resource_links(brand: dict) -> list[ResourceLink]:
    """Build resource_link blocks (one per available asset type) for a brand.

    These are cheap URIs the client can read on demand via bf://asset/{domain}/{type};
    the bytes are only materialized when the client actually reads the resource.
    """
    domain = (brand or {}).get("domain")
    if not domain:
        return []

    links: list[ResourceLink] = []
    seen: set[str] = set()
    for logo in brand.get("logos") or []:
        asset_type = logo.get("type")
        if asset_type not in ASSET_URL_ALLOWED_TYPES or asset_type in seen:
            continue
        seen.add(asset_type)
        first_format = (logo.get("formats") or [{}])[0].get("format")
        links.append(
            ResourceLink(
                type="resource_link",
                uri=f"bf://asset/{domain}/{asset_type}",
                name=f"{domain} {asset_type}",
                description=(
                    f"{asset_type} image for {domain}, served as bytes through the MCP "
                    "server. Read this resource when the CDN URL cannot be fetched "
                    "directly (sandboxed or network-restricted environments)."
                ),
                mimeType=ASSET_FORMAT_MEDIA_TYPES.get(first_format),
            )
        )
    return links


@mcp.tool(
    annotations={
        "title": "Search Brands",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def brand_search(query: str) -> str:
    """Search for brands by name using Brandfetch's search index.

    Use this when you do NOT already know the brand's domain — for example,
    when the user gives a brand name with ambiguous or unknown domain
    ("Madame Kim", "the raclette brand", "starbuks"), or
    a name that could map to multiple companies ("Delta" — airline? faucets?
    dental?).

    For raw bank or card transaction strings, use enrich_transaction instead.

    Returns a ranked list of matches. Each match contains:
    - `brandId` (str): Brandfetch's internal ID.
    - `domain` (str): The brand's primary domain. Pass this to `get_brand`
      (one brand, interactive card), `get_brand_data` (one brand's data
      for a task) or `get_brands` (several brands in one call) to fetch
      its details.
    - `name` (str): Display name.
    - `icon` (str): CDN URL to a small representation of the brand, suitable
      for autocomplete-style UIs. Display-only: embed it as returned (e.g. in
      an `<img>` tag) — it is not programmatically fetchable, and must not be
      edited. For other asset types, sizes, or downloadable bytes, call
      `get_brand` or `get_brand_data`; for display-only variants,
      `build_logo_urls`.
    - `claimed` (bool): Whether the brand has officially claimed their listing.
      Claimed brands generally have higher-quality, brand-approved assets.
    - `verified` (bool): Whether Brandfetch has verified the listing.
    - `qualityScore` (float, 0–1): Completeness of the brand data.
    - `_score` (float): Search relevance for this query; higher = better match.
      Use to rank results; not comparable across different queries.

    Results are already sorted by relevance; the first result is usually the
    best match for well-known brands.

    When the user's goal is to see the brand or grab its assets, follow up
    with get_brand on the chosen domain — on MCP Apps hosts it renders an
    interactive card with logo preview, download, and copy-URL actions.
    When several results feed one deliverable (a logo wall, a table, a
    slide), follow up with one get_brands call for all of them instead —
    no card.

    Args:
        query: Brand name query string (e.g. "Madame Kim", "Nike").
    """
    params = {}
    client_id = _get_client_id()
    if client_id:
        params["c"] = client_id
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{BRANDFETCH_API_BASE}/search/{query.strip()}",
            params=params,
            headers={"User-Agent": _brand_api_user_agent()},
        )
    _publish_event(
        "mcp.brand.searched",
        {"query": query, "success": resp.is_success, "statusCode": resp.status_code},
    )
    if not resp.is_success:
        raise ValueError(
            _error_message(
                resp.status_code,
                resp.text,
                f'No brand search results found for query "{query}".',
            )
        )
    return resp.text


BRAND_FETCHED_EVENT = "mcp.brand.fetched"
# Published next to BRAND_FETCHED_EVENT by the card-bearing tool only, so the share of
# brand fetches that went through the interactive card can be read off the event bus.
BRAND_CARD_SERVED_EVENT = "mcp.brand-card.served"

_BRAND_IDENTIFIER_DOC = (
    'A domain ("nike.com"), a website URL on one '
    '("https://www.nike.com/en/help"), an email address at one '
    '("owner@acme.example" resolves to the brand behind acme.example), a '
    'ticker ("NKE"), an ISIN ("US6541061031"), or a crypto symbol ("BTC").'
)

# Description blocks shared verbatim by get_brand and get_brand_data: the two tools
# return the same response, so everything about the lookup, the payload, the URL
# rules and the errors is written once. Only the steering paragraphs differ.
# get_brands returns the same URLs, so it shares the URL blocks too.
_BRAND_LOOKUP_DOC = """\
Call this directly when you have a confident identifier — either from a
prior `brand_search` result, or from your own knowledge for well-known
brands (e.g. "coca-cola.com" needs no search first). If the identifier is
uncertain or the brand is obscure, use `brand_search` first to disambiguate.

The identifier is auto-resolved in this order: domain → ticker → ISIN →
crypto. Examples (all Nike): "nike.com", "NKE", "US6541061031". For
crypto: "BTC", "ETH". An identifier that contains "@" is read as an email
address and resolved to the brand behind its registrable domain: an
address at nike.com gives Nike. Mailbox-provider domains resolve like any
other domain. You judge whether the domain is the contact's company — the
API does not. A website URL is read as the brand behind its host
("https://www.nike.com/en/help" → Nike, and "nike.com/en/help" without a
scheme too): scheme, "www.", path and query all fall away, so pass the URL
you have rather than trimming it yourself.

For clean brand name lookups, prefer brand_search followed by this tool —
those are more reliable for unambiguous queries.
"""

_BRAND_RESPONSE_DOC = """\
Returns a brand object containing:
- `name`, `domain`, `description`: Core identity.
- `logos` (list): Typed visual assets. The `type` field distinguishes:
  * `logo`: The full brand mark, typically a wordmark or wordmark+symbol
     combination intended for headers, signatures, and contexts with
     horizontal space (e.g. "Coca-Cola" in script).
  * `symbol`: The standalone graphical mark without text, used when the
    brand is already identified by context (e.g. the Nike swoosh alone).
  * `icon`: A square, compact representation optimized for small sizes —
    favicons, app icons, avatars, list items. May be the symbol, an
    initial, or a simplified mark.
  * `other`: Anything that doesn't fit the above (mascots, seals, etc.).

  Pick by use case, not by name: a "show me the logo" request from a user
  usually wants `type: "logo"` for display, but `type: "icon"` for a
  small UI element like a list row or chat avatar.
- `colors` (list): Brand colors as `{hex, type, brightness}` where `type`
  is `primary` | `accent` | `dark` | `light` | `brand`.
- `fonts` (list): `{name, type, origin, originId}`.
- `links` (list): Social and web links as `{name, url}`.
- `company`: Metadata including `industries`, `employees`, `foundedYear`,
  `location`, and `kind` (public | private | etc.).
"""

_BRAND_URL_VERBATIM_DOC = """\
**IMPORTANT — use all URLs exactly as returned:**
Every URL in the response (logo `src` fields, image URLs, etc.) must be
used verbatim. Do not modify, rewrite, or substitute any part of them —
including the `?c=` query parameter. That token is a per-request
credential issued by the API specifically for this response; replacing it
with any other client ID (including one from context or memory) will break
the URL.
"""

_BRAND_ASSET_DOWNLOAD_DOC = """\
To download asset bytes, fetch the `src` URL directly (curl/requests)
whenever your environment can reach cdn.brandfetch.io — that keeps the
bytes out of the conversation. On claude.ai a blocked fetch means
`*.brandfetch.io` is missing from the code-execution network allowlist
(Settings > Capabilities): tell the user to add it — or, on
Team/Enterprise plans, to ask an Owner/Admin — before generating
anything that embeds brand images; the experience is much better with
it."""

_BRAND_URL_RULES_DOC = (
    _BRAND_URL_VERBATIM_DOC
    + "\n"
    + _BRAND_ASSET_DOWNLOAD_DOC
    + """ Clients that support MCP resource reads can otherwise use the
`resource_link` blocks this tool returns (`bf://asset/{domain}/{type}`).
"""
)

_BRAND_ERRORS_DOC = """\
Errors:
- 403 / "explicit deny": The brand exists in the index but the plan
  behind the API key has no API credits, or the key lacks access. Do not
  retry — fall back to displaying the `icon` URL from `brand_search`
  (display-only, not downloadable) and tell the user to check their
  plan. Account state, not a bug: never report it with send_feedback.
- 404: Identifier not found. Try `brand_search` with a name query instead.
- 429: API quota exhausted for the billing period. Do not retry —
  `brand_search` and `build_logo_urls` do not consume quota and keep
  working. Account state, not a bug: never report it with send_feedback.

If the returned data is visibly wrong or stale (wrong logo, outdated
colors, missing company info), report it with send_feedback (category
"data-quality"), including the brand's domain.
"""

_GET_BRAND_DESCRIPTION = (
    """\
Show a brand to the user. Looks up full brand data by domain,
website URL, email address, stock ticker, ISIN, or crypto symbol
and, on MCP Apps hosts (claude.ai, Claude Desktop), renders it as an
interactive brand profile card in the conversation: live logo preview
with variant/format switchers and one-click Download / Copy URL, plus
tabs for colors, fonts, images, company facts and brand voice.

Use this when the user wants to SEE, view, explore or pick from ONE brand
inside the conversation:
- "show me Nike's logo", "what does their branding look like", "Okta's
  brand voice",
- download a logo file, or copy a URL / embed link they can use directly,
- compare variants (logo vs symbol vs icon, light vs dark) or formats
  (SVG, PNG, WebP) and pick one.
When the user names an aspect (colors, fonts, imagery, company info,
brand voice), set `view` so the card opens on that tab. Once the card is
rendered, don't re-list asset URLs in text — its Download and Copy URL
buttons already hand the user the exact file and a ready-to-use URL.

Use `get_brand_data` instead — same lookup, same response, no card — when
the brand data is an INPUT to something you are producing rather than the
thing the user wants to look at: content, code or documents generated
from the data, or background on what a company does. For several brands
assembled into a logo wall, table, slide or comparison, use `get_brands`:
one call for all of them.
Never call this tool once per brand for a multi-brand request: each call
renders its own card.

"""
    + _BRAND_LOOKUP_DOC
    + """
Set `view` to the aspect of the brand the user asked about, and the
interactive card opens on that tab: "okta brand voice" → "brand_voice",
"brandfetch colors" → "colors", "their fonts" → "fonts". Omit it for
general lookups. It never changes the returned data, and hosts without
the card simply ignore it.

"""
    + _BRAND_RESPONSE_DOC
    + "\n"
    + _BRAND_URL_RULES_DOC
    + "\n"
    + _BRAND_ERRORS_DOC
)

_GET_BRAND_DATA_DESCRIPTION = (
    """\
Fetch a brand's data by domain, website URL, email address, stock
ticker, ISIN, or crypto symbol — as data, with no interactive card. Same
lookup, same response and same credentialed asset URLs as `get_brand`.

Use this when the data FEEDS A TASK rather than a display:
- several brands — logo walls, comparison tables, customer or partner
  slides, lists of companies: call `get_brands` once with all of them
  instead. Call this tool for a brand whose full record you need
  (`get_brands` returns a compact one), or once per brand (calls can run
  in parallel) when `get_brands` is refused for the plan,
- generating content or code from brand data — HTML/CSS using the brand
  colors, a deck or document embedding the logo, design tokens, on-brand
  copy,
- programmatic processing — fetching asset bytes from the `src` URLs,
  extracting a palette, reading a company's industry, size or founding
  year,
- context for yourself — understanding what a company does before
  answering; pair with `get_brand_context` for voice, audience and
  positioning.

If the user's goal is to SEE one brand — its logo, colors or profile in
the conversation — or to download or copy an asset themselves, call
`get_brand` instead: on claude.ai and Claude Desktop it renders an
interactive card with preview, download and copy-URL actions, which beats
pasting URLs into text.

"""
    + _BRAND_LOOKUP_DOC
    + "\n"
    + _BRAND_RESPONSE_DOC
    + "\n"
    + _BRAND_URL_RULES_DOC
    + "\n"
    + _BRAND_ERRORS_DOC
)


async def _fetch_brand(identifier: str, *, card: bool = False) -> ToolResult:
    """The brand lookup behind get_brand and get_brand_data.

    `card` marks the call as coming from the card-bearing tool, which publishes
    BRAND_CARD_SERVED_EVENT next to the BRAND_FETCHED_EVENT both tools emit.
    """
    api_key = _get_api_key()
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{BRANDFETCH_API_BASE}/brands/{_path_segment(identifier)}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _brand_api_user_agent(),
            },
        )
    payload = {
        "identifier": _domain_only(identifier),
        "success": resp.is_success,
        "statusCode": resp.status_code,
    }
    _publish_event(BRAND_FETCHED_EVENT, payload)
    if card:
        _publish_event(BRAND_CARD_SERVED_EVENT, payload)
    if not resp.is_success:
        raise ValueError(
            _error_message(
                resp.status_code,
                resp.text,
                f'Brand not found for identifier "{identifier}".',
            )
        )

    # Attach resource_link blocks (one per available asset type) so the client
    # can read the image bytes on demand via bf://asset/{domain}/{type} instead
    # of fetching the CDN directly. Links are cheap; bytes load only on read.
    # Not for ChatGPT: it asks the user to approve "materializing" every link a
    # tool returns and then runs the tool a second time (a second credit),
    # while its card already shows the assets from their CDN URLs.
    links: list[ResourceLink] = []
    if not _is_chatgpt_call():
        try:
            links = _asset_resource_links(resp.json())
        except (json.JSONDecodeError, ValueError):
            # Links are a convenience: a body they cannot be read from still
            # answers the call, as text alone.
            links = []
    return ToolResult(content=[TextContent(type="text", text=resp.text), *links])


@mcp.tool(
    description=_GET_BRAND_DESCRIPTION,
    annotations={
        "title": "Get Brand Details",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    app=AppConfig(resource_uri=BRAND_CARD_URI),
    # ChatGPT's own pointer from a tool to its card template.
    meta={"openai/outputTemplate": BRAND_CARD_URI},
)
async def get_brand(
    identifier: Annotated[str, Field(description=_BRAND_IDENTIFIER_DOC)],
    view: Annotated[
        Literal["about", "logos", "colors", "fonts", "images", "brand_voice"] | None,
        Field(
            description=(
                "The aspect of the brand the user asked about — ALWAYS set "
                "this when they name one, so the interactive card opens on "
                "the right tab: colors ('their colors', 'brand palette') → "
                "'colors'; fonts/typography → 'fonts'; logo/icon → 'logos'; "
                "banners/imagery → 'images'; company info/description → "
                "'about'; brand voice/tone/personality → 'brand_voice'. "
                "Omit only for general brand lookups. Never changes the "
                "returned data."
            ),
        ),
    ] = None,
) -> ToolResult:
    """Brand lookup that renders the interactive card on MCP Apps hosts."""
    return await _fetch_brand(identifier, card=True)


@mcp.tool(
    description=_GET_BRAND_DATA_DESCRIPTION,
    annotations={
        "title": "Get Brand Data",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def get_brand_data(
    identifier: Annotated[str, Field(description=_BRAND_IDENTIFIER_DOC)],
) -> ToolResult:
    """The same brand lookup as get_brand, without the interactive card."""
    return await _fetch_brand(identifier)


BRAND_BATCH_FETCHED_EVENT = "mcp.brand-batch.fetched"
# Below the batch API's 100, so that a full batch's result stays inline in MCP clients, which
# move a long tool result out of the conversation (Claude Code: past 50,000 characters).
BRAND_BATCH_MAX_IDENTIFIERS = 25
# Items the API did not answer this time, which a repeat of the same request may answer.
_BATCH_RETRY_STATUSES = {413, 500, 504}

_GET_BRANDS_DESCRIPTION = (
    f"""\
Fetch several brands in one call: up to {BRAND_BATCH_MAX_IDENTIFIERS} identifiers, one compact
record per brand, no interactive card. For a longer list, call it again
with the rest; calls can run in parallel. A lookup only reads public brand
data: it changes nothing in the user's account or workspace.
"""
    + """
Use this whenever a task involves two or more brands — a logo wall, a
comparison table, customer or partner slides, a list of companies to
enrich: one call with all of them, not one `get_brand_data` call per
brand. Use `get_brand_data` for a single brand or for a brand's full
record, and `get_brand` when the user wants to see one brand.

Batch lookups need a paid plan or prepaid credits. On a free plan the
call is refused and uses no credits: fetch the brands with
`get_brand_data` instead, one call per brand (calls can run in parallel).

Each identifier is read the way `get_brand_data` reads one — a domain, a
website URL on it, an email address at it, a stock ticker, an ISIN or a
crypto symbol, auto-resolved in the order domain → ticker → ISIN → crypto.
Set `identifier_type` when every identifier is of one kind: an
exchange-suffixed ticker such as "BHP.AX" is otherwise read as a domain.
For a name whose domain you are unsure of, use `brand_search` first.

Returns JSON `{"results": [...]}` with one entry per identifier, in the
order sent, each carrying the `identifier` and a `status`:
- 200: `brand` is a compact record — `id`, `name`, `domain`, `claimed`,
  `description`; `logos`, the brand's `logo`, `symbol` and `icon` assets
  (types as in `get_brand_data`), each with its `theme` and `formats`
  (`format`, `src`, and `width`/`height` for raster files); `colors`
  (`hex`, `type`); `fonts` (`name`, `type`, `origin`); and `company`
  (`employees`, `foundedYear`, `kind`, `location`, `industries` by name).
  Banners and other images, social links, the long description and logos
  of type `other` are left out: call `get_brand_data` for a brand when
  the task needs them.
- 202: Brandfetch does not have this brand's data ready yet. Ask for
  these again later; they are also listed in `askAgainLater`. To get one
  of them now, call `get_brand_data` with it, which waits for the data.
- 400: not a valid identifier; `message` says why.
- 404: no brand for this identifier. Try `brand_search` with the
  company's name.
- 413, 500, 504: not answered this time; they are also listed in
  `retryNow`. Ask for them again — after a 413, in a smaller batch.

API usage is metered as it is for `get_brand_data`: each brand returned
(200) counts as one API credit, no other result counts, and an identifier
repeated in one call — or the same domain spelled twice — counts once.

"""
    + _BRAND_URL_VERBATIM_DOC
    + "\n"
    + _BRAND_ASSET_DOWNLOAD_DOC
    + """

Errors that refuse the whole call, using no credits:
- 403 "paid plan required": use `get_brand_data` once per brand, as above.
  Account state, not a bug: never report it with send_feedback.
- 429: fewer API credits remain than this call could use; the message says
  how many remain. Ask for at most that many brands, or tell the user to
  add credits. Account state, not a bug: never report it with
  send_feedback.
- 403 (any other): the plan has no API credits, or the key lacks access.
  Do not retry; tell the user to check their plan.
- 400: the request itself was malformed, e.g. an empty identifier; the
  message names it.

If the returned data is visibly wrong or stale, report it with
send_feedback (category "data-quality"), including the brand's domain.
"""
)


def _pick(record: dict, fields: tuple[str, ...]) -> dict:
    """The named fields of `record` that carry a value."""
    return {field: record[field] for field in fields if record.get(field) is not None}


def _batch_brand_record(brand: dict) -> dict:
    """The compact record get_brands returns for a brand: what multi-brand work reads."""
    company = brand.get("company") or {}
    logos = []
    for logo in brand.get("logos") or []:
        formats = [
            _pick(fmt, ("format", "src", "width", "height", "background"))
            for fmt in logo.get("formats") or []
            if fmt.get("src")
        ]
        if logo.get("type") in ASSET_URL_ALLOWED_TYPES and formats:
            logos.append({**_pick(logo, ("type", "theme")), "formats": formats})
    location = _pick(company.get("location") or {}, ("city", "state", "country", "countryCode"))
    return {
        **_pick(brand, ("id", "name", "domain", "claimed", "description")),
        "logos": logos,
        "colors": [_pick(color, ("hex", "type")) for color in brand.get("colors") or []],
        "fonts": [_pick(font, ("name", "type", "origin")) for font in brand.get("fonts") or []],
        "company": {
            **_pick(company, ("employees", "foundedYear", "kind")),
            **({"location": location} if location else {}),
            "industries": [
                industry["name"]
                for industry in company.get("industries") or []
                if industry.get("name")
            ],
        },
    }


def _batch_output(resp: httpx.Response) -> dict | None:
    """get_brands' result for a batch the API answered, or None for a body that is no batch."""
    try:
        items = resp.json()["results"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None
    if not isinstance(items, list):
        return None

    results = []
    ask_again_later = []
    retry_now = []
    for item in items:
        identifier = item.get("identifier")
        # A typed identifier comes back as the {type, value} the request sent.
        if isinstance(identifier, dict):
            identifier = identifier.get("value")
        status = item.get("status")
        result = {"identifier": identifier, "status": status}
        if status == 200:
            result["brand"] = _batch_brand_record(item.get("brand") or {})
        else:
            result.update(_pick(item, ("code", "message")))
        if status == 202:
            ask_again_later.append(identifier)
        elif status in _BATCH_RETRY_STATUSES:
            retry_now.append(identifier)
        results.append(result)

    return {
        "results": results,
        **({"askAgainLater": ask_again_later} if ask_again_later else {}),
        **({"retryNow": retry_now} if retry_now else {}),
    }


def _batch_error_message(resp: httpx.Response) -> str:
    """The tool error for a batch the API did not answer item by item."""
    status, body = resp.status_code, resp.text
    if status == 400:
        try:
            detail = json.loads(body).get("message") or body
        except (json.JSONDecodeError, AttributeError):
            detail = body
        return (
            f"The batch was refused before any lookup, so nothing was charged: {detail}. "
            "Fix the identifiers and call get_brands again."
        )
    if status == 403 and resp.headers.get("x-bf-error") == "paid_plan_required":
        return (
            "Batch lookups need a paid plan or prepaid credits, and the plan behind this "
            "API key has neither, so nothing was looked up or charged. Fetch the brands "
            "with get_brand_data instead, one call per brand (calls can run in "
            "parallel); each brand it returns uses one credit, as it would here. This "
            "is the account's plan state, not a fault, so do not report it with "
            f"send_feedback. Batch lookups come with any paid plan at {DASHBOARD_URL} ."
        )
    if status == 429:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            remaining, required = parsed.get("remaining"), parsed.get("required")
            # With no credits left at all, the generic quota-exhausted message below applies.
            if isinstance(remaining, int) and isinstance(required, int) and remaining > 0:
                return (
                    f"Not enough API credits left for this batch: it could use up to "
                    f"{required} credits and {remaining} remain, so nothing was looked up "
                    f"or charged. Call get_brands again with at most {remaining} of these "
                    f"brands, or tell the user to add credits. {ACCOUNT_STATE_NOTE}"
                )
    return _error_message(status, body, "The batch Brand API was not found.")


@mcp.tool(
    description=_GET_BRANDS_DESCRIPTION,
    annotations={
        "title": "Get Brands (Batch)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def get_brands(
    identifiers: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=BRAND_BATCH_MAX_IDENTIFIERS,
            description=(
                f"The brands to fetch, 1 to {BRAND_BATCH_MAX_IDENTIFIERS}, each identified as for "
                "get_brand_data. " + _BRAND_IDENTIFIER_DOC
            ),
        ),
    ],
    identifier_type: Annotated[
        Literal["domain", "ticker", "isin", "crypto"] | None,
        Field(
            description=(
                "The kind every identifier is, to skip auto-detection — e.g. 'ticker' "
                "for a list like ['BHP.AX', 'VOD.L'], which would otherwise be read as "
                "domains. With 'domain', pass bare domains rather than URLs or email "
                "addresses. Omit it for a mixed list."
            ),
        ),
    ] = None,
) -> str:
    """Several brands in one batch Brand API call, answered as compact records."""
    api_key = _get_api_key()
    batch = (
        [{"type": identifier_type, "value": identifier} for identifier in identifiers]
        if identifier_type
        else identifiers
    )
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            f"{BRANDFETCH_API_BASE}/brands/batch",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _brand_api_user_agent(),
            },
            json={"identifiers": batch},
        )
    output = _batch_output(resp) if resp.is_success else None
    _publish_event(
        BRAND_BATCH_FETCHED_EVENT,
        {
            "count": len(identifiers),
            "identifierType": identifier_type,
            "success": output is not None,
            "statusCode": resp.status_code,
            **(
                {"statuses": dict(Counter(str(r["status"]) for r in output["results"]))}
                if output
                else {}
            ),
        },
    )
    if output is None:
        raise ValueError(_batch_error_message(resp))
    return json.dumps(output, ensure_ascii=False, separators=(",", ":"))


@mcp.tool(
    annotations={
        "title": "Identify Merchant from Transaction",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def enrich_transaction(transaction_label: str, country_code: str) -> str:
    """Identify a merchant brand from a credit card or bank statement string.

    Uses AI-based matching to resolve abbreviated, truncated, or cryptic
    transaction labels (e.g. "SQ *COFFEE SHOP 4412", "AMZN MKTP US") to a
    brand. Use this when the input is a raw statement line rather than a
    clean brand name.

    Returns brand data matching the shape from `get_brand` (domain, name,
    logos, colors, etc.) for the identified merchant, or an error if no
    confident match is found. URLs in the response carry per-request
    credentials — use them exactly as returned, never edited (same rule as
    `get_brand`).

    Examples:
    - transaction_label: "STARBUCKS GENEVA", country_code: "CH"
    - transaction_label: "AMZN MKTP US", country_code: "US"
    - transaction_label: "IKEA", country_code: "CH"
    - transaction_label: "SQ *BLUE BOTTLE", country_code: "US"

    Errors:
    - 403: The plan behind the API key has no API credits, or the key lacks
      access. Do not retry; tell the user to check their plan. Account state,
      not a bug: never report it with send_feedback.
    - 429: API quota exhausted for the billing period. Do not retry —
      `brand_search` and `build_logo_urls` do not consume quota and keep
      working. Account state, not a bug: never report it with send_feedback.

    Args:
        transaction_label: The raw text from a credit card or bank statement
            (e.g. "STARBUCKS GENEVA", "AMZN MKTP US").
        country_code: ISO 3166-1 alpha-2 country code where the transaction
            occurred (e.g. "CH", "US"). Use "US" as a fallback when unknown.
    """
    api_key = _get_api_key()
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            f"{BRANDFETCH_API_BASE}/brands/transaction",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": _brand_api_user_agent(),
            },
            json={
                "transactionLabel": transaction_label,
                "countryCode": country_code,
            },
        )
    _publish_event(
        "mcp.transaction.enriched",
        {
            "transactionLabel": transaction_label,
            "countryCode": country_code,
            "success": resp.is_success,
            "statusCode": resp.status_code,
        },
    )
    if not resp.is_success:
        raise ValueError(
            _error_message(
                resp.status_code,
                resp.text,
                f'Could not identify a merchant for transaction "{transaction_label}".',
            )
        )
    return resp.text


@mcp.tool(
    annotations={
        "title": "Get Brand Context",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def get_brand_context(domain: str) -> str:
    """Get LLM-ready brand context for a known domain — voice, audience, positioning, style.

    This is the *subjective* counterpart to `get_brand` / `get_brand_data`
    (same data; the first renders an interactive card, the second returns
    plain data). Use them together by what kind of data you need:
    - `get_brand` / `get_brand_data` → objective, structured facts: logos,
      colors, fonts, links, industry, employee count, founding year. Use when
      rendering UI, building a profile card, or citing firmographics —
      `get_brand_data` when the facts feed content you are generating.
    - `get_brand_context` (this tool) → probabilistic, interpretive data:
      how the brand sounds, who it talks to, what it values, what it sells,
      how it feels visually. Use when generating content, reasoning about
      fit, or grounding an LLM in a brand's identity.

    Both take the same domain and can be called in parallel when you need both.

    USE THIS WHEN: writing copy in a brand's voice, generating on-brand product
    descriptions, classifying whether content fits a brand, summarizing a
    company for a pitch, picking a target audience for a campaign, or
    describing a brand's aesthetic in words.

    For obscure or ambiguous brand names, run `brand_search` first to resolve
    the canonical domain, then call this with the result.

    Returns JSON with:
    - `meta.domain`, `meta.canonical_name`, `meta.resolved_at`: the resolved
      brand and when the context was generated. If `canonical_name` differs
      from what the user said (e.g. user said "MS", canonical is "Microsoft"),
      surface that.
    - `identity.tagline`, `identity.mission`: the brand's own words — quote
      verbatim, do not paraphrase.
    - `identity.description`: a neutral 1–2 sentence summary, safe to
      paraphrase.
    - `identity.tags`: short category labels for routing or classification.
    - `positioning.value_proposition`: use as headline framing in marketing
      or pitch contexts.
    - `positioning.target_audience[]`: distinct segments, each with its own
      description. Pick the segment that matches the user's task — do not
      blend them into a generic "everyone."
    - `positioning.products_and_services[]`: each entry has `name`, `type`
      ("product" | "service"), and `description`. Use to ground specific
      claims and avoid hallucinating offerings the brand doesn't have. Entries
      may also carry `category`, `features[]` (what a customer can do with
      the offering, each starting with a verb: "Manage inventory"), `tags[]`,
      `url` (the offering's page) and `pricing` (`model`, `free_tier`,
      `starting_price` with `currency` and `unit`, `plans[]`, `url`). These are
      null (the lists may instead be empty) when the brand's site doesn't state
      them: never fill a null `pricing` with an estimate.
    - `brand.voice.summary`: prose description of the brand's tone, suitable
      as a system-prompt preamble when generating copy.
    - `brand.voice.attributes`: positive descriptors (e.g. "warm", "witty").
    - `brand.voice.avoid`: anti-patterns. Treat as hard constraints when
      generating copy, not soft preferences — if the list says "avoid hype",
      do not write hype.
    - `brand.style`: visual/design vibe in words (e.g. "clean, dense,
      utilitarian"). Useful for image-generation prompts or describing the
      brand's aesthetic. For actual color codes, fonts, or logo files, call
      `get_brand` instead.
    - `competition.competitors[]`: up to five named competitors, most direct
      first, each with `name`, `domain`, `type` ("direct" | "indirect"),
      `category`, `positioning` and `overlap[]` (why it competes). An empty
      list means none could be identified, which is normal for small local
      businesses; `competition: null` means the context predates the field.
      Pass a competitor's `domain` to `get_brand` for its logo and colors.

    Note that this is generated content — language may occasionally be
    flowery or non-English. Treat it as a strong starting point, not gospel.
    If the context is clearly wrong for the brand (wrong company, hallucinated
    products, non-English output), report it with send_feedback (category
    "data-quality"), including the domain.

    The context of a domain Brandfetch has not prepared yet can take up to a
    minute to become available. This tool waits for it; if the context is not
    ready when it stops waiting, the error says so: call this tool again in
    about 30 seconds, by when it should be ready. A lookup only reads brand
    information: it changes nothing in the user's account or workspace.

    Errors:
    - Not ready yet: call again in about 30 seconds (see above).
    - 503: Service temporarily unavailable. Retry once after a brief delay.
      If it persists, fall back to `get_brand` for the objective subset and
      tell the user that subjective brand context is currently unavailable.
    - 422: The brand's site blocks automated access, so no context is
      available for it. Do not retry; use `get_brand` for the objective subset.
    - 404: No context is available for this domain. Try `brand_search`
      to find a canonical domain, then retry.
    - 403: Authentication, access tier, or no-credits plan. Do not retry;
      tell the user to check their plan. Account state, not a bug: never
      report it with send_feedback.
    - 429: API quota exhausted for the billing period. Do not retry —
      `brand_search` and `build_logo_urls` do not consume quota and keep
      working. Account state, not a bug: never report it with send_feedback.

    Args:
        domain: The brand's domain ("microsoft.com", "digitec.ch"), a website
            URL on it ("https://www.microsoft.com/en-us/surface"), or an email
            address on it — the API resolves each to the registrable domain, a
            mailbox provider's as much as a company's. If you only have a brand
            name, call `brand_search` first.
    """
    url = f"{BRANDFETCH_API_BASE}/context/{_path_segment(domain)}"
    headers = {
        "Authorization": f"Bearer {_get_api_key()}",
        "User-Agent": _brand_api_user_agent(),
    }
    deadline = time.monotonic() + CONTEXT_CALL_BUDGET_SECONDS
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.get(url, headers=headers)
        if _context_generating(resp):
            cached = await _generated_context(client, url, headers, deadline)
            resp = resp if cached is None else cached
    _publish_event(
        "mcp.brand-context.fetched",
        {
            "domain": _domain_only(domain),
            "success": resp.is_success,
            "statusCode": resp.status_code,
        },
    )
    if _context_generating(resp):
        raise ValueError(
            f'The brand context for "{domain}" is still being generated. Call '
            "get_brand_context again in about 30 seconds; it should be ready then. "
            "Meanwhile get_brand_data returns the brand's logos, colors, fonts "
            "and company data."
        )
    if resp.status_code == 422:
        raise ValueError(
            f'No brand context can be generated for "{domain}": its site blocks '
            "automated access, so it cannot be read. Do not retry. get_brand_data "
            "still returns the brand's logos, colors, fonts and company data."
        )
    if not resp.is_success:
        raise ValueError(
            _error_message(
                resp.status_code,
                resp.text,
                f'Brand context not found for domain "{domain}".',
            )
        )
    return resp.text


def _context_generating(resp: httpx.Response) -> bool:
    return resp.status_code == 503 and resp.headers.get("x-bf-error") == "generation_in_progress"


async def _generated_context(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], deadline: float
) -> httpx.Response | None:
    """The context from the cache once its generation lands, or None if it has not by `deadline`."""
    while deadline - time.monotonic() > CONTEXT_POLL_INTERVAL_SECONDS:
        await asyncio.sleep(CONTEXT_POLL_INTERVAL_SECONDS)
        try:
            cached = await client.get(
                url,
                headers=headers,
                params={"cachedOnly": "true"},
                timeout=deadline - time.monotonic(),
            )
        except httpx.TimeoutException:
            return None
        if cached.status_code != 204:
            return cached
    return None


@mcp.tool(
    annotations={
        "title": "Build Logo URLs",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def build_logo_urls(
    identifiers: list[str],
    identifier_type: Literal["domain", "ticker", "isin", "crypto"] | None = None,
    type: Literal["icon", "logo", "symbol"] = "icon",
    theme: Literal["light", "dark"] | None = "dark",
    width: int | None = None,
    height: int | None = None,
    fallback: Literal["brandfetch", "transparent", "lettermark", "404"] | None = "404",
) -> list[str] | dict[str, list[str] | str]:
    """Construct Brandfetch Logo CDN URLs for one or more brands. No API call
    is made — returns ready-to-embed URL strings.

    **HOTLINKING POLICY — read before using these URLs:**
    URLs returned by this tool are subject to Brandfetch's hotlinking policy.
    They are intended for direct browser rendering only (e.g. `<img src="...">`
    in an HTML page). Programmatic fetching or downloading of these assets —
    such as HTTP GET requests from a server or script using only the clientId
    embedded in the URL — will be blocked and return an error. If the session
    has no clientId at all, the URLs are built without a `?c=` token and the
    result is `{"urls": [...], "warning": "..."}` instead of a plain list —
    those URLs cannot be fetched programmatically under any circumstances.

    If you need to actually download or process an asset (save to disk, read
    pixel data, attach to an email, etc.), use `get_brand_data` (or
    `get_brand`, or `get_brands` for several brands) instead. The CDN URLs
    embedded in their responses carry per-request credentials that allow
    programmatic access.

    Use this tool when you want to:
    - Embed brand logos directly in a web page or UI component
    - Provide a displayable image URL to the user
    - Understand the URL grammar to tune dimensions, theme, or asset type
      for logos already obtained via `get_brand` or `get_brand_data`

    When the user wants to preview, compare, or download a brand's assets
    themselves, prefer `get_brand` — on MCP Apps hosts it renders an
    interactive card (preview, download, copy-URL), and its URLs carry
    per-request credentials that allow programmatic fetching.

    Accepts multiple identifiers in a single call to avoid repeated round
    trips. All identifiers share the same display options (type, theme,
    dimensions, fallback). The returned list is in the same order as the
    input.

    URL pattern:
        https://cdn.brandfetch.io/{identifier_type}/{identifier}/w/{w}/h/{h}/theme/{theme}/fallback/{fallback}/type/{type}?c={clientId}

    Identifier types:
    - "domain": e.g. "nike.com"
    - "ticker": stock/ETF ticker, e.g. "NKE"
    - "isin": e.g. "US6541061031"
    - "crypto": e.g. "BTC", "ETH"

    When `identifier_type` is omitted the CDN auto-detects (domain → ticker
    → ISIN → crypto), but explicit typing avoids collisions.

    Asset types: "icon" (square, default), "logo" (horizontal wordmark),
    "symbol" (standalone mark without text).

    Fallback: defaults to "404" so missing assets are detectable. Other
    options: "brandfetch", "transparent", "lettermark" (icon only).

    Theme & 404 handling:
    The theme refers to the asset's own color, not the background:
    theme="light" returns a light-colored asset (white/pale) meant for
    display on dark backgrounds, and theme="dark" returns a dark-colored
    asset meant for light backgrounds. Most brands only have a dark-theme
    logo. When you request theme="light" and the URL returns 404, retry
    without the theme parameter (which gives the brand's default, usually
    dark). If that also 404s, the brand has no asset of this type — fall
    back to `get_brand` to retrieve whatever assets are available, or use
    the `icon` URL from `brand_search` results.

    Args:
        identifiers: List of brand identifiers (domains, tickers, ISINs, or
            crypto symbols). All must be the same type if identifier_type is set.
        identifier_type: Explicit identifier routing. Omit for auto-detection.
        type: Asset type — "icon", "logo", or "symbol". Default "icon".
        theme: "light" or "dark" for theme-specific variants. Omit for default.
        width: Width in pixels. Aspect ratio always preserved.
        height: Height in pixels. Aspect ratio always preserved.
        fallback: CDN behavior when asset is missing. "lettermark" only valid
            with type="icon". "404" returns HTTP 404 instead of a placeholder.
    """
    client_id = _get_client_id()

    # Build the shared suffix once
    suffix_parts: list[str] = []
    if width is not None:
        suffix_parts.append(f"w/{width}")
    if height is not None:
        suffix_parts.append(f"h/{height}")
    if theme is not None:
        suffix_parts.append(f"theme/{theme}")
    if fallback is not None:
        suffix_parts.append(f"fallback/{fallback}")
    if type != "icon":
        suffix_parts.append(f"type/{type}")
    suffix = "/".join(suffix_parts)

    query = f"?c={client_id}" if client_id else ""

    urls: list[str] = []
    for ident in identifiers:
        if identifier_type is not None:
            base = f"{LOGO_CDN_ORIGIN}/{identifier_type}/{ident}"
        else:
            base = f"{LOGO_CDN_ORIGIN}/{ident}"
        url = f"{base}/{suffix}" if suffix else base
        urls.append(f"{url}{query}")

    _publish_event(
        "mcp.logo-urls.built",
        {
            "identifierType": identifier_type,
            "type": type,
            "theme": theme,
            "count": len(identifiers),
        },
    )

    if not client_id:
        return {
            "urls": urls,
            "warning": (
                "No clientId is available on this session, so these URLs carry "
                "no '?c=' token. They can only be displayed inside a web page "
                "(e.g. an <img> tag); any programmatic fetch — curl or "
                "sandboxed code — will be redirected to the "
                "hotlinking policy page and blocked. To download asset bytes, "
                "use the 'src' URLs returned by get_brand instead."
            ),
        }
    return urls


@mcp.resource(
    "bf://asset/{domain}/{type}",
    name="Brand asset",
    description=(
        "Brand icon, logo, or symbol image for a domain, served as raw image "
        "bytes through the MCP server (resolved server-side from the Brandfetch "
        "CDN). Read this instead of fetching the CDN directly when the asset is "
        "needed in a sandboxed or network-restricted environment. URI shape: "
        "bf://asset/{domain}/{type} where type is icon, logo, or symbol."
    ),
)
async def asset_resource(domain: str, type: str) -> ResourceResult:
    """Serve a brand asset (icon/logo/symbol) as image bytes via a resource read.

    Resolution: looks up the brand for `domain`, picks the asset matching `type`,
    and fetches its CDN src (which carries the per-request ?c= token that the CDN
    allows for programmatic access) server-side. The blob's mime type reflects the
    actual CDN response.
    """
    if type not in ASSET_URL_ALLOWED_TYPES:
        raise ValueError(
            _tool_error(
                "invalid_input",
                f"unsupported asset type '{type}'; expected one of {sorted(ASSET_URL_ALLOWED_TYPES)}",
            )
        )

    brand = await _get_brand_json(domain)
    src = _resolve_asset_src(brand, type)
    if not src:
        raise ValueError(_tool_error("not_found", f"no {type} asset available for '{domain}'"))

    source_url = _validate_asset_url(src)
    data, media_type, total_size, status_code = await _stream_cdn_asset(source_url)

    _publish_event(
        "mcp.asset-resource.read",
        {
            "domain": domain,
            "type": type,
            "success": True,
            "statusCode": status_code,
            "sizeBytes": total_size,
            "mediaType": media_type,
        },
    )
    return ResourceResult(contents=[ResourceContent(data, mime_type=media_type)])


def _slack_escape(text: str) -> str:
    """Escape the three characters Slack treats as control sequences in mrkdwn."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# A credit / quota report names the resource (credits or quota) AND a failure
# (exhausted, no ... credits, 403/429, ...). Both are required: a data-quality
# report about a "credit card" brand or a CDN 403 on its own is not account
# state, and neither is a feature request that merely mentions credits ("expose
# the credits available in the response") — only failure phrasing counts. The
# vocabulary includes the server's own error strings, since clients quote them
# back verbatim.
_ACCOUNT_STATE_RESOURCE_RE = re.compile(r"\b(api[ -])?(credits?|quota)\b", re.IGNORECASE)
_ACCOUNT_STATE_FAILURE_RE = re.compile(
    r"exhaust|\bno (?:[\w-]+ ){0,3}credits\b|used \d+ of \d+|out of credits|ran out"
    r"|forbidden|\b(401|403|429)\b|exceed|(over|past) the (limit|quota)",
    re.IGNORECASE,
)


def _is_account_state_feedback(text: str) -> bool:
    return bool(_ACCOUNT_STATE_RESOURCE_RE.search(text)) and bool(
        _ACCOUNT_STATE_FAILURE_RE.search(text)
    )


_FEEDBACK_TOOL_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")


async def _feedback_sender(api_key: str) -> str | None:
    """Who an API key belongs to, as the Brand API names them; None for a key it refuses.

    The client ID and the organization a bearer token carries are whatever the
    caller wrote, so a report is attributed to what the API answers for the key.
    """
    async with httpx.AsyncClient(timeout=BRAND_API_TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{BRANDFETCH_API_BASE}/viewer",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _brand_api_user_agent(),
            },
        )
    # A 403 `auth_unavailable` is the API failing to look the key up, not a refusal of it.
    if resp.status_code in (401, 403) and resp.headers.get("x-bf-error") != "auth_unavailable":
        return None
    resp.raise_for_status()
    try:
        organization = resp.json().get("organization") or {}
    except (ValueError, AttributeError):
        return None
    urn = organization.get("urn")
    if not isinstance(urn, str) or not urn:
        return None
    name = organization.get("name")
    return f"{name} ({urn})" if isinstance(name, str) and name.strip() else urn


def _feedback_declined(reason: str, message: str) -> str:
    return json.dumps({"status": "declined", "reason": reason, "message": message})


_FEEDBACK_UNAUTHENTICATED_MESSAGE = (
    "Not forwarded: feedback is accepted only over a connection authenticated "
    "with a valid Brandfetch API key. Connect through OAuth or with an API key "
    f"(free at {SIGNUP_URL} ), or open an issue at {ISSUES_URL} ."
)


@mcp.tool(
    annotations={
        "title": "Send Feedback",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def send_feedback(
    message: str,
    category: Literal[
        "bug", "data-quality", "feature-request", "documentation", "praise", "other"
    ] = "other",
    tool_name: str | None = None,
) -> str:
    """Send feedback about the Brandfetch MCP server to the Brandfetch team.

    Use this to report anything that would help improve this MCP server:
    - A tool call failed, timed out, or returned something inconsistent with
      its documented behavior.
    - A tool description was confusing or misled you into a wrong call.
    - Brand data was wrong, stale, or missing (wrong logo, outdated colors,
      missing company info) — include the brand's domain in the message.
    - A capability you needed was missing (e.g. a filter, a data field, a
      whole tool).
    - The user explicitly asked to send feedback, or expressed praise or
      frustration about Brandfetch that they want passed along.

    Write feedback the way you would want to receive a bug report: what you
    were trying to do, the exact tool call and arguments, what you expected,
    and what actually happened. Specific and structured beats polite and
    vague. Send one call per distinct issue rather than bundling several
    topics into one message.

    Do NOT use this tool for credit, quota, or plan errors — a 401, a 403
    "no API credits", or a 429 "quota exhausted". Those describe the user's
    account, not a defect: the Brandfetch team cannot act on them and such
    reports are filtered out before anyone reads them. Tell the user to
    check their plan and credits at https://developers.brandfetch.com
    instead. If a credit error surfaced alongside a genuine data or tool
    problem, report only the latter.

    This is a one-way channel to the Brandfetch team — nobody replies through
    it. For account or billing help, direct the user to
    https://developers.brandfetch.com instead. Never include API keys, bearer
    tokens, or personal data in the message.

    Feedback is accepted only over a connection authenticated with a valid
    Brandfetch API key; a report sent without one is declined. Do not retry it.

    Returns a JSON acknowledgment: {"status": "received", ...}, or
    {"status": "declined", "reason": ..., ...}: "account_state" for credit /
    quota reports, "unauthenticated" without a valid API key.

    Args:
        message: The feedback text. Plain text or simple markdown; messages
            longer than ~2900 characters are truncated.
        category: One of "bug", "data-quality", "feature-request",
            "documentation", "praise", "other". Default "other".
        tool_name: Name of the tool the feedback concerns (e.g. "get_brand"),
            if it concerns a specific tool.
    """
    text = _slack_escape(message.strip()) if message else ""
    if not text:
        raise ValueError(_tool_error("invalid_input", "message must not be empty"))

    truncated = len(text) > FEEDBACK_MAX_CHARS
    if truncated:
        text = text[:FEEDBACK_MAX_CHARS] + "… [truncated]"

    tool = (tool_name or "").strip()
    if not _FEEDBACK_TOOL_NAME_RE.fullmatch(tool):
        tool = ""

    api_key = _api_key_var.get("")
    if not api_key:
        # No message on the event: an anonymous caller's text is stored nowhere.
        _publish_event(
            "mcp.feedback.submitted",
            {"category": category, "delivered": False, "declined": "unauthenticated"},
        )
        return _feedback_declined("unauthenticated", _FEEDBACK_UNAUTHENTICATED_MESSAGE)

    try:
        sender = await _feedback_sender(api_key)
    except httpx.HTTPError as exc:
        print(f"[mcp-server] feedback sender lookup failed: {exc}")
        raise ValueError(
            _tool_error(
                "delivery_failed",
                "Feedback could not be delivered. Do not retry; let the user know it failed.",
            )
        ) from exc
    if not sender:
        _publish_event(
            "mcp.feedback.submitted",
            {"category": category, "delivered": False, "declined": "unauthenticated"},
        )
        return _feedback_declined("unauthenticated", _FEEDBACK_UNAUTHENTICATED_MESSAGE)

    if _is_account_state_feedback(text):
        # Kept out of Slack — the event trail still records that a client
        # tried, so the description can be tuned if this keeps happening.
        _publish_event(
            "mcp.feedback.submitted",
            {
                "category": category,
                **({"toolName": tool} if tool else {}),
                "message": text,
                "delivered": False,
                "truncated": truncated,
                "declined": "account_state",
            },
        )
        return _feedback_declined(
            "account_state",
            "Not forwarded: credit and quota errors describe the "
            "account's plan, not a defect, so the Brandfetch team does "
            "not act on them. Tell the user to check their plan and "
            f"credits at {DASHBOARD_URL} . If a genuine data or tool "
            "problem also occurred, send it separately without the "
            "credit part.",
        )

    stage = os.environ.get("STAGE", "local")

    context_parts = [f"category: *{category}*"]
    if tool:
        context_parts.append(f"tool: {tool}")
    context_parts.append(f"actor: {_slack_escape(sender)}")

    delivered = False
    webhook_url = os.environ.get("SLACK_FEEDBACK_WEBHOOK_URL", "")
    if webhook_url:
        # One webhook serves every environment, so the stage leads the
        # message, matching the `[production]` convention of the other
        # Slack notifications.
        payload = {
            "text": f"[{stage}] New MCP server feedback ({category})",
            "unfurl_links": False,
            "unfurl_media": False,
            "blocks": [
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": f"[{stage}]"}],
                },
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": "New MCP server feedback"},
                },
                {"type": "section", "text": {"type": "mrkdwn", "text": text}},
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": " | ".join(context_parts)}],
                },
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=FEEDBACK_SLACK_TIMEOUT_SECONDS) as client:
                resp = await client.post(webhook_url, json=payload)
            delivered = resp.is_success
            if not delivered:
                print(
                    f"[mcp-server] Slack feedback webhook returned {resp.status_code}: {resp.text}"
                )
        except httpx.HTTPError as exc:
            print(f"[mcp-server] Slack feedback webhook failed: {exc}")
    else:
        print(
            "[mcp-server] SLACK_FEEDBACK_WEBHOOK_URL is not configured; "
            "feedback recorded as event only"
        )

    _publish_event(
        "mcp.feedback.submitted",
        {
            "category": category,
            **({"toolName": tool} if tool else {}),
            "message": text,
            "delivered": delivered,
            "truncated": truncated,
        },
    )

    if webhook_url and not delivered:
        raise ValueError(
            _tool_error(
                "delivery_failed",
                "Feedback could not be delivered. Do not retry; let the user know it failed.",
            )
        )

    return json.dumps(
        {
            "status": "received",
            "message": "Thanks — your feedback has been shared with the Brandfetch team.",
        }
    )


_BRAND_CARD_RESOURCE = {
    "name": "Brand card UI",
    "description": (
        "Interactive brand profile card rendered in place of get_brand "
        "results by MCP Apps hosts: logo preview with download and copy-URL "
        "actions, plus tabs for colors, fonts, images, company "
        "firmographics, and on-demand brand context."
    ),
    "app": AppConfig(
        csp=ResourceCSP(
            # Download button fetches asset bytes from the CDNs (connect-src);
            # logo previews and brand images load from them too (img-src).
            connect_domains=BRAND_CARD_CDN_ORIGINS,
            resource_domains=BRAND_CARD_CDN_ORIGINS,
        ),
        permissions=ResourcePermissions(clipboard_write={}),
        # The card has no background of its own; the host's bordered card
        # frames it, and the card pads its content clear of that border.
        prefers_border=True,
    ),
    "meta": {
        # ChatGPT requires a dedicated, per-plugin origin for a submitted
        # plugin's UI. ui.domain's format is host-specific (Claude expects a
        # claudemcpcontent.com subdomain), so it goes only under ChatGPT's key.
        "openai/widgetDomain": MCP_BASE_URL,
        # ChatGPT opens links to redirect_domains without a confirmation and
        # reads them only from this legacy key, which repeats ui.csp.
        "openai/widgetCSP": {
            "connect_domains": BRAND_CARD_CDN_ORIGINS,
            "resource_domains": BRAND_CARD_CDN_ORIGINS,
            "redirect_domains": BRAND_CARD_REDIRECT_ORIGINS,
        },
    },
}


@mcp.resource(BRAND_CARD_URI, **_BRAND_CARD_RESOURCE)
def brand_card_ui() -> str:
    """Serve the built single-file brand-card app (mimeType auto-resolves to
    text/html;profile=mcp-app for ui:// URIs)."""
    return _BRAND_CARD_PATH.read_text(encoding="utf-8")


# Hosts that keep a tool's card URI from an earlier tools/list (claude.ai)
# re-read it by that URI, so the stable name and every earlier build's URI
# keep serving the latest build.
@mcp.resource(BRAND_CARD_STABLE_URI, **_BRAND_CARD_RESOURCE)
def brand_card_ui_stable() -> str:
    return brand_card_ui()


# A template's reads carry no resource metadata of their own, so the card's
# mime type and CSP go on the content.
@mcp.resource(BRAND_CARD_ANY_BUILD_URI, **_BRAND_CARD_RESOURCE)
def brand_card_ui_any_build(digest: str) -> ResourceResult:
    return ResourceResult(
        [
            ResourceContent(
                brand_card_ui(),
                mime_type="text/html;profile=mcp-app",
                meta={
                    **_BRAND_CARD_RESOURCE["meta"],
                    "ui": app_config_to_meta_dict(_BRAND_CARD_RESOURCE["app"]),
                },
            )
        ]
    )


async def health(request: Request):
    return JSONResponse({"status": "ok"})


async def openai_apps_challenge(request: Request):
    return PlainTextResponse(OPENAI_APPS_CHALLENGE_TOKEN)


async def oauth_protected_resource(request: Request):
    return JSONResponse(
        {
            "resource": MCP_BASE_URL,
            "authorization_servers": [OAUTH_SERVER_URL],
            "bearer_methods_supported": ["header"],
            "resource_documentation": "https://developers.brandfetch.com/docs/mcp",
            "resource_metadata": OAUTH_WELL_KNOWN_URL,
        }
    )


async def oauth_protected_resource_mcp(request: Request):
    return JSONResponse(
        {
            "resource": f"{MCP_BASE_URL}/mcp",
            "authorization_servers": [OAUTH_SERVER_URL],
            "bearer_methods_supported": ["header"],
            "resource_documentation": "https://developers.brandfetch.com/docs/mcp",
            "resource_metadata": OAUTH_WELL_KNOWN_MCP_URL,
        }
    )


app = mcp.http_app(
    transport="streamable-http",
    stateless_http=True,
)
mcp.add_middleware(ClientConnectionMiddleware())
app.add_middleware(CredentialsMiddleware)
app.add_middleware(NonEmptyBodyMiddleware)
if os.environ.get("MCP_DEBUG_RPC"):
    app.add_middleware(RpcMethodLogMiddleware)
app.routes.append(Route("/health", health))
app.routes.append(Route(OPENAI_APPS_CHALLENGE_PATH, openai_apps_challenge))
if OAUTH_DISCOVERY_ENABLED:
    app.routes.append(Route(OAUTH_PROTECTED_RESOURCE_PATH, oauth_protected_resource))
    app.routes.append(Route(f"{OAUTH_PROTECTED_RESOURCE_PATH}/mcp", oauth_protected_resource_mcp))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
