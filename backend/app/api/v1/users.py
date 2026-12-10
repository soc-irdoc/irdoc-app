"""
User management + invite endpoints.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.permissions import require_permission
from app.core.security import hash_password
from app.models.mcp import McpConnection
from app.models.user import User
from app.schemas.admin import (
    InviteAccept,
    InviteCreate,
    InviteOut,
    SignInMethodUpdate,
    UserOut,
    UserRoleUpdate,
)
from app.services import (
    audit_service,
    email_service,
    invite_service,
    ldap_service,
    session_service,
    sso_service,
)

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
async def list_users(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.read")),
):
    """List all users in the org."""
    import uuid
    result = await db.execute(
        select(User)
        .where(User.org_id == uuid.UUID(str(current_user.org_id)), User.is_active == True)  # noqa: E712
        .order_by(User.full_name)
    )
    users = result.scalars().all()
    return {
        "data": [UserOut.model_validate(u) for u in users],
        "meta": {"total": len(users)},
        "error": None,
    }


@router.put("/{user_id}/role")
async def update_user_role(
    user_id: str,
    data: UserRoleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Change a user's role. Cannot remove the last admin."""
    import uuid

    result = await db.execute(
        select(User).where(
            User.id == uuid.UUID(user_id),
            User.org_id == uuid.UUID(str(current_user.org_id)),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Prevent removing the last admin
    if user.role == "admin" and data.role != "admin":
        count_result = await db.execute(
            select(func.count()).select_from(User).where(
                User.org_id == uuid.UUID(str(current_user.org_id)),
                User.role == "admin",
                User.is_active == True,  # noqa: E712
            )
        )
        admin_count = count_result.scalar() or 0
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote the last admin in the organization",
            )

    old_role = user.role
    user.role = data.role
    await db.flush()
    await db.commit()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="user.role_changed",
        entity_type="user",
        entity_id=user_id,
        diff={"old_role": old_role, "new_role": data.role},
    )
    await db.commit()

    return {"data": UserOut.model_validate(user), "error": None}


@router.put("/{user_id}/deactivate")
async def deactivate_user(
    request: Request,
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Deactivate a user account (soft delete)."""
    import uuid

    result = await db.execute(
        select(User).where(
            User.id == uuid.UUID(user_id),
            User.org_id == uuid.UUID(str(current_user.org_id)),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if str(user.id) == str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate your own account",
        )

    # Prevent deactivating the last admin
    if user.role == "admin":
        count_result = await db.execute(
            select(func.count()).select_from(User).where(
                User.org_id == uuid.UUID(str(current_user.org_id)),
                User.role == "admin",
                User.is_active == True,  # noqa: E712
            )
        )
        admin_count = count_result.scalar() or 0
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot deactivate the last admin in the organization",
            )

    user.is_active = False
    # Ended, not paused: reactivating must not bring sessions or AI assistant
    # connections back (#209)
    session_service.revoke_all_sessions(user)
    await db.execute(delete(McpConnection).where(McpConnection.user_id == user.id))
    await db.flush()
    await db.commit()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="user.deactivated",
        entity_type="user",
        entity_id=user_id,
        actor_label=current_user.email,
        entity_label=user.email,
        risk_level="high",
        request=request,
    )
    await db.commit()

    return {"data": {"ok": True}, "error": None}


@router.put("/{user_id}/reactivate")
async def reactivate_user(
    request: Request,
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Reactivate a previously deactivated user account."""
    import uuid

    result = await db.execute(
        select(User).where(
            User.id == uuid.UUID(user_id),
            User.org_id == current_user.org_id,
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_active:
        raise HTTPException(status_code=400, detail="User is already active")

    user.is_active = True
    await db.flush()
    await db.commit()

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        action="user.reactivated",
        entity_type="user",
        entity_id=user_id,
        actor_label=current_user.email,
        entity_label=user.email,
        user_id=str(current_user.id),
        request=request,
    )
    await db.commit()

    return {"data": {"ok": True}, "error": None}


@router.post("/invite", status_code=201)
async def create_invite(
    data: InviteCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Send an invite email to a new user."""
    invite = await invite_service.create_invite(
        db,
        org_id=str(current_user.org_id),
        invited_by_id=str(current_user.id),
        email=str(data.email),
        role=data.role,
    )
    await db.commit()
    await db.refresh(invite)

    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="user.invited",
        entity_type="user_invite",
        entity_id=str(invite.id),
        diff={"email": str(data.email), "role": data.role},
    )
    await db.commit()

    # Load org name for the email
    import uuid

    from app.models.organization import Organization
    org_result = await db.execute(
        select(Organization).where(
            Organization.id == uuid.UUID(str(current_user.org_id))
        )
    )
    org = org_result.scalar_one_or_none()
    org_name = org.name if org else "IRDoc"

    # Fire-and-forget - don't fail the request if email fails
    try:
        await email_service.send_invite_email(
            to=str(data.email),
            inviter_name=current_user.full_name,
            org_name=org_name,
            token=invite.token,
            db=db,
            org_id=str(current_user.org_id),
        )
    except Exception:
        import logging
        logging.getLogger(__name__).warning(
            "Failed to send invite email to %s", data.email, exc_info=True
        )

    out = InviteOut(
        id=str(invite.id),
        email=invite.email,
        role=invite.role,
        expires_at=invite.expires_at,
        accepted_at=invite.accepted_at,
        invited_by_name=current_user.full_name,
    )
    return {"data": out, "error": None}


@router.get("/invite/{token}")
async def validate_invite(token: str, db: AsyncSession = Depends(get_db)):
    """Validate an invite token (public - no auth required)."""
    from datetime import datetime, timezone

    invite = await invite_service.get_invite_by_token(db, token)
    if not invite:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found"
        )
    if invite.accepted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invitation has already been accepted",
        )
    if datetime.now(timezone.utc) > invite.expires_at:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invitation has expired",
        )

    # Load org name
    import uuid

    from app.models.organization import Organization
    org_result = await db.execute(
        select(Organization).where(
            Organization.id == uuid.UUID(str(invite.org_id))
        )
    )
    org = org_result.scalar_one_or_none()

    return {
        "data": {
            "email": invite.email,
            "role": invite.role,
            "org_name": org.name if org else "IRDoc",
            "expires_at": invite.expires_at.isoformat(),
        },
        "error": None,
    }


@router.post("/invite/{token}/accept", status_code=201)
async def accept_invite(
    token: str,
    data: InviteAccept,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Accept an invite and create a new user account. Returns access token + sets refresh cookie."""
    password_hash = hash_password(data.password)
    invite = await invite_service.accept_invite(
        db, token, data.full_name, password_hash
    )
    await db.commit()

    # Fetch the newly created user
    result = await db.execute(select(User).where(User.email == invite.email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="User creation failed",
        )

    access, session = await session_service.open_session(db, response, user)

    await audit_service.log(
        db,
        org_id=str(user.org_id),
        user_id=str(user.id),
        action="user.created",
        entity_type="user",
        entity_id=str(user.id),
        diff={"email": user.email, "role": user.role, "via": "invite"},
    )
    await db.commit()

    from app.schemas.auth import TokenResponse
    from app.schemas.auth import UserOut as AuthUserOut
    return {
        "data": TokenResponse(access_token=access),
        "user": AuthUserOut.model_validate(user),
        "meta": {"session": session},
        "error": None,
    }


@router.get("/invites")
async def list_invites(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """List pending invites for the org."""
    invites = await invite_service.list_invites(db, str(current_user.org_id))

    # Batch fetch all inviters in a single query to avoid N+1
    inviter_ids = {inv.invited_by for inv in invites if inv.invited_by}
    if inviter_ids:
        inviters_result = await db.execute(
            select(User).where(User.id.in_(list(inviter_ids)))
        )
        inviter_map = {str(u.id): u.full_name for u in inviters_result.scalars()}
    else:
        inviter_map = {}

    out = []
    for inv in invites:
        inviter_name = inviter_map.get(str(inv.invited_by)) if inv.invited_by else None
        out.append(InviteOut(
            id=str(inv.id),
            email=inv.email,
            role=inv.role,
            expires_at=inv.expires_at,
            accepted_at=inv.accepted_at,
            invited_by_name=inviter_name,
        ))

    return {
        "data": out,
        "meta": {"total": len(out)},
        "error": None,
    }


@router.post("/{user_id}/mfa/reset")
async def reset_user_mfa(
    user_id: str,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only: clear MFA for a user so they re-enroll on next login."""
    try:
        uid = UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="User not found")

    target = await db.get(User, uid)
    if not target or target.org_id != current_user.org_id:
        raise HTTPException(status_code=404, detail="User not found")

    target.mfa_enabled = False
    target.totp_secret = None
    target.backup_codes = None
    target.mfa_enrolled_at = None
    await db.commit()
    return {"data": {"detail": "MFA reset"}, "meta": {}, "error": None}


@router.post("/{user_id}/sso/reset")
async def reset_user_sso_link(
    user_id: str,
    request: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only: forget which SSO identity a user is linked to, e.g. because
    their Entra account was recreated. Their next SSO sign-in links again."""
    try:
        uid = UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="User not found")

    target = await db.get(User, uid)
    if not target or target.org_id != current_user.org_id:
        raise HTTPException(status_code=404, detail="User not found")
    if not target.sso_linked:
        raise HTTPException(status_code=409, detail="This user has no SSO link")

    target.external_id = None
    session_service.revoke_all_sessions(target)
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        action="user.sso_link_reset",
        entity_type="user",
        entity_id=str(target.id),
        entity_label=target.email,
        request=request,
    )
    await db.commit()
    return {"data": {"detail": "SSO link reset"}, "meta": {}, "error": None}


@router.put("/{user_id}/sign-in-method")
async def change_sign_in_method(
    user_id: UUID,
    data: SignInMethodUpdate,
    request: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only: how an existing user signs in from now on.

    - ldap: with the directory account that has their email. Also links them
      again after that account was recreated.
    - oidc: their next Entra sign-in is linked without asking for the password.
    - local: with the IRDoc password they had before.

    TOTP stays as it is. Not for oneself: a mistake could lock the last admin out.
    """
    target = await db.get(User, user_id)
    if not target or target.org_id != current_user.org_id:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Ask another admin to change how you sign in")
    if data.method == target.auth_provider and data.method != "ldap":
        raise HTTPException(status_code=409, detail="The user already signs in this way")

    old_method = target.auth_provider
    if data.method == "ldap":
        await ldap_service.link_existing_user(db, target)
    else:
        if data.method == "oidc":
            sso = await sso_service.get_sso_config(db, str(current_user.org_id))
            if sso is None or not sso.is_enabled:
                raise HTTPException(status_code=409, detail="SSO is not enabled")
        target.auth_provider = data.method
        target.external_id = None
    session_service.revoke_all_sessions(target)
    await audit_service.log(
        db,
        org_id=str(current_user.org_id),
        user_id=str(current_user.id),
        actor_label=current_user.email,
        action="user.sign_in_method_changed",
        entity_type="user",
        entity_id=str(target.id),
        entity_label=target.email,
        diff={"old_method": old_method, "new_method": data.method},
        request=request,
        risk_level="high",
    )
    await db.commit()
    return {"data": UserOut.model_validate(target), "error": None}


@router.delete("/invites/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Revoke (delete) a pending invite."""
    await invite_service.revoke_invite(db, invite_id, str(current_user.org_id))
    await db.commit()
