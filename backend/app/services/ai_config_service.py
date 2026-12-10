"""
AI configuration of an org: provider, model, key, and a connection test.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_config import AiConfig
from app.services import ai_service


async def get_ai_config(db: AsyncSession, org_id: str) -> AiConfig | None:
    result = await db.execute(
        select(AiConfig).where(AiConfig.org_id == uuid.UUID(str(org_id)))
    )
    return result.scalar_one_or_none()


async def get_or_create_ai_config(db: AsyncSession, org_id: str) -> AiConfig:
    config = await get_ai_config(db, org_id)
    if config is None:
        config = AiConfig(org_id=uuid.UUID(str(org_id)))
        db.add(config)
        await db.flush()
        await db.refresh(config)
    return config


def saved_key_fits(config: AiConfig | None, provider: str, endpoint_url: str | None) -> bool:
    """Whether the saved key may be used for this provider and address. Otherwise
    a key could be sent to a service it wasn't entered for."""
    return bool(
        config and config.api_key_encrypted and config.provider == provider
        and (provider != "foundry" or (config.endpoint_url or "") == (endpoint_url or ""))
    )


async def check_connection(provider: ai_service.AIProvider, model: str) -> dict:
    """{"success", "error", "available_models"}. Without a model, only checks the
    access and lists the models. With one, it also has to answer."""
    available: list[str] = []
    try:
        available = await provider.list_models()
        if isinstance(provider, ai_service.OllamaProvider):
            # Names can have a tag, such as "llama3.2:latest"
            if model and not any(m == model or m.startswith(f"{model}:") for m in available):
                raise ai_service.AIError(f"Ollama does not have the model {model}. {provider.pull_hint()}")
        elif model:
            await provider.complete("This is a connection test.", "Answer with the word OK.")
    except ai_service.AIError as exc:
        return {"success": False, "error": str(exc), "available_models": available}
    return {"success": True, "error": None, "available_models": available}
