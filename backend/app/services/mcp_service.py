"""AI assistants (MCP, #209): the org's settings, manual clients and connections."""
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from mcp.shared.auth import OAuthClientInformationFull
from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.mcp_server.vendors import VENDORS
from app.models.mcp import McpClient, McpConnection, McpToken
from app.models.organization import Organization
from app.models.user import User
from app.services import secret_box

_SECRET_LABEL = b"irdoc-mcp-client-secret-v1"

SCOPE_READ = "incidents.read"
SCOPE_WRITE = "incidents.write"
# Asked for by clients that want to stay connected. They all can, see connection_days().
SCOPE_OFFLINE = "offline_access"
ALL_SCOPES = [SCOPE_READ, SCOPE_WRITE, SCOPE_OFFLINE]


# ─── Addresses ───────────────────────────────────────────────────────────────

def base_url() -> str:
    return str(settings.BASE_URL).rstrip("/")


def server_url() -> str:
    """What users enter in their assistant, and what tokens are issued for."""
    return f"{base_url()}/api/mcp"


def issuer_url() -> str:
    return f"{base_url()}/api/mcp/oauth"


def unavailable_reason() -> str | None:
    """OAuth needs HTTPS, except on the developer's own computer."""
    parts = urlsplit(base_url())
    if parts.scheme == "https" or parts.hostname in ("localhost", "127.0.0.1"):
        return None
    return "IRDoc must be reachable over HTTPS. Set up a certificate and an https BASE_URL first."


# ─── Settings ────────────────────────────────────────────────────────────────

def allowed_vendors(org: Organization | None) -> set[str]:
    """Empty when MCP is off."""
    config = _config(org)
    if not config.get("enabled") or unavailable_reason():
        return set()
    return {v for v in config.get("vendors") or [] if v in VENDORS}


# How long an approval lasts before the user has to approve again. Separate from
# the browser session policy: an assistant is used now and then, and its access
# is short-lived anyway, ends with "sign out everywhere" and can be ended by hand.
DEFAULT_CONNECTION_DAYS = 30
MIN_CONNECTION_DAYS = 1
MAX_CONNECTION_DAYS = 90


def _config(org: Organization | None) -> dict:
    return ((org.settings if org else None) or {}).get("mcp") or {}


def connection_days(org: Organization | None) -> int:
    days = _config(org).get("connection_days")
    if not isinstance(days, int) or isinstance(days, bool):
        return DEFAULT_CONNECTION_DAYS
    return min(max(days, MIN_CONNECTION_DAYS), MAX_CONNECTION_DAYS)


def writes_allowed(org: Organization | None) -> bool:
    """Off: assistants may only read, also those that were allowed to save."""
    return _config(org).get("allow_write", True) is not False


async def get_default_org(db: AsyncSession) -> Organization | None:
    """Assistants register before anyone has signed in, so like SSO this is for the default org."""
    return (await db.execute(select(Organization).where(Organization.slug == "default"))).scalar_one_or_none()


async def save_settings(
    db: AsyncSession, org: Organization, enabled: bool, vendors: list[str],
    connection_days: int | None = None, allow_write: bool | None = None,
) -> None:
    """connection_days and allow_write: None keeps what is saved."""
    current = _config(org)
    days = connection_days if connection_days is not None else current.get("connection_days", DEFAULT_CONNECTION_DAYS)
    org.settings = {**(org.settings or {}), "mcp": {
        "enabled": enabled,
        "vendors": sorted(set(vendors)),
        "connection_days": days,
        "allow_write": allow_write if allow_write is not None else writes_allowed(org),
    }}
    # A shorter lifetime counts for existing connections too
    org_clients = select(McpClient.client_id).where(McpClient.org_id == org.id)
    limit = McpConnection.created_at + timedelta(days=days)
    await db.execute(
        update(McpConnection)
        .where(McpConnection.client_id.in_(org_clients), McpConnection.expires_at > limit)
        .values(expires_at=limit)
        .execution_options(synchronize_session=False)
    )
    # Ended now, not paused: switching it on again later must not bring them back
    gone = select(McpClient.client_id).where(
        McpClient.org_id == org.id, McpClient.vendor.not_in(allowed_vendors(org) or {""})
    )
    await db.execute(delete(McpConnection).where(McpConnection.client_id.in_(gone)))


# ─── Clients ─────────────────────────────────────────────────────────────────

def client_secret(client: McpClient) -> str | None:
    return secret_box.decrypt(client.secret_encrypted, _SECRET_LABEL) if client.secret_encrypted else None


def encrypt_client_secret(secret: str) -> str:
    return secret_box.encrypt(secret, _SECRET_LABEL)


async def create_manual_client(
    db: AsyncSession, org: Organization, vendor: str, name: str, redirect_uri: str, user_id,
) -> tuple[McpClient, str]:
    """(client, secret). The secret is shown to the admin once."""
    # As the SDK writes it, so it compares equal later
    redirect_uri = str(OAuthClientInformationFull(client_id="-", redirect_uris=[redirect_uri]).redirect_uris[0])
    secret = secrets.token_urlsafe(32)
    client = McpClient(
        client_id=str(uuid.uuid4()), org_id=org.id, vendor=vendor, name=name, redirect_uris=[redirect_uri],
        secret_encrypted=encrypt_client_secret(secret), created_by=user_id, is_manual=True,
    )
    db.add(client)
    await db.flush()
    await db.refresh(client)
    return client, secret


async def list_manual_clients(db: AsyncSession, org_id) -> list[McpClient]:
    return list((await db.execute(
        select(McpClient).where(McpClient.org_id == org_id, McpClient.is_manual.is_(True)).order_by(McpClient.created_at)
    )).scalars())


async def delete_abandoned(db: AsyncSession) -> None:
    """Expired connections and tokens, and assistants that registered but were never approved."""
    now = datetime.now(UTC)
    await db.execute(delete(McpConnection).where(McpConnection.expires_at < now))
    await db.execute(delete(McpConnection).where(
        McpConnection.last_used_at.is_(None), McpConnection.created_at < now - timedelta(hours=1)
    ))
    # Used refresh tokens stay until they expire: seeing one again means it was stolen
    await db.execute(delete(McpToken).where(McpToken.expires_at < now))
    await db.execute(delete(McpClient).where(
        McpClient.is_manual.is_(False),
        McpClient.created_at < now - timedelta(days=1),
        ~exists().where(McpConnection.client_id == McpClient.client_id),
    ))


# ─── Connections ─────────────────────────────────────────────────────────────

async def list_connections(db: AsyncSession, org_id, user_id=None) -> list[dict]:
    """Active connections of the org, or of one user."""
    query = (
        select(McpConnection, McpClient, User)
        .join(McpClient, McpClient.client_id == McpConnection.client_id)
        .join(User, User.id == McpConnection.user_id)
        .where(
            User.org_id == org_id, McpConnection.last_used_at.is_not(None),
            McpConnection.expires_at > datetime.now(UTC), McpConnection.token_version == User.token_version,
        )
        .order_by(McpConnection.last_used_at.desc())
    )
    if user_id is not None:
        query = query.where(User.id == user_id)
    write_on = writes_allowed(await db.get(Organization, org_id))
    return [
        {
            "id": str(connection.id),
            "assistant": VENDORS[client.vendor].label if client.vendor in VENDORS else client.vendor,
            "client_name": client.name,
            "user_name": user.full_name,
            "user_email": user.email,
            "can_write": SCOPE_WRITE in connection.scopes and write_on,
            "created_at": connection.created_at,
            "last_used_at": connection.last_used_at,
            "expires_at": connection.expires_at,
        }
        for connection, client, user in (await db.execute(query)).all()
    ]


async def end_connection(db: AsyncSession, connection_id: uuid.UUID, org_id, user_id=None) -> bool:
    """False when there is no such connection in the org, or of this user."""
    query = select(McpConnection).join(User, User.id == McpConnection.user_id).where(
        McpConnection.id == connection_id, User.org_id == org_id
    )
    if user_id is not None:
        query = query.where(User.id == user_id)
    connection = (await db.execute(query)).scalar_one_or_none()
    if connection is None:
        return False
    await db.delete(connection)
    await db.flush()
    return True
