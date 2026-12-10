"""
Admin endpoints - org settings, cloud storage config, SSO and LDAP config.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as app_settings
from app.core.database import get_db
from app.core.feature_flags import check_feature
from app.core.limiter import limiter
from app.core.permissions import require_permission
from app.models.ldap_config import LDAPConfig
from app.models.organization import Organization
from app.models.storage import StorageConfig
from app.schemas.admin import (
    LDAPConfigIn,
    LDAPConfigOut,
    LDAPConfigUpdate,
    LDAPTestRequest,
    OrgSettingsUpdate,
    SSOConfigOut,
    SSOConfigUpdate,
    SSOTestRequest,
    StorageConfigCreate,
    StorageConfigOut,
)
from app.services import audit_service, ldap_service, sso_service
from app.services.integration_service import encrypt_config
from app.services.storage.resolver import (
    get_storage_backend,
    get_storage_backend_from_config,
)

router = APIRouter(prefix="/admin", tags=["admin"])


# ── Org settings ──────────────────────────────────────────────────────────────

@router.get("/org")
async def get_org(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Get org settings."""
    result = await db.execute(
        select(Organization).where(
            Organization.id == uuid.UUID(str(current_user.org_id))
        )
    )
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Org not found")

    return {
        "data": {
            "id": str(org.id),
            "name": org.name,
            "slug": org.slug,
            "plan": org.plan,
            "settings": org.settings or {},
            # Server defaults, for orgs without their own session timeouts.
            "session_defaults": {
                "idle_minutes": app_settings.SESSION_IDLE_TIMEOUT_MINUTES,
                "max_hours": app_settings.SESSION_MAX_HOURS,
            },
        },
        "error": None,
    }


@router.patch("/org")
@router.put("/org")
async def update_org(
    data: OrgSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Update org settings."""
    result = await db.execute(
        select(Organization).where(
            Organization.id == uuid.UUID(str(current_user.org_id))
        )
    )
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Org not found")

    changes: dict = {}
    if data.name is not None:
        changes["name"] = data.name
        org.name = data.name

    settings_patch: dict = dict(org.settings or {})
    if data.allow_registration is not None:
        settings_patch["allow_registration"] = data.allow_registration
        changes["allow_registration"] = data.allow_registration
    if data.invite_only is not None:
        settings_patch["invite_only"] = data.invite_only
        changes["invite_only"] = data.invite_only
    if data.mfa_required is not None:
        settings_patch["mfa_required"] = data.mfa_required
        changes["mfa_required"] = data.mfa_required
    if data.logo_url is not None:
        # "" clears the logo (#167)
        if data.logo_url:
            settings_patch["logo_url"] = data.logo_url
        else:
            settings_patch.pop("logo_url", None)
        changes["logo_url"] = data.logo_url
    if data.accent_color is not None:
        settings_patch["accent_color"] = data.accent_color
        changes["accent_color"] = data.accent_color
    # Session timeouts (#123): 0 removes the override (server default again).
    # Applies to existing sessions at their next refresh.
    for key in ("session_idle_minutes", "session_max_hours"):
        value = getattr(data, key)
        if value is None:
            continue
        if value == 0:
            settings_patch.pop(key, None)
        else:
            settings_patch[key] = value
        changes[key] = value

    # Unconditionally: removing the last override leaves it empty.
    org.settings = settings_patch

    await db.flush()
    await db.commit()

    if changes:
        await audit_service.log(
            db,
            org_id=str(current_user.org_id),
            user_id=str(current_user.id),
            action="org.settings_updated",
            entity_type="organization",
            entity_id=str(org.id),
            diff=changes,
        )
        await db.commit()

    return {
        "data": {
            "id": str(org.id),
            "name": org.name,
            "slug": org.slug,
            "plan": org.plan,
            "settings": org.settings or {},
            # Server defaults, for orgs without their own session timeouts.
            "session_defaults": {
                "idle_minutes": app_settings.SESSION_IDLE_TIMEOUT_MINUTES,
                "max_hours": app_settings.SESSION_MAX_HOURS,
            },
        },
        "error": None,
    }


# ── Storage config ────────────────────────────────────────────────────────────

@router.get("/storage")
async def get_storage_config(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("storage.manage")),
):
    """Get the current storage config (config values redacted)."""
    result = await db.execute(
        select(StorageConfig).where(
            StorageConfig.org_id == uuid.UUID(str(current_user.org_id))
        )
    )
    config_row = result.scalar_one_or_none()
    if not config_row:
        return {"data": None, "error": None}

    return {
        "data": StorageConfigOut.model_validate(config_row),
        "error": None,
    }


@router.put("/storage")
async def update_storage_config(
    data: StorageConfigCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("storage.manage")),
):
    """Save (but do not activate) a storage config. Config is Fernet-encrypted."""
    if not check_feature("cloud_storage"):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Cloud storage requires a pro or enterprise license",
        )

    encrypted_cfg = encrypt_config({k: str(v) if not isinstance(v, str) else v
                                     for k, v in data.config.items()})

    result = await db.execute(
        select(StorageConfig).where(
            StorageConfig.org_id == uuid.UUID(str(current_user.org_id))
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.backend = data.backend
        existing.config = encrypted_cfg
        await db.flush()
        row = existing
    else:
        row = StorageConfig(
            org_id=uuid.UUID(str(current_user.org_id)),
            backend=data.backend,
            config=encrypted_cfg,
            is_active=False,
        )
        db.add(row)
        await db.flush()

    await db.commit()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="storage.config_updated",
        entity_type="storage_config",
        entity_id=str(row.id),
        diff={"backend": data.backend},
    )
    await db.commit()

    return {"data": StorageConfigOut.model_validate(row), "error": None}


@router.post("/storage/test")
async def test_storage_config(
    data: StorageConfigCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("storage.manage")),
):
    """Test connectivity with the provided (unsaved) storage config."""
    if not check_feature("cloud_storage"):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Cloud storage requires a pro or enterprise license",
        )

    # Build a temporary config row-like object for the resolver
    class _TempConfig:
        def __init__(self, backend: str, cfg: dict):
            self.backend = backend
            self.config = cfg

    try:
        backend_instance = get_storage_backend_from_config(
            _TempConfig(data.backend, data.config)
        )
        ok = await backend_instance.test_connection()
        return {"data": {"ok": ok, "error": None if ok else "Connection test failed"}, "error": None}
    except Exception as exc:
        return {"data": {"ok": False, "error": str(exc)[:200]}, "error": None}


@router.post("/storage/switch")
async def switch_storage_backend(
    data: StorageConfigCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("storage.manage")),
):
    """Save, activate, and clear resolver cache for the new storage backend."""
    if not check_feature("cloud_storage"):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Cloud storage requires a pro or enterprise license",
        )

    encrypted_cfg = encrypt_config({k: str(v) if not isinstance(v, str) else v
                                     for k, v in data.config.items()})

    result = await db.execute(
        select(StorageConfig).where(
            StorageConfig.org_id == uuid.UUID(str(current_user.org_id))
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.backend = data.backend
        existing.config = encrypted_cfg
        existing.is_active = True
        await db.flush()
        row = existing
    else:
        row = StorageConfig(
            org_id=uuid.UUID(str(current_user.org_id)),
            backend=data.backend,
            config=encrypted_cfg,
            is_active=True,
        )
        db.add(row)
        await db.flush()

    await db.commit()

    # Clear the resolver cache so next request picks up the new backend
    get_storage_backend.cache_clear()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="storage.backend_switched",
        entity_type="storage_config",
        entity_id=str(row.id),
        diff={"backend": data.backend},
        risk_level="high",
    )
    await db.commit()

    return {"data": {"ok": True, "backend": data.backend}, "error": None}


# ── SSO config ────────────────────────────────────────────────────────────────

def _require_sso_feature() -> None:
    if not check_feature("sso_oidc"):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="SSO/OIDC requires an enterprise license",
        )


def _sso_out(cfg) -> SSOConfigOut:
    out = SSOConfigOut.model_validate(cfg)
    out.redirect_uri = sso_service.redirect_uri()
    return out


@router.get("/sso")
async def get_sso(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Get SSO config (client_secret redacted). Enterprise only."""
    _require_sso_feature()

    cfg = await sso_service.get_sso_config(db, str(current_user.org_id))
    if not cfg:
        return {"data": None, "error": None}

    return {"data": _sso_out(cfg), "error": None}


@router.post("/sso/test")
async def test_sso_connection(
    data: SSOTestRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Check tenant, client ID and secret against Entra without saving anything.
    A failed check is still a 200: the result says what failed."""
    _require_sso_feature()

    result = await sso_service.check_connection(data.tenant_id, data.client_id, data.client_secret)
    result["redirect_uri"] = sso_service.redirect_uri()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="sso.connection_tested",
        entity_type="sso_config",
        entity_id=str(current_user.org_id),
        diff={"ok": result["ok"], "step": result["step"], "tenant_id": data.tenant_id.strip()},
    )
    await db.commit()
    return {"data": result, "error": None}


@router.put("/sso")
async def update_sso(
    data: SSOConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Create or update SSO config. Enterprise only.

    Every save carries the client secret. A save that leaves SSO enabled
    re-checks the credentials against Entra first and is refused if they fail,
    so SSO can never be on with credentials nobody has verified.
    """
    _require_sso_feature()

    existing = await sso_service.get_sso_config(db, str(current_user.org_id))
    will_be_enabled = data.is_enabled if data.is_enabled is not None else bool(existing and existing.is_enabled)
    if will_be_enabled:
        tenant_id = (data.tenant_id or (existing.tenant_id if existing else None) or "").strip()
        client_id = (data.client_id or (existing.client_id if existing else None) or "").strip()
        if not tenant_id or not client_id:
            raise HTTPException(
                status_code=400,
                detail="Tenant ID and Client ID are required to enable SSO",
            )
        check = await sso_service.check_connection(tenant_id, client_id, data.client_secret)
        if not check["ok"]:
            raise HTTPException(
                status_code=400,
                detail=f"Connection test failed, SSO not saved: {check['message']}",
            )

    patch = data.model_dump(exclude_none=True)
    cfg = await sso_service.upsert_sso_config(db, str(current_user.org_id), patch)
    await db.commit()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="sso.config_updated",
        entity_type="sso_config",
        entity_id=str(cfg.id),
        diff={k: v for k, v in patch.items() if k != "client_secret"},
    )
    await db.commit()

    return {"data": _sso_out(cfg), "error": None}


# ── LDAP config ───────────────────────────────────────────────────────────────

async def _ldap_bind_password(db: AsyncSession, org_id, data: LDAPConfigIn) -> str:
    """The password to use: the one submitted, else the saved one, but only for
    the same servers and account it was saved for."""
    if data.bind_password:
        return data.bind_password
    saved = await ldap_service.get_config(db, org_id)
    if saved is None or ldap_service.connection_target(saved) != ldap_service.connection_target(data):
        raise HTTPException(
            status_code=400,
            detail="Enter the password of the service account. It is needed again when the servers, "
                   "the encryption or the account change.",
        )
    return ldap_service.decrypt_bind_password(saved)


@router.get("/ldap")
async def get_ldap(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """LDAP sign-in config, without the service account's password."""
    cfg = await ldap_service.get_config(db, current_user.org_id)
    return {"data": LDAPConfigOut.model_validate(cfg) if cfg else None, "error": None}


@router.post("/ldap/test")
@limiter.limit("20/minute")
async def test_ldap_connection(
    request: Request,
    data: LDAPTestRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Check the config without saving it, and optionally which groups and role
    a user would get. A failed check is still a 200: the result says what failed."""
    password = await _ldap_bind_password(db, current_user.org_id, data)
    result = await ldap_service.check_connection(data, password, data.test_username)
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="ldap.connection_tested",
        entity_type="ldap_config",
        entity_id=str(current_user.org_id),
        diff={"ok": result["ok"], "step": result["step"], "servers": data.servers},
    )
    await db.commit()
    return {"data": result, "error": None}


@router.put("/ldap")
@limiter.limit("20/minute")
async def update_ldap(
    request: Request,
    data: LDAPConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Save the LDAP config. With sign-in enabled, the connection is checked
    first and nothing is saved if it fails."""
    password = await _ldap_bind_password(db, current_user.org_id, data)
    if data.is_enabled:
        if not data.role_mappings and not data.default_role:
            raise HTTPException(
                status_code=400,
                detail="Map at least one group or choose a default role. Otherwise nobody can sign in with LDAP.",
            )
        check = await ldap_service.check_connection(data, password)
        if not check["ok"]:
            raise HTTPException(status_code=400, detail=f"Connection test failed, nothing was saved: {check['message']}")

    values = data.model_dump(exclude={"bind_password", "accept_unencrypted"})
    cfg = await ldap_service.get_config(db, current_user.org_id)
    if cfg is None:
        cfg = LDAPConfig(org_id=current_user.org_id)
        db.add(cfg)
    for key, value in values.items():
        setattr(cfg, key, value)
    cfg.bind_password = ldap_service.encrypt_bind_password(password)
    await db.flush()
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="ldap.config_updated",
        entity_type="ldap_config",
        entity_id=str(cfg.id),
        diff={k: v for k, v in values.items() if k != "ca_certificate"},
        request=request,
        risk_level="high",
    )
    await db.commit()
    return {"data": LDAPConfigOut.model_validate(cfg), "error": None}
