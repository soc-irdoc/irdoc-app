"""Audit rows for the incident fields an update changed.

Shared by the user route (PUT /incidents/{id}) and the API-key route
(PATCH /external/incidents/{id}), so both write the same actions and diffs.
"""
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.incident import Incident
from app.services import audit_service

# Field -> audit action, in the order the rows are written.
_FIELD_ACTIONS = (
    ("title", "incident.title_changed"),
    ("status", "incident.status_changed"),
    ("disposition", "incident.disposition_changed"),
    ("source", "incident.source_changed"),
    ("severity", "incident.severity_changed"),
)


def snapshot(incident: Incident) -> dict:
    """The audited values, taken before the update changes them."""
    fields = {f: getattr(incident, f) for f, _ in _FIELD_ACTIONS}
    fields["assigned_to"] = incident.assigned_to
    return fields


async def log_field_changes(db: AsyncSession, data, old: dict, **audit_kwargs) -> None:
    """One audit row per changed field. `data` is the update payload: a field
    left out (None) is not a change. audit_kwargs go to audit_service.log."""
    for field, action in _FIELD_ACTIONS:
        new = getattr(data, field, None)
        if new is not None and new != old[field]:
            await audit_service.log(db, action=action, diff={"from": old[field], "to": new}, **audit_kwargs)

    assigned_to = getattr(data, "assigned_to", None)
    if assigned_to is not None and str(assigned_to) != str(old["assigned_to"] or ""):
        from app.models.user import User
        new_user = await db.get(User, assigned_to)
        old_user = await db.get(User, old["assigned_to"]) if old["assigned_to"] else None
        await audit_service.log(
            db,
            action="incident.assignee_changed",
            diff={
                "from": old_user.email if old_user else None,
                "to": new_user.email if new_user else None,
            },
            **audit_kwargs,
        )
