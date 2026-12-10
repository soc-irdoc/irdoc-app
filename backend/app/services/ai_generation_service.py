"""Generating AI text for an org. Every AI feature goes through generate(), so
all of them use the provider the admin selected, and all are in the audit log."""
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_config import AiConfig
from app.services import ai_service, audit_service


async def generate(
    db: AsyncSession,
    config: AiConfig | None,
    prompt: tuple[str, str],
    *,
    feature: str,
    entity_type: str,
    entity_id: str,
    user_id: str | None = None,
) -> str:
    """Raises ai_service.AIError. The caller commits."""
    provider = ai_service.get_ai_provider(config)
    entry = {
        "org_id": str(config.org_id),
        "user_id": user_id,
        "actor_label": None if user_id else "IRDoc",
        "entity_type": entity_type,
        "entity_id": entity_id,
        "diff": {"feature": feature, "provider": config.provider, "model": config.model_name},
    }
    # Committed before the call: the data leaves IRDoc even if no answer comes back
    await audit_service.log(db, action="ai.requested", **entry)
    await db.commit()
    return await provider.complete(*prompt)
