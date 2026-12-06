from datetime import timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from database.models import Analysis, CropCycle, Farm, FarmAction, FarmOutcome, Field


router = APIRouter(prefix="/farm-memory", tags=["Farm Memory"])


@router.get("")
def get_farm_memory(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    events = []
    cycles = db.execute(
        select(CropCycle, Field, Farm)
        .join(Field, CropCycle.field_id == Field.id)
        .join(Farm, Field.farm_id == Farm.id)
        .where(Farm.owner_id == user.id)
    ).all()
    for cycle, field, farm in cycles:
        events.append({
            "id": str(cycle.id), "event_type": "CROP_CYCLE", "created_at": cycle.created_at,
            "title": f"{cycle.crop_name} crop cycle recorded",
            "description": f"{farm.name} · {field.name} · {cycle.growth_stage.replace('_', ' ')} · {cycle.status}",
            "farm_id": farm.id, "field_id": field.id,
        })

    # Outer joins keep analyses that were uploaded without a field link;
    # an inner join silently dropped them from the timeline.
    analyses = db.execute(
        select(Analysis, Field, Farm)
        .outerjoin(Field, Analysis.field_id == Field.id)
        .outerjoin(Farm, Field.farm_id == Farm.id)
        .where(Analysis.owner_id == user.id)
    ).all()
    for analysis, field, farm in analyses:
        title = analysis.disease_name or (
            "No confident condition identified" if analysis.status == "completed" else f"Analysis {analysis.status}"
        )
        location = [farm.name, field.name] if field is not None and farm is not None else ["Field not linked"]
        details = [*location, analysis.crop_name or "Crop not linked", analysis.health_status or "Health status unavailable"]
        if analysis.notes:
            details.append(analysis.notes)
        events.append({
            "id": str(analysis.id), "event_type": "AI_ANALYSIS", "created_at": analysis.created_at,
            "title": title, "description": " · ".join(details), "farm_id": farm.id if farm is not None else None,
            "field_id": field.id if field is not None else None, "analysis_id": analysis.id,
        })

    actions = db.execute(
        select(FarmAction, Field, Farm)
        .outerjoin(Field, FarmAction.field_id == Field.id)
        .outerjoin(Farm, Field.farm_id == Farm.id)
        .where(FarmAction.owner_id == user.id)
    ).all()
    for action, field, farm in actions:
        location = f"{farm.name} · {field.name}" if field is not None and farm is not None else "Farm-wide"
        events.append({
            "id": str(action.id), "event_type": "ACTION", "created_at": action.created_at,
            "title": f"{action.action_type} · {action.status.replace('_', ' ')}",
            "description": f"{location} · {action.description}",
            "farm_id": farm.id if farm is not None else None, "field_id": field.id if field is not None else None, "action_id": action.id,
            "action_date": action.action_date,
        })

    outcomes = db.execute(
        select(FarmOutcome, FarmAction, Field, Farm)
        .join(FarmAction, FarmOutcome.action_id == FarmAction.id)
        .outerjoin(Field, FarmAction.field_id == Field.id)
        .outerjoin(Farm, Field.farm_id == Farm.id)
        .where(FarmOutcome.owner_id == user.id)
    ).all()
    for outcome, action, field, farm in outcomes:
        location = f"{farm.name} · {field.name}" if field is not None and farm is not None else "Farm-wide"
        events.append({
            "id": str(outcome.id), "event_type": "OUTCOME", "created_at": outcome.created_at,
            "title": f"Outcome recorded for {action.action_type}",
            "description": f"{location} · {outcome.outcome}", "farm_id": farm.id if farm is not None else None,
            "field_id": field.id if field is not None else None, "outcome_id": outcome.id,
            "action_id": action.id, "outcome_date": outcome.outcome_date,
        })

    def sort_key(event):
        created = event["created_at"]
        # Older rows were written with naive UTC timestamps; compare as UTC.
        return created if created.tzinfo else created.replace(tzinfo=timezone.utc)

    events.sort(key=sort_key, reverse=True)
    return events
