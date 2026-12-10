"""LDAP sign-in (#166): the org's configuration, and the IRDoc account behind a
directory user. ldap_directory does the talking to the server."""
import asyncio
import logging
import secrets
import uuid as _uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ldap_config import LDAPConfig
from app.models.organization import Organization
from app.models.user import User
from app.services import audit_service, ldap_directory, secret_box, sso_service
from app.services.ldap_directory import DirectoryError, DirectorySettings, DirectoryUnavailableError

logger = logging.getLogger(__name__)

_SECRET_LABEL = b"irdoc-ldap-bind-password-v1"

# For the whole exchange, several servers included
TOTAL_TIMEOUT = 30

_UNAVAILABLE = "The company directory can't be reached right now. Try again in a moment."


# ─── Configuration ───────────────────────────────────────────────────────────

async def get_config(db: AsyncSession, org_id) -> LDAPConfig | None:
    return (await db.execute(
        select(LDAPConfig).where(LDAPConfig.org_id == _uuid.UUID(str(org_id)))
    )).scalar_one_or_none()


async def get_enabled_config(db: AsyncSession) -> tuple[Organization, LDAPConfig] | None:
    """Sign-in happens before the org is known, so like SSO it uses the default one."""
    row = (await db.execute(
        select(Organization, LDAPConfig)
        .join(LDAPConfig, LDAPConfig.org_id == Organization.id)
        .where(Organization.slug == "default", LDAPConfig.is_enabled.is_(True))
    )).first()
    return (row[0], row[1]) if row else None


def encrypt_bind_password(password: str) -> str:
    return secret_box.encrypt(password, _SECRET_LABEL)


def decrypt_bind_password(config: LDAPConfig) -> str:
    return secret_box.decrypt(config.bind_password, _SECRET_LABEL) if config.bind_password else ""


def connection_target(source) -> tuple:
    """Where the service account's password goes and how it is protected on the
    way. When any of it changes, the admin has to enter the password again:
    otherwise the stored one could be sent to a server of their choice."""
    return (
        sorted(source.servers or []), source.security, (source.ca_certificate or "").strip(), source.bind_dn,
    )


def directory_settings(source, bind_password: str) -> DirectorySettings:
    """From a saved LDAPConfig or from what an admin submitted."""
    return DirectorySettings(
        preset=source.preset,
        servers=tuple(source.servers),
        security=source.security,
        ca_certificate=source.ca_certificate or None,
        bind_dn=source.bind_dn,
        bind_password=bind_password,
        base_dn=source.base_dn,
        group_base_dn=source.group_base_dn or None,
        user_filter=source.user_filter,
        email_attribute=source.email_attribute,
        name_attribute=source.name_attribute,
        id_attribute=source.id_attribute,
    )


async def _run(function, *args):
    """Run a blocking directory call in a worker thread."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(function, *args), TOTAL_TIMEOUT)
    except TimeoutError as exc:
        raise DirectoryUnavailableError("network", "The directory did not answer in time.") from exc


# ─── Roles ───────────────────────────────────────────────────────────────────

def match_role(group_dns: list[str], config) -> str | None:
    """The role for someone in these groups: the most privileged mapping that
    matches, else the default role. None: no access to IRDoc."""
    from app.core.permissions import ROLE_HIERARCHY

    groups = set()
    for dn in group_dns:
        try:
            groups.add(ldap_directory.normalize_dn(dn))
        except ValueError:  # an odd name must not keep its members out
            logger.warning("LDAP group ignored, its name can't be read: %r", dn)
    matched = [
        role for dn, role in (config.role_mappings or {}).items()
        if role in ROLE_HIERARCHY and ldap_directory.normalize_dn(dn) in groups
    ]
    if matched:
        return max(matched, key=ROLE_HIERARCHY.__getitem__)
    return config.default_role or None


# ─── Connection test ─────────────────────────────────────────────────────────

async def check_connection(source, bind_password: str, test_username: str = "") -> dict:
    """{"ok", "step", "message", "user"}: user is filled in for a test user."""
    try:
        found = await _run(
            ldap_directory.check, directory_settings(source, bind_password), test_username.strip(),
        )
    except DirectoryError as exc:
        return {"ok": False, "step": exc.step, "message": exc.message, "user": None}
    if found is None:
        return {"ok": True, "step": "done", "message": "The connection works.", "user": None}
    user, groups = found
    return {
        "ok": True,
        "step": "done",
        "message": "The connection works and the user was found.",
        "user": {
            "dn": user.dn,
            "email": user.email,
            "full_name": user.full_name,
            "groups": groups,
            "role": match_role(groups, source),
        },
    }


# ─── Sign-in ─────────────────────────────────────────────────────────────────

async def sign_in(db: AsyncSession, username: str, password: str) -> User | None:
    """The IRDoc account of a directory user, created at their first sign-in.
    None: LDAP is off, or the directory doesn't know this name and password."""
    enabled = await get_enabled_config(db)
    if enabled is None:
        return None
    org, config = enabled
    try:
        found = await _run(
            ldap_directory.authenticate,
            directory_settings(config, decrypt_bind_password(config)), username.strip(), password,
        )
    except ldap_directory.PasswordExpiredError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your directory password has expired. Change it, then sign in again.",
        )
    except DirectoryError as exc:
        logger.error("LDAP sign-in failed (%s): %s", exc.step, exc.message)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)
    if found is None:
        return None

    directory_user, groups = found
    role = match_role(groups, config)
    logger.info("LDAP sign-in for %s: %d group(s), role %s", directory_user.dn, len(groups), role or "none")
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has no access to IRDoc. Ask an admin to add you to one of the mapped groups.",
        )
    return await _provision(db, org, directory_user, role)


async def _provision(db: AsyncSession, org: Organization, found: ldap_directory.DirectoryUser, role: str) -> User:
    from app.services import auth_service

    user = (await db.execute(
        select(User).where(User.external_id == found.external_id)
    )).scalar_one_or_none()
    if user is not None:
        sso_service.update_full_name(user, found.full_name)
        await sso_service.sync_role(db, org, user, role, via="ldap")
        return user

    if "@" not in found.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your directory account has no email address, which IRDoc needs. Ask an admin to add one.",
        )
    # Never take over an account because the email matches: whoever can edit a
    # mail attribute in the directory could become any IRDoc user. An admin
    # links existing accounts (link_existing_user).
    if await auth_service.get_user_by_email(db, found.email) is not None:
        logger.warning("LDAP sign-in of %s refused: an IRDoc account with %s already exists", found.dn, found.email)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An IRDoc account with your email already exists. Ask an admin to switch it to LDAP sign-in.",
        )

    user = await auth_service.register_user(
        db,
        email=found.email,
        full_name=found.full_name,
        password=secrets.token_urlsafe(32),  # never used: the directory checks the password
        org_id=str(org.id),
        role=role,
    )
    user.auth_provider = "ldap"
    user.external_id = found.external_id
    await db.flush()
    await audit_service.log(
        db,
        org_id=str(org.id),
        user_id=str(user.id),
        actor_label="LDAP",
        action="user.created",
        entity_type="user",
        entity_id=str(user.id),
        entity_label=user.email,
        diff={"email": user.email, "role": role, "via": "ldap"},
    )
    return user


async def link_existing_user(db: AsyncSession, user: User) -> None:
    """Admin action: from now on `user` signs in with the directory account that
    has their email. It is looked up now and linked by its ID, so nobody can
    slip in by taking over the address later."""
    enabled = await get_enabled_config(db)
    if enabled is None or enabled[0].id != user.org_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="LDAP sign-in is not enabled")
    config = enabled[1]
    try:
        found = await _run(
            ldap_directory.look_up, directory_settings(config, decrypt_bind_password(config)), user.email,
        )
    except DirectoryError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message)
    if found is None or found.email != user.email.lower():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"The directory has no user with the email {user.email}",
        )
    taken = (await db.execute(
        select(User.id).where(User.external_id == found.external_id, User.id != user.id)
    )).first()
    if taken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This directory user is already linked to another IRDoc account",
        )
    user.auth_provider = "ldap"
    user.external_id = found.external_id
