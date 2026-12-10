"""
OAuth2 / OIDC Authorization Code Flow - Entra ID SSO endpoints.

- GET /auth/oidc/login      - Initiate login, returns Azure redirect URL (public)
- GET /auth/oidc/callback   - Handle authorization code from Azure (public)
- POST /auth/oidc/link      - Confirm the password of a local account, then link it (sso_link token)

Enterprise feature - check_feature("sso_oidc") before any OIDC operation.
"""
import logging
import secrets
import time
from urllib.parse import quote

import httpx
import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.feature_flags import check_feature
from app.core.limiter import limiter
from app.core.security import (
    create_mfa_challenge_token,
    create_sso_link_token,
    decode_token,
    verify_password,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import LoginResponse, SSOLinkRequest, UserOut
from app.services import session_service, sso_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/oidc", tags=["oidc"])

STATE_COOKIE_NAME = "oidc_state"

_bearer = HTTPBearer(auto_error=True)


# OAuth2 error codes that Azure may legitimately return - anything else is mapped
# to "server_error" to prevent reflected injection.
_ALLOWED_OAUTH_ERRORS = frozenset({
    "access_denied", "invalid_request", "unauthorized_client",
    "unsupported_response_type", "invalid_scope", "server_error",
    "temporarily_unavailable", "interaction_required", "login_required",
    "consent_required", "invalid_client",
})

# Simple in-process JWKS cache keyed by tenant_id.
# Azure rotates keys infrequently; 1-hour TTL is both safe and conservative.
_jwks_cache: dict[str, tuple[dict, float]] = {}


async def _fetch_jwks(tenant_id: str) -> dict:
    cached = _jwks_cache.get(tenant_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
                timeout=10.0,
            )
            resp.raise_for_status()
            jwks = resp.json()
    except Exception as exc:
        logger.error("Failed to fetch Azure JWKS for tenant %s: %s", tenant_id, exc)
        raise HTTPException(status_code=502, detail="Failed to fetch Azure signing keys")
    _jwks_cache[tenant_id] = (jwks, time.monotonic() + 3600)
    return jwks


def _verify_id_token(id_token: str, jwks: dict, *, audience: str, issuer: str) -> dict:
    """Check an Azure ID token against the tenant's JWKS and return its claims.

    Picks the signing key by the token's `kid`, then verifies the RS256
    signature, audience, issuer and expiry. Raises jwt.PyJWTError on any failure.
    """
    kid = jwt.get_unverified_header(id_token).get("kid")
    keys = jwt.PyJWKSet.from_dict(jwks).keys
    key = next((k for k in keys if k.key_id == kid), None)
    if key is None and kid is None and len(keys) == 1:
        key = keys[0]
    if key is None:
        raise jwt.InvalidKeyError(f"No Azure signing key matches kid {kid!r}")
    return jwt.decode(
        id_token,
        key.key,
        algorithms=["RS256"],
        audience=audience,
        issuer=issuer,
        options={"require": ["exp", "aud", "iss"]},
    )


def _check_sso_feature():
    if not check_feature("sso_oidc"):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="SSO/OIDC requires an enterprise license",
        )


async def _get_enabled_config(db: AsyncSession):
    result = await db.execute(
        select(Organization).where(Organization.slug == "default")
    )
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="No default organization configured")

    cfg = await sso_service.get_sso_config(db, str(org.id))
    if not cfg or not cfg.is_enabled:
        raise HTTPException(status_code=404, detail="SSO is not configured or not enabled")
    if not cfg.tenant_id or not cfg.client_id or not cfg.client_secret:
        raise HTTPException(
            status_code=400,
            detail="SSO is not fully configured - Tenant ID, Client ID, and Client Secret are all required",
        )
    return org, cfg


def _redirect_uri() -> str:
    return sso_service.redirect_uri()


@router.get("/login")
async def oidc_login(db: AsyncSession = Depends(get_db)):
    """Return the Azure authorization URL. Frontend redirects the browser to it."""
    _check_sso_feature()
    _, cfg = await _get_enabled_config(db)

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)

    # Graph lookup needs an access token for Graph's User.Read (#172)
    scope = "openid profile email"
    if cfg.graph_group_lookup:
        scope += f" {sso_service.GRAPH_SCOPE}"
    auth_url = (
        f"https://login.microsoftonline.com/{cfg.tenant_id}/oauth2/v2.0/authorize"
        f"?client_id={cfg.client_id}"
        f"&response_type=code"
        f"&redirect_uri={_redirect_uri()}"
        f"&response_mode=query"
        f"&scope={quote(scope)}"
        f"&state={state}"
        f"&nonce={nonce}"
    )

    resp = JSONResponse({"data": {"redirect_url": auth_url}, "error": None})
    # Store both state (CSRF) and nonce (replay) in one signed httpOnly cookie.
    resp.set_cookie(
        key=STATE_COOKIE_NAME,
        value=f"{state}|{nonce}",
        httponly=True,
        samesite="lax",   # lax required: Azure redirects cross-site back to us
        secure=False,
        max_age=300,
    )
    return resp


@router.get("/callback")
async def oidc_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Azure redirects here with the authorization code after the user authenticates."""
    _check_sso_feature()

    base = str(settings.BASE_URL).rstrip("/")

    if error:
        # Allowlist to avoid reflecting attacker-controlled strings into the URL.
        safe_error = error if error in _ALLOWED_OAUTH_ERRORS else "server_error"
        logger.warning("OIDC error from Azure: %s (original: %s)", safe_error, error)
        return RedirectResponse(
            url=f"{base}/?sso_error={safe_error}",
            status_code=status.HTTP_302_FOUND,
        )

    if not code:
        raise HTTPException(status_code=400, detail="Missing authorization code")

    # Verify CSRF state and extract nonce
    cookie_raw = request.cookies.get(STATE_COOKIE_NAME, "")
    try:
        cookie_state, cookie_nonce = cookie_raw.split("|", 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid state cookie format - please try logging in again")

    if not cookie_state or cookie_state != state:
        raise HTTPException(status_code=400, detail="Invalid CSRF state - please try logging in again")

    org, cfg = await _get_enabled_config(db)
    client_secret = sso_service.decrypt_client_secret(cfg.client_secret)

    # Exchange authorization code for tokens
    token_url = f"https://login.microsoftonline.com/{cfg.tenant_id}/oauth2/v2.0/token"
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                token_url,
                data={
                    "client_id": cfg.client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": _redirect_uri(),
                    "grant_type": "authorization_code",
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            tokens = resp.json()
    except Exception as exc:
        logger.error("OIDC token exchange failed: %s", exc)
        raise HTTPException(status_code=502, detail="Failed to exchange authorization code - check your Client Secret")

    id_token = tokens.get("id_token", "")
    if not id_token:
        raise HTTPException(status_code=401, detail="Azure did not return an ID token")

    # Verify the ID token signature against Azure's published JWKS, then validate
    # audience, issuer, expiry, and the nonce we generated for this request.
    try:
        jwks = await _fetch_jwks(cfg.tenant_id)
        expected_issuer = f"https://login.microsoftonline.com/{cfg.tenant_id}/v2.0"
        claims = _verify_id_token(id_token, jwks, audience=cfg.client_id, issuer=expected_issuer)
    except jwt.PyJWTError as exc:
        logger.error("OIDC ID token verification failed: %s", exc)
        raise HTTPException(status_code=401, detail="ID token signature or claims validation failed")
    except Exception as exc:
        logger.error("Unexpected OIDC token error: %s", exc)
        raise HTTPException(status_code=401, detail="ID token could not be validated")

    # Verify nonce to prevent token replay attacks
    if claims.get("nonce") != cookie_nonce:
        raise HTTPException(status_code=401, detail="ID token nonce mismatch - possible replay attack")

    email = (claims.get("email") or claims.get("preferred_username") or "").lower().strip()
    full_name = (claims.get("name") or email.split("@")[0]).strip()

    if not email:
        raise HTTPException(
            status_code=400,
            detail="OIDC token missing email - ensure the 'email' scope is consented in your App Registration",
        )

    # Accounts are matched by email, and whoever can edit a mailbox address in
    # the directory can make it match. So a local account is linked to an Entra
    # identity only after its TOTP code, or without TOTP its password, was
    # entered once (#204).
    external_id = sso_service.oidc_external_id(cfg.tenant_id, claims)
    try:
        existing, linked = await sso_service.find_oidc_user(db, external_id, email)
    except sso_service.IdentityMismatchError:
        logger.warning(
            "SSO sign-in for %s refused: the IRDoc account is linked to another Entra identity. If the "
            "Entra account was recreated, use Reset SSO link in Org Settings.", email,
        )
        refused = RedirectResponse(
            url=f"{base}/login?sso_error=identity_mismatch", status_code=status.HTTP_302_FOUND,
        )
        refused.delete_cookie(STATE_COOKIE_NAME)
        return refused
    if existing is not None and not linked and (existing.mfa_enabled or existing.auth_provider != "oidc"):
        browser = secrets.token_urlsafe(32)
        browser_hash = sso_service.link_cookie_hash(browser)
        if existing.mfa_enabled:
            logger.info("SSO sign-in for %s: asking for the TOTP code before linking the account", email)
            fragment = "mfa_challenge=" + create_mfa_challenge_token(
                str(existing.id), str(existing.org_id),
                link_external_id=external_id, link_browser_hash=browser_hash,
            )
        elif external_id:
            logger.info("SSO sign-in for %s: asking for the password before linking the account", email)
            fragment = "sso_link=" + create_sso_link_token(
                str(existing.id), str(existing.org_id), external_id, browser_hash,
            )
        else:
            raise HTTPException(status_code=400, detail="The ID token has no object ID (oid) to link the account to")
        # In the fragment: never sent to a server, so it is in no access log.
        challenge_response = RedirectResponse(
            url=f"{base}/login#{fragment}", status_code=status.HTTP_302_FOUND,
        )
        challenge_response.set_cookie(
            sso_service.LINK_COOKIE_NAME, browser, httponly=True, samesite="strict",
            secure=settings.COOKIE_SECURE, max_age=300,
        )
        challenge_response.delete_cookie(STATE_COOKIE_NAME)
        return challenge_response

    # Role from the mapped group / app-role / user object IDs (#172)
    claims = await _add_graph_groups(claims, cfg, tokens.get("access_token"), email)
    mapped_role, matched_key = sso_service.match_sso_role(claims, cfg.role_mappings)
    _log_role_mapping(claims, cfg, email, mapped_role, matched_key)

    # Provision user
    try:
        user = await sso_service.provision_oidc_user(
            db, org=org, email=email, full_name=full_name, mapped_role=mapped_role,
            external_id=external_id,
        )
        await db.commit()
    except Exception as exc:
        logger.error("User provisioning during OIDC callback failed: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to provision user account")

    # Deliver session via httpOnly refresh cookie only - no token in the URL.
    # The frontend's existing tryRestore() calls POST /auth/refresh with the cookie
    # and receives a fresh access token, so no additional frontend changes are needed.
    # The cookie follows COOKIE_SECURE like every other session cookie (#123).
    redirect_response = RedirectResponse(
        url=f"{base}/",
        status_code=status.HTTP_302_FOUND,
    )
    # mfa_verified: the identity provider handles MFA for linked accounts. Without
    # it /auth/refresh turns away users who also have TOTP (#204).
    await session_service.open_session(db, redirect_response, user, mfa_verified=True)
    redirect_response.delete_cookie(STATE_COOKIE_NAME)
    return redirect_response


@router.post("/link")
@limiter.limit("5/minute")
async def confirm_link(
    request: Request,
    body: SSOLinkRequest,
    response: Response,
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
    browser: str = Cookie(default="", alias=sso_service.LINK_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    """First SSO sign-in to a local account: link it once its password is entered."""
    payload = decode_token(credentials.credentials, expected_type="sso_link")
    user = await db.get(User, payload["sub"])
    # mfa_enabled: TOTP was set up since, so the password alone is not enough
    if (
        not sso_service.is_same_browser(payload, browser)
        or user is None or not user.is_active or user.mfa_enabled
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This sign-in is no longer valid. Sign in with SSO again.",
        )
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong password")

    try:
        await sso_service.link_identity(db, user, payload["link_external_id"])
    except sso_service.IdentityMismatchError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account was linked to another SSO identity in the meantime.",
        )
    await db.commit()
    response.delete_cookie(sso_service.LINK_COOKIE_NAME)
    access_token, session = await session_service.open_session(db, response, user, mfa_verified=True)
    return {
        "data": LoginResponse(access_token=access_token, user=UserOut.model_validate(user)).model_dump(),
        "meta": {"session": session},
        "error": None,
    }


async def _add_graph_groups(claims: dict, cfg, access_token: str | None, email: str) -> dict:
    """With Graph lookup on, add the mapped groups the user belongs to (nested
    included) to the token's `groups`. Covers groups the token leaves out or
    names differently: on-prem synced groups emitted as sAMAccountName or SID,
    group overage, and "groups assigned to the application" claims. Never
    blocks sign-in: on failure the token's own claims are used."""
    if not cfg.graph_group_lookup or not cfg.role_mappings:
        return claims
    mapped_ids = [k.strip().strip("{}") for k in cfg.role_mappings if sso_service.looks_like_guid(k)]
    if not mapped_ids:
        return claims
    if not access_token:
        logger.warning("SSO sign-in for %s: Graph group lookup is on but Entra returned no access token", email)
        return claims
    try:
        member_of = await sso_service.fetch_member_groups(access_token, mapped_ids)
    except Exception as exc:
        logger.warning(
            "SSO sign-in for %s: Graph group lookup failed (%s). Check that the App Registration "
            "has the Microsoft Graph User.Read delegated permission with consent. Using the "
            "token's claims only.",
            email, exc,
        )
        return claims
    groups = claims.get("groups") or []
    groups = groups if isinstance(groups, list) else [groups]
    return {**claims, "groups": [*groups, *member_of]}


def _log_role_mapping(claims: dict, cfg, email: str, mapped_role: str | None, matched_key: str | None) -> None:
    """One line per SSO sign-in saying which mapping applied, plus a warning
    that names the likely cause when mappings exist but none matched."""
    groups = claims.get("groups") or []
    groups = groups if isinstance(groups, list) else [groups]
    roles = claims.get("roles") or []
    roles = roles if isinstance(roles, list) else [roles]
    logger.info(
        "SSO sign-in for %s: %d group(s), %d app role(s), oid %s; mapping %s",
        email, len(groups), len(roles), "present" if claims.get("oid") else "missing",
        f"{matched_key} -> {mapped_role}" if mapped_role else "none matched",
    )
    logger.debug("SSO sign-in for %s: groups=%s roles=%s oid=%s", email, groups, roles, claims.get("oid"))

    if not cfg.role_mappings or mapped_role is not None:
        return
    if "_claim_names" in claims and "groups" in claims.get("_claim_names", {}):
        logger.warning(
            "SSO sign-in for %s: the user is in too many groups for Entra to put them in the "
            "token (group overage), so group role mappings cannot match. Turn on Graph group "
            "lookup, map an app role or the user's object ID instead, or limit the groups "
            "claim to assigned groups.",
            email,
        )
    elif not groups:
        logger.warning(
            "SSO sign-in for %s: role mappings are configured but the ID token has no "
            "'groups' claim. Enable Groups under App Registration → Token configuration "
            "(for the ID token), or turn on Graph group lookup.",
            email,
        )
    elif not any(sso_service.looks_like_guid(g) for g in groups):
        logger.warning(
            "SSO sign-in for %s: the token's groups claim carries names or SIDs, not Object IDs "
            "(on-prem synced groups are emitted as sAMAccountName or SID when configured so). "
            "Set Token configuration → groups → ID → Group ID, map the value the token carries, "
            "or turn on Graph group lookup.",
            email,
        )
    else:
        logger.warning(
            "SSO sign-in for %s: no role mapping matched the token's %d group(s), app roles or "
            "oid. If the mapped group is synced from on-prem or not assigned to the app, turn on "
            "Graph group lookup.",
            email, len(groups),
        )
