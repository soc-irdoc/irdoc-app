"""The HTTP side of the MCP server: /api/mcp, its OAuth endpoints and discovery."""
import base64
import binascii
import logging
from contextlib import asynccontextmanager
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, FastAPI, Request
from mcp.server import MCPServer
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.revoke import RevocationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import FormData
from starlette.responses import JSONResponse
from starlette.routing import Route

from app import __version__
from app.core import database
from app.core.limiter import limiter
from app.mcp_server import tools
from app.mcp_server.oauth import provider
from app.services import mcp_service
from app.services.mcp_service import ALL_SCOPES, SCOPE_READ, SCOPE_WRITE

logger = logging.getLogger(__name__)

MCP_PATH = "/api/mcp"
OAUTH_PATH = "/api/mcp/oauth"
MAX_OAUTH_BODY = 64 * 1024
MAX_MCP_BODY = 1024 * 1024


async def _is_on() -> bool:
    async with database.AsyncSessionLocal() as db:
        return bool(mcp_service.allowed_vendors(await mcp_service.get_default_org(db)))


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not_found", "error_description": "AI assistants are not enabled in IRDoc"}, 404)


# ─── OAuth and discovery ─────────────────────────────────────────────────────

router = APIRouter(include_in_schema=False)

_authenticator = ClientAuthenticator(provider)
_authorize = AuthorizationHandler(provider)
_token = TokenHandler(provider, _authenticator)
_revoke = RevocationHandler(provider, _authenticator)
_register = RegistrationHandler(provider, ClientRegistrationOptions(enabled=True, valid_scopes=ALL_SCOPES))


def _too_large(request: Request) -> bool:
    """Requests without a length are refused too: nothing here needs streaming."""
    length = request.headers.get("content-length", "")
    return request.method == "POST" and not (length.isdigit() and int(length) <= MAX_OAUTH_BODY)


async def _handle(handler, request: Request):
    if _too_large(request):
        return JSONResponse({"error": "invalid_request", "error_description": "Request too large"}, 413)
    return await handler.handle(request) if await _is_on() else _not_found()


async def _credentials_to_form(request: Request) -> None:
    """Accept the client secret in either of the two standard places. The SDK
    wants it where the client said it would be, and also the ID in the form."""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return
    try:
        client_id, _, secret = base64.b64decode(header[6:], validate=True).decode().partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return
    form = await request.form()
    request._form = FormData([
        *((k, v) for k, v in form.multi_items() if k not in ("client_id", "client_secret")),
        ("client_id", unquote(client_id)), ("client_secret", unquote(secret)),
    ])


@router.get(f"{OAUTH_PATH}/authorize")
@limiter.limit("30/minute")
async def authorize(request: Request):
    return await _handle(_authorize, request)


@router.post(f"{OAUTH_PATH}/token")
@limiter.limit("300/minute")  # all users of an assistant can come from one address
async def token(request: Request):
    if not _too_large(request):
        await _credentials_to_form(request)
    return await _handle(_token, request)


@router.post(f"{OAUTH_PATH}/revoke")
@limiter.limit("60/minute")
async def revoke(request: Request):
    if not _too_large(request):
        await _credentials_to_form(request)
    return await _handle(_revoke, request)


@router.post(f"{OAUTH_PATH}/register")
@limiter.limit("20/minute")
async def register(request: Request):
    return await _handle(_register, request)


# Where clients look depends on the specification they follow: the well-known
# part before the path (RFC 8414) or after it (OpenID Connect).
@router.get(f"/.well-known/oauth-authorization-server{OAUTH_PATH}")
@router.get(f"/.well-known/openid-configuration{OAUTH_PATH}")
@router.get(f"{OAUTH_PATH}/.well-known/openid-configuration")
@router.get(f"{OAUTH_PATH}/.well-known/oauth-authorization-server")
async def authorization_server_metadata():
    if not await _is_on():
        return _not_found()
    issuer = mcp_service.issuer_url()
    methods = ["none", "client_secret_post", "client_secret_basic"]
    return JSONResponse({
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "registration_endpoint": f"{issuer}/register",
        "revocation_endpoint": f"{issuer}/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": methods,
        "revocation_endpoint_auth_methods_supported": methods,
        "scopes_supported": ALL_SCOPES,
    })


@router.get(f"/.well-known/oauth-protected-resource{MCP_PATH}")
@router.get("/.well-known/oauth-protected-resource")
async def protected_resource_metadata():
    if not await _is_on():
        return _not_found()
    return JSONResponse({
        "resource": mcp_service.server_url(),
        "authorization_servers": [mcp_service.issuer_url()],
        "scopes_supported": [SCOPE_READ, SCOPE_WRITE],
        "bearer_methods_supported": ["header"],
        "resource_name": "IRDoc",
    })


# ─── The MCP endpoint ────────────────────────────────────────────────────────

class McpEndpoint:
    """The SDK's server as an ASGI app, answering only while MCP is switched on.
    Stateless with plain JSON answers: no streams a proxy would have to let through."""

    def __init__(self):
        base = urlsplit(mcp_service.base_url())
        server = MCPServer(
            name="irdoc", title="IRDoc", version=__version__, instructions=tools.INSTRUCTIONS,
            token_verifier=ProviderTokenVerifier(provider),
            auth=AuthSettings(
                issuer_url=mcp_service.issuer_url(), resource_server_url=mcp_service.server_url(),
                required_scopes=[SCOPE_READ], validate_token_resource=True,
            ),
            subscriptions=False,
        )
        tools.register(server)
        self._app = server.streamable_http_app(
            streamable_http_path=MCP_PATH, json_response=True, stateless_http=True, max_request_body_size=MAX_MCP_BODY,
            transport_security=TransportSecuritySettings(
                # nginx passes the host name without the port
                allowed_hosts=[base.netloc, base.hostname or ""], allowed_origins=[mcp_service.base_url()],
            ),
        )
        self.run = server.session_manager.run

    async def __call__(self, scope, receive, send):
        app = self._app if await _is_on() else _not_found()
        await app(scope, receive, send)


def install(application: FastAPI) -> None:
    application.include_router(router)
    if mcp_service.unavailable_reason():
        application.state.mcp = None  # the SDK refuses an address without HTTPS
        return
    application.state.mcp = McpEndpoint()
    application.router.routes.append(Route(MCP_PATH, endpoint=application.state.mcp))


@asynccontextmanager
async def running(application: FastAPI):
    if application.state.mcp is None:
        yield
        return
    async with application.state.mcp.run():
        yield
