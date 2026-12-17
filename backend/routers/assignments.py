"""Machine assignment REST endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, status

from backend.auth.authentication import get_current_user
from backend.auth.permissions import require_roles
from backend.database.models import UserRole
from backend.dependencies import get_assignment_service
from backend.schemas import (
    AssignmentCreateRequest,
    AssignmentResponse,
    AssignmentUpdateRequest,
    ErrorResponse,
)
from backend.services.assignment_service import AssignmentService

router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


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
) -> AssignmentResponse:
    require_roles(current_user, UserRole.MANAGER)
    rec = assignment_service.assign_machine(
        actor=current_user,
        machine_id=payload.machine_id,
        worker_id=payload.worker_id,
        technician_id=payload.technician_id,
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
) -> AssignmentResponse:
    require_roles(current_user, UserRole.MANAGER)
    rec = assignment_service.update_assignment(
        actor=current_user,
        assignment_id=assignment_id,
        worker_id=payload.worker_id,
        technician_id=payload.technician_id,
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
) -> None:
    require_roles(current_user, UserRole.MANAGER)
    assignment_service.remove_assignment(actor=current_user, assignment_id=assignment_id)
