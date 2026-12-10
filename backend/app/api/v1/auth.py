from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.core.security import (
    create_mfa_challenge_token,
    create_mfa_setup_token,
    decode_token,
    get_current_user,
)
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    SetupRequest,
    TokenResponse,
    UpdateProfileRequest,
    UserOut,
)
from app.services import audit_service, auth_service, ldap_service, session_service

router = APIRouter(prefix="/auth", tags=["auth"])

PROFILE_SAFE_FIELDS = {"full_name", "timezone", "theme"}


@router.get("/setup-status")
async def setup_status(db: AsyncSession = Depends(get_db)):
    """Check if first-run setup is needed, and how people sign in."""
    done = await auth_service.setup_complete(db)
    ldap_enabled = await ldap_service.get_enabled_config(db) is not None
    return {"data": {"setup_complete": done, "ldap_enabled": ldap_enabled}}


@router.post("/setup", status_code=201)
async def setup(data: SetupRequest, response: Response, db: AsyncSession = Depends(get_db)):
    """First-run: create default org + admin user."""
    user = await auth_service.perform_setup(db, data.email, data.full_name, data.password, data.org_name)
    access, session = await session_service.open_session(db, response, user)
    return {
        "data": TokenResponse(access_token=access),
        "user": UserOut.model_validate(user),
        "meta": {"session": session},
    }


@router.post("/register", status_code=201)
async def register(data: RegisterRequest, response: Response, db: AsyncSession = Depends(get_db)):
    if not settings.ALLOW_REGISTRATION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Open registration is disabled. Contact your admin for an invite.",
        )
    from sqlalchemy import select

    from app.models.organization import Organization
    result = await db.execute(select(Organization).where(Organization.slug == "default"))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No default organization. Complete setup first.",
        )
    user = await auth_service.register_user(db, data.email, data.full_name, data.password, str(org.id))
    access, session = await session_service.open_session(db, response, user)
    return {
        "data": TokenResponse(access_token=access),
        "user": UserOut.model_validate(user),
        "meta": {"session": session},
    }


@router.post("/login")
@limiter.limit("10/minute")
async def login(data: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    from app.models.organization import Organization

    user = await auth_service.authenticate(db, data.email, data.password)

    if not user.org_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User has no organisation assigned",
        )

    # ── MFA branching ────────────────────────────────────────────────────────
    if user.mfa_enabled:
        # User has enrolled MFA - must verify TOTP before receiving real tokens
        challenge_token = create_mfa_challenge_token(str(user.id), str(user.org_id))
        return {
            "data": LoginResponse(mfa_challenge_token=challenge_token).model_dump(),
            "meta": {},
            "error": None,
        }

    org = await db.get(Organization, user.org_id)
    mfa_required = (org.settings or {}).get("mfa_required", False) if org else False

    if mfa_required and not user.mfa_enabled:
        # Org policy requires MFA but user hasn't enrolled - must set up first
        setup_token = create_mfa_setup_token(str(user.id), str(user.org_id))
        return {
            "data": LoginResponse(mfa_setup_token=setup_token).model_dump(),
            "meta": {},
            "error": None,
        }
    # ── Normal login ─────────────────────────────────────────────────────────

    access, session = await session_service.open_session(db, response, user)
    await audit_service.log(
        db,
        org_id=str(user.org_id),
        action="user.login",
        entity_type="auth",
        entity_id=str(user.id),
        actor_label=user.email,
        entity_label=user.email,
        user_id=str(user.id),
        request=request,
    )
    await db.commit()
    return {
        "data": LoginResponse(
            access_token=access,
            user=UserOut.model_validate(user),
        ).model_dump(),
        "meta": {"session": session},
        "error": None,
    }


@router.post("/refresh")
async def refresh_token(
    response: Response,
    db: AsyncSession = Depends(get_db),
    raw_refresh: str | None = Cookie(default=None, alias="refresh_token"),
):
    from app.models.user import User

    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No refresh token")

    payload = decode_token(raw_refresh, expected_type="refresh")
    user = await db.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")

    # Refresh tokens issued before MFA verification must not bypass it.
    if user.mfa_enabled and not payload.get("mfa_verified"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA verification required",
        )

    # Idle timeout, absolute lifetime and revocation (#123).
    policy = await session_service.get_policy(db, user.org_id)
    access, session = session_service.continue_session(response, user, policy, payload)
    return {
        "data": TokenResponse(access_token=access),
        "user": UserOut.model_validate(user),
        "meta": {"session": session},
    }


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    session_service.end_session(response)
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        action="user.logout",
        entity_type="auth",
        entity_id=str(current_user.id),
        actor_label=current_user.email,
        entity_label=current_user.email,
        user_id=str(current_user.id),
        request=request,
    )
    await db.commit()
    return {"data": {"ok": True}}


@router.post("/logout-all")
async def logout_all(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Sign out everywhere: end every session of the current user (#123)."""
    session_service.revoke_all_sessions(current_user)
    session_service.end_session(response)
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        action="user.logout_all",
        entity_type="auth",
        entity_id=str(current_user.id),
        actor_label=current_user.email,
        entity_label=current_user.email,
        user_id=str(current_user.id),
        request=request,
    )
    await db.commit()
    return {"data": {"ok": True}}


@router.get("/me", response_model=UserOut)
async def me(current_user=Depends(get_current_user)):
    return current_user


@router.put("/me", response_model=UserOut)
async def update_me(
    data: UpdateProfileRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    for key, value in data.model_dump(exclude_none=True).items():
        if key in PROFILE_SAFE_FIELDS:
            setattr(current_user, key, value)
    await db.flush()
    return current_user


@router.post("/change-password")
async def change_password(
    data: ChangePasswordRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    await auth_service.change_password(db, current_user, data.current_password, data.new_password)
    # A new password ends the user's other sessions; this one carries on with
    # a fresh cookie (#123).
    session_service.revoke_all_sessions(current_user)
    await db.flush()
    await session_service.open_session(
        db, response, current_user, mfa_verified=bool(current_user.mfa_enabled)
    )
    return {"data": {"ok": True}}
