"""
AI configuration endpoints, admins only.

GET/PUT   /admin/ai                - provider, model, key, report settings
POST      /admin/ai/test           - check a configuration without saving it
GET       /admin/ai/prompts        - the customizable prompts (#212)
PUT       /admin/ai/prompts/{key}  - replace one
DELETE    /admin/ai/prompts/{key}  - back to the built-in one
"""
import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.core.permissions import require_permission
from app.services import ai_config_service, ai_prompts, ai_service, audit_service

router = APIRouter(prefix="/admin/ai", tags=["ai"])

Provider = Literal["anthropic", "openai", "foundry", "ollama"]


class AiConnection(BaseModel):
    provider: Provider
    model_name: str = Field(default="", max_length=200)
    # Left out: keep the saved key, if it belongs to this provider and endpoint
    api_key: str | None = Field(default=None, max_length=1000)
    endpoint_url: str | None = Field(default=None, max_length=500)  # Foundry
    ollama_base_url: str = Field(default="http://ollama:11434", max_length=500)

    @field_validator("model_name", "api_key", "endpoint_url", "ollama_base_url")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v else v


class AiConfigPayload(AiConnection):
    is_enabled: bool
    debounce_seconds: int = Field(ge=10, le=3600)
    max_timeline_events: int = Field(ge=1, le=200)


class PromptPayload(BaseModel):
    format: ai_prompts.PromptFormat
    text: str = Field(max_length=100_000)  # the real limit has a readable message


_DEFAULTS = {
    "is_enabled": False,
    "provider": "ollama",
    "model_name": "llama3.2",
    "endpoint_url": None,
    "ollama_base_url": settings.OLLAMA_BASE_URL,
    "debounce_seconds": 600,
    "max_timeline_events": 20,
}


def _config_out(cfg) -> dict:
    """Never the key itself, only whether there is one and where."""
    out = {key: getattr(cfg, key) for key in _DEFAULTS} if cfg else dict(_DEFAULTS)
    out["has_api_key"] = bool(cfg and cfg.api_key_encrypted)
    out["environment_keys"] = [p for p in ("anthropic", "openai") if ai_service.environment_api_key(p)]
    return out


async def _build(db: AsyncSession, org_id: str, data: AiConnection) -> ai_service.AIProvider:
    """The provider as submitted. HTTP 422 with the reason when it can't work."""
    saved = await ai_config_service.get_ai_config(db, org_id)
    api_key = data.api_key or ""
    if not api_key and data.provider != "ollama":
        if ai_config_service.saved_key_fits(saved, data.provider, data.endpoint_url):
            api_key = ai_service.api_key_for(saved)
        else:
            api_key = ai_service.environment_api_key(data.provider)
    try:
        provider = ai_service.build_provider(
            data.provider, model=data.model_name, api_key=api_key,
            endpoint_url=data.endpoint_url, ollama_base_url=data.ollama_base_url,
        )
        if data.provider == "ollama":
            await asyncio.to_thread(ai_service.validate_ollama_url, data.ollama_base_url)
    except (ai_service.AIError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return provider


@router.get("")
async def get_ai_config(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    return {"data": _config_out(await ai_config_service.get_ai_config(db, str(current_user.org_id))), "error": None}


@router.put("")
async def save_ai_config(
    payload: AiConfigPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    org_id = str(current_user.org_id)
    if payload.is_enabled:
        if not payload.model_name:
            raise HTTPException(status_code=422, detail="Choose a model to enable AI")
        await _build(db, org_id, payload)

    config = await ai_config_service.get_or_create_ai_config(db, org_id)
    if payload.api_key and payload.provider != "ollama":
        config.api_key_encrypted = ai_service.encrypt_api_key(payload.api_key)
    elif not ai_config_service.saved_key_fits(config, payload.provider, payload.endpoint_url):
        config.api_key_encrypted = None  # it belonged to another provider
    for key in _DEFAULTS:
        setattr(config, key, getattr(payload, key))
    if payload.provider != "foundry":
        config.endpoint_url = None
    await audit_service.log(
        db,
        org_id=org_id,
        user_id=str(current_user.id),
        actor_label=current_user.email,
        action="ai.config_updated",
        entity_type="ai_config",
        entity_id=str(config.id),
        diff={**{key: getattr(config, key) for key in _DEFAULTS}, "new_api_key": bool(payload.api_key)},
        request=request,
        risk_level="high",
    )
    await db.commit()
    return {"data": _config_out(config), "error": None}


@router.post("/test")
@limiter.limit("20/minute")
async def test_ai_connection(
    request: Request,
    payload: AiConnection,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    """Check the access and list the models; with a model, let it answer once.
    No incident data is sent. A failed check is still a 200."""
    provider = await _build(db, str(current_user.org_id), payload)
    if payload.provider == "foundry" and not payload.model_name:
        raise HTTPException(status_code=422, detail="Enter the name of your Foundry deployment")
    return {"data": await ai_config_service.check_connection(provider, payload.model_name), "error": None}


# ─── Prompts ─────────────────────────────────────────────────────────────────

def _prompts_out(config) -> dict:
    custom = (config.custom_prompts if config else None) or {}
    prompts = []
    for key, default in ai_prompts.DEFAULT_PROMPTS.items():
        entry = custom.get(key) or {}
        prompts.append({
            "key": key,
            "default": default,
            "customized": bool(entry.get("text")),
            "format": entry.get("format") or "text",
            "text": entry.get("text") or default,
        })
    return {"prompts": prompts, "rules": list(ai_prompts.FIXED_RULES), "max_length": ai_prompts.MAX_PROMPT_LENGTH}


async def _change_prompt(db, request, current_user, key: str, text: str | None, fmt: str = "text") -> dict:
    config = await ai_config_service.get_or_create_ai_config(db, str(current_user.org_id))
    was_customized = bool(((config.custom_prompts or {}).get(key) or {}).get("text"))
    if text is not None or was_customized:
        config.custom_prompts = ai_prompts.with_custom_prompt(config.custom_prompts, key, text, fmt)
        await audit_service.log(
            db,
            org_id=str(current_user.org_id),
            user_id=str(current_user.id),
            actor_label=current_user.email,
            action="ai.prompt_updated" if config.custom_prompts[key]["text"] else "ai.prompt_reset",
            entity_type="ai_config",
            entity_id=str(config.id),
            entity_label=key,
            diff={"prompt": key, "format": fmt, "text": config.custom_prompts[key]["text"]},
            request=request,
        )
        await db.commit()
    return {"data": _prompts_out(config), "error": None}


@router.get("/prompts")
async def get_prompts(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    return {"data": _prompts_out(await ai_config_service.get_ai_config(db, str(current_user.org_id))), "error": None}


@router.put("/prompts/{key}")
async def save_prompt(
    key: ai_prompts.PromptKey,
    payload: PromptPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    try:
        text = ai_prompts.check_custom_prompt(payload.text, payload.format)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return await _change_prompt(db, request, current_user, key, text, payload.format)


@router.delete("/prompts/{key}")
async def reset_prompt(
    key: ai_prompts.PromptKey,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("users.manage")),
):
    return await _change_prompt(db, request, current_user, key, None)
