"""
AI assistants (MCP, #209).

Admins:
  GET/PUT      /admin/mcp                    - on/off, which assistants, how long, may they save
  POST/DELETE  /admin/mcp/clients            - clients for assistants that can't register themselves
  DELETE       /admin/mcp/connections/{id}   - end anyone's connection
Every user:
  GET/DELETE   /mcp/connections              - their own connections
  POST         /mcp/authorize/details        - what the approval page shows
  POST         /mcp/authorize                - approve or deny
"""
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.permissions import require_permission
from app.core.security import decode_token, get_current_user
from app.mcp_server import oauth
from app.mcp_server.vendors import VENDORS, check_manual_redirect_uri
from app.models.mcp import McpClient
from app.models.organization import Organization
from app.services import audit_service, mcp_service, session_service

router = APIRouter(tags=["mcp"])

VendorId = Literal["claude", "chatgpt", "copilot", "local"]


class McpSettingsPayload(BaseModel):
    enabled: bool
    vendors: list[VendorId] = Field(max_length=10)
    # Left out: kept as they are
    connection_days: int | None = Field(
        default=None, ge=mcp_service.MIN_CONNECTION_DAYS, le=mcp_service.MAX_CONNECTION_DAYS,
    )
    allow_write: bool | None = None


class ManualClientPayload(BaseModel):
    vendor: VendorId = "copilot"
    name: str = Field(min_length=1, max_length=100)
    redirect_uri: str

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Enter a name")
        return v.strip()

    @field_validator("redirect_uri")
    @classmethod
    def _redirect_uri(cls, v: str) -> str:
        return check_manual_redirect_uri(v)


class ApprovalRequest(BaseModel):
    request: str = Field(max_length=20_000)


class ApprovalDecision(ApprovalRequest):
    approve: bool
    allow_write: bool = False


async def _audit(db, user, request: Request, action: str, entity_id: str, label: str | None = None, diff: dict | None = None):
    await audit_service.log(
        db, org_id=str(user.org_id), user_id=str(user.id), actor_label=user.email, action=action, entity_type="mcp",
        entity_id=entity_id, entity_label=label, diff=diff, request=request, risk_level="high",
    )


# ─── Admins ──────────────────────────────────────────────────────────────────

async def _admin_out(db: AsyncSession, org: Organization) -> dict:
    config = (org.settings or {}).get("mcp") or {}
    issuer = mcp_service.issuer_url()
    return {
        "enabled": bool(config.get("enabled")),
        "vendors": [v for v in config.get("vendors") or [] if v in VENDORS],
        "connection_days": mcp_service.connection_days(org),
        "allow_write": mcp_service.writes_allowed(org),
        "unavailable_reason": mcp_service.unavailable_reason(),
        "server_url": mcp_service.server_url(),
        "authorization_url": f"{issuer}/authorize",
        "token_url": f"{issuer}/token",
        "scopes": " ".join(mcp_service.ALL_SCOPES),
        "clients": [
            {"client_id": c.client_id, "name": c.name, "vendor": c.vendor, "redirect_uri": c.redirect_uris[0],
             "created_at": c.created_at}
            for c in await mcp_service.list_manual_clients(db, org.id)
        ],
        "connections": await mcp_service.list_connections(db, org.id),
    }


@router.get("/admin/mcp")
async def get_mcp(db: AsyncSession = Depends(get_db), current_user=Depends(require_permission("users.manage"))):
    org = await db.get(Organization, current_user.org_id)
    return {"data": await _admin_out(db, org), "error": None}


@router.put("/admin/mcp")
async def update_mcp(
    data: McpSettingsPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    if data.enabled:
        if reason := mcp_service.unavailable_reason():
            raise HTTPException(status_code=409, detail=reason)
        if not data.vendors:
            raise HTTPException(status_code=422, detail="Choose at least one assistant")
    org = await db.get(Organization, current_user.org_id)
    await mcp_service.save_settings(db, org, data.enabled, data.vendors, data.connection_days, data.allow_write)
    await _audit(
        db, current_user, request, "mcp.settings_updated", str(org.id), diff=data.model_dump(exclude_none=True),
    )
    await db.commit()
    return {"data": await _admin_out(db, org), "error": None}


@router.post("/admin/mcp/clients", status_code=201)
async def create_client(
    data: ManualClientPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """The client secret is only in this answer."""
    org = await db.get(Organization, current_user.org_id)
    client, secret = await mcp_service.create_manual_client(
        db, org, data.vendor, data.name, data.redirect_uri, current_user.id,
    )
    await _audit(
        db, current_user, request, "mcp.client_created", client.client_id, client.name,
        {"vendor": client.vendor, "redirect_uri": client.redirect_uris[0]},
    )
    await db.commit()
    return {"data": {"client_id": client.client_id, "client_secret": secret}, "error": None}


@router.delete("/admin/mcp/clients/{client_id}", status_code=204)
async def delete_client(
    client_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Also ends every connection made with it."""
    client = await db.get(McpClient, str(client_id))
    if client is None or client.org_id != current_user.org_id:
        raise HTTPException(status_code=404, detail="Client not found")
    await _audit(db, current_user, request, "mcp.client_deleted", client.client_id, client.name)
    await db.delete(client)
    await db.commit()


@router.delete("/admin/mcp/connections/{connection_id}", status_code=204)
async def end_any_connection(
    connection_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    if not await mcp_service.end_connection(db, connection_id, current_user.org_id):
        raise HTTPException(status_code=404, detail="Connection not found")
    await _audit(db, current_user, request, "mcp.disconnected", str(connection_id))
    await db.commit()


# ─── Every user ──────────────────────────────────────────────────────────────

@router.get("/mcp/connections")
async def my_connections(db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    return {"data": await mcp_service.list_connections(db, current_user.org_id, current_user.id), "error": None}


@router.delete("/mcp/connections/{connection_id}", status_code=204)
async def end_my_connection(
    connection_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not await mcp_service.end_connection(db, connection_id, current_user.org_id, current_user.id):
        raise HTTPException(status_code=404, detail="Connection not found")
    await _audit(db, current_user, request, "mcp.disconnected", str(connection_id))
    await db.commit()


async def _read_request(db: AsyncSession, token: str, user) -> tuple[dict, McpClient]:
    try:
        request, client = await oauth.read_request(db, token)
    except oauth.InvalidRequestError:
        raise HTTPException(
            status_code=400, detail="This request is no longer valid. Start the connection again in your assistant.",
        )
    if client.org_id != user.org_id:
        raise HTTPException(status_code=403, detail="Your account can't connect this assistant")
    return request, client


@router.post("/mcp/authorize/details")
async def approval_details(
    data: ApprovalRequest, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user),
):
    request, client = await _read_request(db, data.request, current_user)
    org = await db.get(Organization, client.org_id)
    return {
        "data": {
            "vendor": client.vendor,
            "assistant": VENDORS[client.vendor].label,
            # Chosen by the app itself, or by an admin; only the host below is certain
            "client_name": client.name,
            "host": urlsplit(request["redirect_uri"]).hostname,
            "can_write": oauth.may_write(request, current_user, org),
            "days": mcp_service.connection_days(org),
        },
        "error": None,
    }


async def _live_session_user(
    current_user=Depends(get_current_user),
    raw_refresh: str | None = Cookie(default=None, alias=session_service.REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    """The user, if this browser's session is still on. An access token alone is
    not enough: it outlives "sign out everywhere" by up to 15 minutes, and a
    stolen one must not become a 30-day connection."""
    try:
        payload = decode_token(raw_refresh or "", expected_type="refresh")
        if payload.get("sub") != str(current_user.id):
            raise HTTPException(status_code=401)
        if current_user.mfa_enabled and not payload.get("mfa_verified"):
            raise HTTPException(status_code=401)
        # Checks the absolute lifetime and "sign out everywhere"
        session_service.continue_session(
            Response(), current_user, await session_service.get_policy(db, current_user.org_id), payload,
        )
    except HTTPException:
        raise HTTPException(status_code=401, detail="Your session has ended. Sign in again, then approve.")
    return current_user


@router.post("/mcp/authorize")
async def decide(
    data: ApprovalDecision, db: AsyncSession = Depends(get_db), current_user=Depends(_live_session_user),
):
    """Called by the approval page with the user's access token, which another
    site doesn't have, and the session cookie of their browser. The page then
    goes to the returned address."""
    request, client = await _read_request(db, data.request, current_user)
    if not data.approve:
        return {"data": {"redirect_to": oauth.denied_url(request)}, "error": None}
    redirect_to = await oauth.approve(db, request, client, current_user, data.allow_write)
    await db.commit()
    return {"data": {"redirect_to": redirect_to}, "error": None}
