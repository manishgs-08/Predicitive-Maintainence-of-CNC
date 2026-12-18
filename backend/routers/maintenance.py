"""Persistent maintenance request, inspection record, and exclusive recovery endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, status

from backend.auth.authentication import get_current_user
from backend.dependencies import build_machine_response, get_maintenance_service
from backend.schemas import (
    MachineResponse,
    MaintenanceAssignRequest,
    MaintenanceCompleteRequest,
    MaintenanceRecordCreate,
    MaintenanceRequestCreate,
    RecoverMachineRequest,
)
from backend.services.maintenance_service import MaintenanceService

router = APIRouter(prefix="/api/v1/maintenance", tags=["Maintenance"])


@router.get("/requests", summary="List maintenance requests scoped to caller's role")
async def list_maintenance_requests(
    machine_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> list[dict[str, Any]]:
    return maint_service.list_requests(
        actor=current_user, machine_id=machine_id, status_filter=status_filter
    )


@router.post(
    "/requests",
    status_code=status.HTTP_201_CREATED,
    summary="Report a machine issue / create a maintenance request",
)
async def create_maintenance_request(
    payload: MaintenanceRequestCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return await maint_service.create_user_request(
        actor=current_user,
        machine_id=payload.machine_id,
        issue_category=payload.issue_category,
        issue_description=payload.issue_description,
        notes=payload.notes,
        priority=payload.priority,
    )


@router.get("/requests/{request_id}", summary="Get maintenance request details")
async def get_maintenance_request(
    request_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return maint_service.get_request(actor=current_user, request_id=request_id)


@router.get("/records", summary="List persistent maintenance inspection and recovery records")
async def list_maintenance_records(
    machine_id: str | None = Query(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> list[dict[str, Any]]:
    return maint_service.list_records(actor=current_user, machine_id=machine_id)


@router.post("/requests/{request_id}/assign", summary="Assign a technician to a request (Manager only)")
async def assign_technician(
    request_id: str,
    payload: MaintenanceAssignRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return await maint_service.assign_technician(
        actor=current_user,
        request_id=request_id,
        technician_id=payload.technician_id,
        priority=payload.priority,
        notes=payload.notes,
    )


@router.post("/requests/{request_id}/accept", summary="Technician accepts assigned maintenance task")
async def accept_maintenance_task(
    request_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return await maint_service.accept_task(actor=current_user, request_id=request_id)


@router.post("/requests/{request_id}/start", summary="Begin maintenance and transition machine to MAINTENANCE")
async def start_maintenance(
    request_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return await maint_service.start_maintenance(
        actor=current_user,
        request_id=request_id,
        build_machine_fn=build_machine_response,
    )


@router.post(
    "/requests/{request_id}/records",
    status_code=status.HTTP_201_CREATED,
    summary="Record maintenance inspection, diagnosis, and actions performed",
)
async def create_maintenance_record(
    request_id: str,
    payload: MaintenanceRecordCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    return await maint_service.record_activity(
        actor=current_user,
        request_id=request_id,
        inspection_notes=payload.inspection_notes,
        diagnosed_issue=payload.diagnosed_issue,
        maintenance_performed=payload.maintenance_performed,
        tool_replaced=payload.tool_replaced,
        mechanical_repair=payload.mechanical_repair,
        cooling_serviced=payload.cooling_serviced,
        full_overhaul=payload.full_overhaul,
        awaiting_recovery=payload.awaiting_recovery,
    )


@router.post("/requests/{request_id}/complete", summary="Complete a non-lockout maintenance request")
async def complete_maintenance_request(
    request_id: str,
    payload: MaintenanceCompleteRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> dict[str, Any]:
    req = payload or MaintenanceCompleteRequest()
    return await maint_service.complete_non_recovery_request(
        actor=current_user, request_id=request_id, notes=req.notes
    )


@router.post(
    "/requests/{request_id}/recover",
    response_model=MachineResponse,
    summary="Exclusive assigned-technician recovery approval for a maintenance request",
)
async def approve_request_recovery(
    request_id: str,
    payload: RecoverMachineRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> MachineResponse:
    req = payload or RecoverMachineRequest()
    task = maint_service.get_request(actor=current_user, request_id=request_id)
    result = await maint_service.approve_recovery(
        actor=current_user,
        machine_id=task["machine_id"],
        request_id=request_id,
        notes=req.notes,
        reset_tool_wear=req.reset_tool_wear,
        resolve_fault_scenario=req.resolve_fault_scenario,
        allow_unresolved_override=req.allow_unresolved_override,
        confirm_recovery=req.confirm_recovery,
        build_machine_fn=build_machine_response,
    )
    return MachineResponse(**result)
