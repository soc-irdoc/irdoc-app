"""OAuth for AI assistants. The MCP SDK does the protocol (parameters, PKCE, client
authentication); this decides who gets what and stores it.

    assistant -> /authorize -> IRDoc's approval page, where the user is signed in
    as usual (password, LDAP or SSO, with MFA) -> code -> /token -> /api/mcp

Access is checked in the database on every call, so it ends at once when the
user is deactivated, signs out everywhere, revokes it, or an admin turns it off.
"""
import hashlib
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.config import settings
from app.core.permissions import has_permission
from app.core.security import ALGORITHM
from app.mcp_server.vendors import vendor_of
from app.models.mcp import McpClient, McpConnection, McpToken
from app.models.organization import Organization
from app.models.user import User
from app.services import audit_service, mcp_service
from app.services.mcp_service import ALL_SCOPES, SCOPE_READ, SCOPE_WRITE

logger = logging.getLogger(__name__)

REQUEST_LIFETIME = timedelta(minutes=15)  # time to sign in and approve
CODE_LIFETIME = timedelta(minutes=2)
ACCESS_LIFETIME = timedelta(hours=1)
# An assistant that lost the answer to its refresh request may repeat it
REFRESH_GRACE = timedelta(seconds=30)

_CODE_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")  # SHA-256, base64url

# What a role needs to save texts. Without it a user can only allow reading.
WRITE_PERMISSION = "incidents.update"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _same_url(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


async def _find_client(db: AsyncSession, client_id: str) -> McpClient | None:
    """The client, if its vendor is allowed right now."""
    row = (await db.execute(
        select(McpClient, Organization)
        .join(Organization, Organization.id == McpClient.org_id)
        .where(McpClient.client_id == client_id)
    )).first()
    if row is None or row[0].vendor not in mcp_service.allowed_vendors(row[1]):
        return None
    return row[0]


# ─── The approval page ───────────────────────────────────────────────────────

class InvalidRequestError(Exception):
    """The approval request expired, was changed, or is no longer allowed."""


async def read_request(db: AsyncSession, request_token: str) -> tuple[dict, McpClient]:
    try:
        request = jwt.decode(request_token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise InvalidRequestError from exc
    if request.get("type") != "mcp_authorize":
        raise InvalidRequestError
    client = await _find_client(db, request["client_id"])
    if client is None or request["redirect_uri"] not in client.redirect_uris:
        raise InvalidRequestError
    return request, client


def may_write(request: dict, user: User, org: Organization | None) -> bool:
    return (
        SCOPE_WRITE in request["scopes"] and has_permission(user.role, WRITE_PERMISSION)
        and mcp_service.writes_allowed(org)
    )


def denied_url(request: dict) -> str:
    return construct_redirect_uri(request["redirect_uri"], error="access_denied", state=request["state"])


async def approve(db: AsyncSession, request: dict, client: McpClient, user: User, allow_write: bool) -> str:
    """Record the user's approval. Returns the address that hands the assistant its code."""
    org = await db.get(Organization, client.org_id)
    scopes = [SCOPE_READ]
    if allow_write and may_write(request, user, org):
        scopes.append(SCOPE_WRITE)
    now = datetime.now(UTC)
    connection = McpConnection(
        client_id=client.client_id, user_id=user.id, scopes=scopes, token_version=user.token_version,
        # Then the user has to approve again
        expires_at=now + timedelta(days=mcp_service.connection_days(org)),
    )
    db.add(connection)
    await db.flush()
    code = secrets.token_urlsafe(32)
    db.add(McpToken(
        token_hash=_hash(code), connection_id=connection.id, kind="code", scopes=scopes, expires_at=now + CODE_LIFETIME,
        data={k: request[k] for k in ("redirect_uri", "explicit", "code_challenge")},
    ))
    await db.flush()
    return construct_redirect_uri(request["redirect_uri"], code=code, state=request["state"])


# ─── What the SDK asks for ───────────────────────────────────────────────────

class IRDocOAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with database.AsyncSessionLocal() as db:
            client = await _find_client(db, client_id)
            if client is None:
                return None
            secret = mcp_service.client_secret(client)
            return OAuthClientInformationFull.model_validate({
                "client_id": client.client_id,
                "client_secret": secret,
                "client_name": client.name,
                "redirect_uris": client.redirect_uris,
                "token_endpoint_auth_method": "client_secret_post" if secret else "none",
                # Any of ours may be asked for; the user decides on the approval page
                "scope": " ".join(ALL_SCOPES),
            })

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not await self._register(client_info):
            raise RegistrationError(
                "invalid_redirect_uri", "This assistant is not allowed. An IRDoc admin can allow it in Integrations.",
            )

    async def _register(self, client_info: OAuthClientInformationFull) -> bool:
        uris = [str(uri) for uri in client_info.redirect_uris or []]
        vendor = vendor_of(uris)
        async with database.AsyncSessionLocal() as db:
            org = await mcp_service.get_default_org(db)
            if vendor is None or vendor not in mcp_service.allowed_vendors(org):
                logger.warning("MCP: registration refused for redirect addresses %s", uris[:3])
                return False
            await mcp_service.delete_abandoned(db)
            db.add(McpClient(
                client_id=client_info.client_id, org_id=org.id, vendor=vendor,
                name=(client_info.client_name or "").strip()[:100] or "Unnamed app", redirect_uris=uris,
                secret_encrypted=(
                    mcp_service.encrypt_client_secret(client_info.client_secret) if client_info.client_secret else None
                ),
            ))
            await db.commit()
            return True

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if not _CODE_CHALLENGE.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge must be an S256 challenge")
        if params.resource and not _same_url(params.resource, mcp_service.server_url()):
            raise AuthorizeError("invalid_target", "Unknown resource")
        # Signed instead of stored: nothing is kept for people who never approve
        request = jwt.encode(
            {
                "type": "mcp_authorize",
                "exp": datetime.now(UTC) + REQUEST_LIFETIME,
                "client_id": client.client_id,
                "redirect_uri": str(params.redirect_uri),
                "explicit": params.redirect_uri_provided_explicitly,
                "code_challenge": params.code_challenge,
                "state": params.state,
                "scopes": params.scopes or ALL_SCOPES,
            },
            settings.SECRET_KEY,
            algorithm=ALGORITHM,
        )
        # In the fragment: never sent to a server, so it is in no access log
        return f"{mcp_service.base_url()}/connect-assistant#request={request}"

    # ── Codes and refresh tokens ─────────────────────────────────────────────

    async def _load(
        self, db: AsyncSession, token: str, kind: str, client_id: str | None = None,
    ) -> tuple[McpToken, McpConnection, User] | None:
        """A token that still gives access to what it was issued for."""
        row = (await db.execute(
            select(McpToken, McpConnection, User, McpClient, Organization)
            .join(McpConnection, McpConnection.id == McpToken.connection_id)
            .join(User, User.id == McpConnection.user_id)
            .join(McpClient, McpClient.client_id == McpConnection.client_id)
            .join(Organization, Organization.id == McpClient.org_id)
            .where(McpToken.token_hash == _hash(token), McpToken.kind == kind)
        )).first()
        if row is None:
            return None
        stored, connection, user, client, org = row
        now = datetime.now(UTC)
        if (
            (client_id is not None and client.client_id != client_id)
            or stored.expires_at <= now or connection.expires_at <= now
            or not user.is_active or user.org_id != org.id or user.token_version != connection.token_version
            or client.vendor not in mcp_service.allowed_vendors(org)
        ):
            return None
        return stored, connection, user

    async def _end_if_stolen(self, db: AsyncSession, stored: McpToken, connection: McpConnection) -> bool:
        """A code or refresh token that comes back after it was used is in two
        hands. Nobody can tell which one is right, so the connection ends."""
        if stored.used_at is None:
            return False
        if stored.kind == "refresh" and datetime.now(UTC) - stored.used_at < REFRESH_GRACE:
            return False
        logger.warning("MCP: a used %s was presented again, connection %s ended", stored.kind, connection.id)
        await db.delete(connection)
        await db.commit()
        return True

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str,
    ) -> AuthorizationCode | None:
        async with database.AsyncSessionLocal() as db:
            found = await self._load(db, authorization_code, "code", client.client_id)
            if found is None or await self._end_if_stolen(db, *found[:2]):
                return None
            stored, _, user = found
            return AuthorizationCode(
                code=authorization_code, scopes=stored.scopes, expires_at=stored.expires_at.timestamp(),
                client_id=client.client_id, code_challenge=stored.data["code_challenge"],
                redirect_uri=stored.data["redirect_uri"], redirect_uri_provided_explicitly=stored.data["explicit"],
                resource=mcp_service.server_url(), subject=str(user.id),
            )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        tokens = await self._exchange_code(client, authorization_code.code)
        if tokens is None:
            raise TokenError("invalid_grant")
        return tokens

    async def _exchange_code(self, client: OAuthClientInformationFull, code: str) -> OAuthToken | None:
        async with database.AsyncSessionLocal() as db:
            used = await self._use(db, code, "code", client.client_id)
            if used is None:
                return None
            connection, user = used
            # Connecting again replaces the earlier connection
            await db.execute(delete(McpConnection).where(
                McpConnection.client_id == client.client_id, McpConnection.user_id == user.id,
                McpConnection.id != connection.id,
            ))
            await audit_service.log(
                db, org_id=str(user.org_id), user_id=str(user.id), actor_label=user.email, action="mcp.connected",
                entity_type="mcp_connection", entity_id=str(connection.id), entity_label=client.client_name,
                diff={"scopes": connection.scopes},
            )
            return await self._issue(db, connection, connection.scopes)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        async with database.AsyncSessionLocal() as db:
            found = await self._load(db, refresh_token, "refresh", client.client_id)
            if found is None or await self._end_if_stolen(db, *found[:2]):
                return None
            stored, _, user = found
            return RefreshToken(
                token=refresh_token, client_id=client.client_id, scopes=[*stored.scopes, mcp_service.SCOPE_OFFLINE],
                expires_at=int(stored.expires_at.timestamp()), resource=mcp_service.server_url(), subject=str(user.id),
            )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str],
    ) -> OAuthToken:
        tokens = None
        async with database.AsyncSessionLocal() as db:
            used = await self._use(db, refresh_token.token, "refresh", client.client_id)
            if used is not None:
                connection = used[0]
                tokens = await self._issue(db, connection, [s for s in connection.scopes if s in scopes])
        if tokens is None:
            raise TokenError("invalid_grant")
        return tokens

    async def _use(self, db: AsyncSession, token: str, kind: str, client_id: str) -> tuple[McpConnection, User] | None:
        """Mark it as used. Of two requests at the same moment, only one gets through."""
        found = await self._load(db, token, kind, client_id)
        if found is None:
            return None
        stored, connection, user = found
        used = await db.execute(
            update(McpToken)
            .where(McpToken.token_hash == stored.token_hash, McpToken.used_at.is_(None))
            .values(used_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        if used.rowcount != 1 and kind == "code":
            return None
        return connection, user

    async def _issue(self, db: AsyncSession, connection: McpConnection, scopes: list[str]) -> OAuthToken:
        now = datetime.now(UTC)
        # Only the newest refresh token stays usable. One that was handed out
        # twice (within the grace period) leaves two chains; the older one is
        # then a reused token and ends the connection when it comes back.
        await db.execute(
            update(McpToken)
            .where(McpToken.connection_id == connection.id, McpToken.kind == "refresh", McpToken.used_at.is_(None))
            .values(used_at=now)
            .execution_options(synchronize_session=False)
        )
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        access_until = min(now + ACCESS_LIFETIME, connection.expires_at)
        db.add_all([
            McpToken(token_hash=_hash(access), connection_id=connection.id, kind="access", scopes=scopes, expires_at=access_until),
            McpToken(
                token_hash=_hash(refresh), connection_id=connection.id, kind="refresh", scopes=connection.scopes,
                expires_at=connection.expires_at,
            ),
        ])
        connection.last_used_at = now
        await db.commit()
        return OAuthToken(
            access_token=access, refresh_token=refresh, expires_in=int((access_until - now).total_seconds()),
            scope=" ".join(scopes),
        )

    # ── Access ───────────────────────────────────────────────────────────────

    async def load_access_token(self, token: str) -> AccessToken | None:
        async with database.AsyncSessionLocal() as db:
            found = await self._load(db, token, "access")
            if found is None:
                return None
            stored, connection, user = found
            now = datetime.now(UTC)
            if connection.last_used_at is None or now - connection.last_used_at > timedelta(minutes=1):
                connection.last_used_at = now
                await db.commit()
            return AccessToken(
                token=token, client_id=connection.client_id, scopes=stored.scopes,
                expires_at=int(stored.expires_at.timestamp()), resource=mcp_service.server_url(), subject=str(user.id),
            )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        async with database.AsyncSessionLocal() as db:
            await db.execute(delete(McpConnection).where(
                McpConnection.id.in_(select(McpToken.connection_id).where(McpToken.token_hash == _hash(token.token)))
            ))
            await db.commit()


provider = IRDocOAuthProvider()
