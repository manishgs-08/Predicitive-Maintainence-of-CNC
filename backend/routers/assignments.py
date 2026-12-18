"""Machine assignment REST endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, status

from backend.auth.authentication import get_current_user
from backend.auth.permissions import require_roles
from backend.database.models import NotificationSeverity, UserRole
from backend.dependencies import get_assignment_service, get_event_service
from backend.schemas import (
    AssignmentCreateRequest,
    AssignmentResponse,
    AssignmentUpdateRequest,
    ErrorResponse,
)
from backend.services.assignment_service import AssignmentService
from backend.services.event_service import EventService

router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


def _collect_user_ids(*items: dict[str, Any] | None) -> set[str]:
    ids: set[str] = set()
    for item in items:
        if not item:
            continue
        for key in ("worker_id", "technician_id"):
            val = item.get(key)
            if val:
                ids.add(str(val))
    return ids


@router.get(
    "",
    response_model=list[AssignmentResponse],
    summary="List active machine assignments scoped to the caller's role",
)
async def list_assignments(
    current_user: dict[str, Any] = Depends(get_current_user),
    assignment_service: AssignmentService = Depends(get_assignment_service),
) -> list[AssignmentResponse]:
    return [AssignmentResponse(**item) for item in assignment_service.list_assignments(actor=current_user)]


@router.post(
    "",
    response_model=AssignmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a worker and/or technician to a machine (Manager only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def create_or_replace_assignment(
    payload: AssignmentCreateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    assignment_service: AssignmentService = Depends(get_assignment_service),
    event_service: EventService = Depends(get_event_service),
) -> AssignmentResponse:
    require_roles(current_user, UserRole.MANAGER)
    prev = assignment_service.assignments_repo.get_active_for_machine(payload.machine_id)
    rec = assignment_service.assign_machine(
        actor=current_user,
        machine_id=payload.machine_id,
        worker_id=payload.worker_id,
        technician_id=payload.technician_id,
    )
    await event_service.publish_event(
        event_type="assignment_updated",
        machine_id=rec["machine_id"],
        severity=NotificationSeverity.INFO.value,
        action_source="MANAGER",
        acting_user=current_user,
        data=rec,
        extra_recipient_user_ids=_collect_user_ids(prev, rec),
    )
    return AssignmentResponse(**rec)


@router.patch(
    "/{assignment_id}",
    response_model=AssignmentResponse,
    summary="Update worker/technician on an active assignment (Manager only)",
)
async def update_assignment(
    assignment_id: str,
    payload: AssignmentUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    assignment_service: AssignmentService = Depends(get_assignment_service),
    event_service: EventService = Depends(get_event_service),
) -> AssignmentResponse:
    require_roles(current_user, UserRole.MANAGER)
    prev = assignment_service.assignments_repo.get_by_id(assignment_id)
    rec = assignment_service.update_assignment(
        actor=current_user,
        assignment_id=assignment_id,
        worker_id=payload.worker_id,
        technician_id=payload.technician_id,
    )
    await event_service.publish_event(
        event_type="assignment_updated",
        machine_id=rec["machine_id"],
        severity=NotificationSeverity.INFO.value,
        action_source="MANAGER",
        acting_user=current_user,
        data=rec,
        extra_recipient_user_ids=_collect_user_ids(prev, rec),
    )
    return AssignmentResponse(**rec)


@router.delete(
    "/{assignment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an active machine assignment (Manager only)",
)
async def delete_assignment(
    assignment_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    assignment_service: AssignmentService = Depends(get_assignment_service),
    event_service: EventService = Depends(get_event_service),
) -> None:
    require_roles(current_user, UserRole.MANAGER)
    removed = assignment_service.remove_assignment(actor=current_user, assignment_id=assignment_id)
    await event_service.publish_event(
        event_type="assignment_updated",
        machine_id=removed["machine_id"],
        severity=NotificationSeverity.INFO.value,
        action_source="MANAGER",
        acting_user=current_user,
        data=removed,
        extra_recipient_user_ids=_collect_user_ids(removed),
    )
