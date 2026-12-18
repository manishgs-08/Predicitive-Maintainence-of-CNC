"""Machine lifecycle, control, telemetry, and history REST endpoints with strict RBAC."""

from __future__ import annotations

import asyncio
from typing import Any
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status

from backend.auth.authentication import get_current_user
from backend.auth.permissions import (
    ensure_machine_operation,
    ensure_machine_view_access,
    get_authorized_machine_ids,
    require_roles,
)
from backend.database.models import NotificationSeverity, UserRole
from backend.dependencies import (
    build_control_history_items,
    build_explanation_response,
    build_machine_response,
    build_prediction_history_items,
    build_prediction_response,
    build_telemetry_history_items,
    get_assignments_repo,
    get_audit_service,
    get_event_service,
    get_machine_manager,
    get_machines_repo,
    get_maintenance_service,
    get_max_machines,
    get_notification_service,
)
from backend.schemas import (
    ControlHistoryResponse,
    ErrorResponse,
    MachineExplanationResponse,
    MachinePredictionResponse,
    MachineRegisterRequest,
    MachineResponse,
    PredictionHistoryResponse,
    RecoverMachineRequest,
    ScenarioUpdateRequest,
    SensorReadingsModel,
    SlowMachineRequest,
    StartMachineRequest,
    StopMachineRequest,
    TelemetryHistoryResponse,
    TelemetryResponse,
    normalize_utc_timestamp,
    to_json_safe,
)
from backend.services.audit_service import AuditService
from backend.services.event_service import EventService
from backend.services.maintenance_service import MaintenanceService
from backend.services.notification_service import NotificationService
from simulation.cnc_machine import MachineState
from simulation.machine_manager import MachineManager
from simulation.simulation_engine import _SHAP_EXECUTOR

router = APIRouter(prefix="/api/v1/machines", tags=["Machines"])


def _sync_db_machine(event_service: EventService, manager: MachineManager, machine_id: str, scenario: str) -> None:
    event_service.sync_machine_snapshot_to_db(manager.get_machine_status(machine_id), scenario)


@router.post(
    "",
    response_model=MachineResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new virtual CNC machine (Manager only)",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Duplicate machine_id"},
        422: {"model": ErrorResponse, "description": "Invalid registration parameters"},
        429: {"model": ErrorResponse, "description": "Machine capacity limit reached"},
    },
)
async def register_machine(
    payload: MachineRegisterRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    max_machines: int = Depends(get_max_machines),
    machines_repo=Depends(get_machines_repo),
    audit_service: AuditService = Depends(get_audit_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    require_roles(current_user, UserRole.MANAGER)
    if len(manager.list_machine_ids()) >= max_machines:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Machine capacity limit ({max_machines}) reached.",
        )

    # Anti-bypass: prevent recreating an archived machine that previously had an unresolved lockout
    prev_db = machines_repo.get(payload.machine_id)
    if prev_db is not None and prev_db.get("emergency_lockout"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine ID '{payload.machine_id}' has unresolved lockout history and cannot be re-registered directly.",
        )

    if payload.ai_enabled and not getattr(request.app.state, "explainer_warmed", False):
        def _ensure_warm() -> None:
            import src.prediction  # noqa: F401
            if payload.shap_enabled:
                from src.explainability import warm_up_explainer

                warm_up_explainer()

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(_SHAP_EXECUTOR, _ensure_warm)
        request.app.state.model_loaded = True
        if payload.shap_enabled:
            request.app.state.explainer_warmed = True

    reg_status = manager.register_machine(
        machine_id=payload.machine_id,
        machine_name=payload.machine_name or payload.machine_id,
        machine_type=payload.machine_type,
        scenario=payload.scenario,
        seed=payload.seed,
        tick_interval_seconds=payload.tick_interval,
        max_history=payload.max_history,
        ai_enabled=payload.ai_enabled,
        control_enabled=payload.control_enabled,
        shap_enabled=payload.shap_enabled,
        critical_confirm_ticks=payload.critical_confirm_ticks,
        recovery_confirm_ticks=payload.recovery_confirm_ticks,
        degradation_profile=payload.degradation_profile,
        degradation_rate_multiplier=payload.degradation_rate_multiplier,
    )
    machines_repo.upsert_machine(
        machine_id=payload.machine_id,
        machine_name=payload.machine_name or payload.machine_id,
        machine_type=payload.machine_type,
        scenario=payload.scenario.value,
        tick_interval=payload.tick_interval,
        seed=payload.seed,
        max_history=payload.max_history,
        ai_enabled=payload.ai_enabled,
        control_enabled=payload.control_enabled,
        shap_enabled=payload.shap_enabled,
        critical_confirm_ticks=payload.critical_confirm_ticks,
        recovery_confirm_ticks=payload.recovery_confirm_ticks,
        degradation_profile=str(reg_status.get("degradation_profile", "balanced")),
        degradation_rate_multiplier=float(reg_status.get("degradation_rate_multiplier", 1.0)),
    )
    resp = build_machine_response(manager, payload.machine_id)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=resp.machine_id,
        operation="MACHINE_REGISTER",
        operation_result="SUCCESS",
        metadata={"machine_type": resp.machine_type, "scenario": resp.scenario},
    )
    await event_service.publish_event(
        event_type="machine_registered",
        machine_id=resp.machine_id,
        severity=NotificationSeverity.INFO.value,
        new_state=resp.current_status.value,
        action_source="MANAGER",
        acting_user=current_user,
        data=resp.model_dump(by_alias=True),
    )
    return resp


@router.get(
    "",
    response_model=list[MachineResponse],
    summary="List registered CNC machines authorized for the current user",
)
async def list_machines(
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> list[MachineResponse]:
    role = current_user["role"]
    if role in (UserRole.MANAGER.value, UserRole.TECHNICIAN.value):
        allowed_ids = None
    else:
        allowed_ids = get_authorized_machine_ids(current_user, assignments_repo)

    mids = manager.list_machine_ids()
    if allowed_ids is not None:
        mids = [mid for mid in mids if mid in allowed_ids]
    return [build_machine_response(manager, mid) for mid in mids]


@router.get(
    "/{machine_id}",
    response_model=MachineResponse,
    summary="Get digital twin status for one machine (role-scoped)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_machine_details(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> MachineResponse:
    if current_user["role"] == UserRole.WORKER.value:
        ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=False)
    return build_machine_response(manager, machine_id)


@router.delete(
    "/{machine_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Safely stop and remove a registered CNC machine (Manager only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def delete_machine(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    machines_repo=Depends(get_machines_repo),
    assignments_repo=Depends(get_assignments_repo),
    audit_service: AuditService = Depends(get_audit_service),
    event_service: EventService = Depends(get_event_service),
) -> Response:
    ensure_machine_operation(current_user, "remove", machine_id, assignments_repo)
    machine = manager.get_machine(machine_id)
    if machine.emergency_lockout or machine.current_status == MachineState.MAINTENANCE:
        audit_service.record(
            acting_user_id=current_user["user_id"],
            acting_username=current_user["username"],
            acting_role=current_user["role"],
            machine_id=machine_id,
            operation="MACHINE_REMOVE",
            operation_result="DENIED",
            metadata={"reason": "active_lockout_or_maintenance"},
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Machine '{machine_id}' has an active emergency lockout or ongoing maintenance and cannot be "
                "removed until cleared by an authorized technician."
            ),
        )

    removed = await manager.remove_machine(machine_id)
    machines_repo.delete_or_archive(machine_id)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_REMOVE",
        operation_result="SUCCESS",
        metadata={},
    )
    await event_service.publish_event(
        event_type="machine_removed",
        machine_id=str(removed["machine_id"]),
        severity=NotificationSeverity.INFO.value,
        action_source="MANAGER",
        acting_user=current_user,
        data={"machine_id": str(removed["machine_id"]), "removed": True},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{machine_id}/start",
    response_model=MachineResponse,
    summary="Start or resume a CNC machine simulation (role & assignment scoped)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Emergency lockout or invalid transition"},
    },
)
async def start_machine(
    machine_id: str,
    payload: StartMachineRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
    audit_service: AuditService = Depends(get_audit_service),
    notification_service: NotificationService = Depends(get_notification_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    ensure_machine_operation(current_user, "start", machine_id, assignments_repo)
    req = payload or StartMachineRequest()
    prev_state = manager.get_machine(machine_id).current_status.value
    await manager.start_machine(
        machine_id, session_id=req.session_id or current_user.get("session_id"), max_ticks=req.max_ticks
    )
    resp = build_machine_response(manager, machine_id)
    _sync_db_machine(event_service, manager, machine_id, resp.scenario)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_START",
        operation_result="SUCCESS",
        metadata={"previous_state": prev_state, "new_state": resp.current_status.value},
    )
    notifs = notification_service.dispatch_for_incident(
        event_id=str(uuid.uuid4()),
        event_type="machine_started",
        severity=NotificationSeverity.SUCCESS.value,
        machine_id=machine_id,
        title_by_role={"DEFAULT": f"Machine Started — {machine_id}"},
        message_by_role={
            "DEFAULT": f"{machine_id} started by {current_user['full_name']} ({current_user['role']})."
        },
        metadata={"machine_id": machine_id, "new_state": resp.current_status.value},
    )
    await event_service.publish_event(
        event_type="machine_state_change",
        machine_id=resp.machine_id,
        severity=NotificationSeverity.SUCCESS.value,
        previous_state=prev_state,
        new_state=resp.current_status.value,
        action_source=current_user["role"],
        acting_user=current_user,
        data=resp.model_dump(by_alias=True),
        notifications=notifs,
    )
    return resp


@router.post(
    "/{machine_id}/stop",
    response_model=MachineResponse,
    summary="Stop a CNC machine (optionally activating emergency lockout)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
    },
)
async def stop_machine(
    machine_id: str,
    payload: StopMachineRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
    audit_service: AuditService = Depends(get_audit_service),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
    notification_service: NotificationService = Depends(get_notification_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    req = payload or StopMachineRequest()
    op = "emergency_stop" if req.emergency else "stop"
    ensure_machine_operation(current_user, op, machine_id, assignments_repo)
    prev_state = manager.get_machine(machine_id).current_status.value

    await manager.stop_machine(
        machine_id,
        emergency=req.emergency,
        reason=req.reason,
        stop_task=req.stop_task,
    )
    resp = build_machine_response(manager, machine_id)
    _sync_db_machine(event_service, manager, machine_id, resp.scenario)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_EMERGENCY_STOP" if req.emergency else "MACHINE_STOP",
        operation_result="SUCCESS",
        metadata={"previous_state": prev_state, "reason": req.reason},
    )

    if req.emergency:
        incident_id = f"manual-emergency-{machine_id}"
        maint_req, _ = maint_service.create_or_update_ai_request(
            machine_id=machine_id,
            incident_key=incident_id,
            priority="CRITICAL",
            issue_category="MANUAL_EMERGENCY_STOP",
            issue_description=req.reason or f"Manual emergency stop triggered by {current_user['username']}.",
        )
        notifs = notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="emergency_shutdown",
            severity=NotificationSeverity.CRITICAL.value,
            machine_id=machine_id,
            incident_id=incident_id,
            maintenance_request_id=maint_req["request_id"],
            dedup_prefix=f"emg:{maint_req['request_id']}",
            title_by_role={
                "WORKER": f"EMERGENCY — {machine_id}",
                "MANAGER": f"EMERGENCY SHUTDOWN — {machine_id}",
                "TECHNICIAN": f"EMERGENCY LOCKOUT — {machine_id}",
            },
            message_by_role={
                "WORKER": f"Emergency stop activated on {machine_id}. Do not restart. Wait for maintenance clearance.",
                "MANAGER": f"Emergency stop triggered on {machine_id} by {current_user['full_name']}. Maintenance inspection required.",
                "TECHNICIAN": f"Emergency lockout active on {machine_id}. Inspection and recovery approval required.",
            },
            metadata={
                "machine_id": machine_id,
                "emergency_lockout": True,
                "maintenance_request_id": maint_req["request_id"],
            },
        )
        await event_service.publish_event(
            event_type="emergency_shutdown",
            machine_id=resp.machine_id,
            severity=NotificationSeverity.CRITICAL.value,
            previous_state=prev_state,
            new_state=resp.current_status.value,
            action_source=current_user["role"],
            acting_user=current_user,
            incident_id=incident_id,
            maintenance_request_id=maint_req["request_id"],
            data=resp.model_dump(by_alias=True),
            notifications=notifs,
        )
    else:
        notifs = notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="machine_stopped",
            severity=NotificationSeverity.INFO.value,
            machine_id=machine_id,
            title_by_role={"DEFAULT": f"Machine Stopped — {machine_id}"},
            message_by_role={
                "DEFAULT": f"{machine_id} was stopped by {current_user['full_name']} ({current_user['role']})."
            },
            metadata={"machine_id": machine_id, "new_state": resp.current_status.value},
        )
        await event_service.publish_event(
            event_type="machine_state_change",
            machine_id=resp.machine_id,
            severity=NotificationSeverity.INFO.value,
            previous_state=prev_state,
            new_state=resp.current_status.value,
            action_source=current_user["role"],
            acting_user=current_user,
            data=resp.model_dump(by_alias=True),
            notifications=notifs,
        )
    return resp


@router.post(
    "/{machine_id}/slow",
    response_model=MachineResponse,
    summary="Manually reduce operating speed into SLOWED state (Manager or assigned Technician)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
        422: {"model": ErrorResponse, "description": "Invalid speed_factor"},
    },
)
async def slow_machine(
    machine_id: str,
    payload: SlowMachineRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
    audit_service: AuditService = Depends(get_audit_service),
    notification_service: NotificationService = Depends(get_notification_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    ensure_machine_operation(current_user, "slow", machine_id, assignments_repo)
    req = payload or SlowMachineRequest()
    prev_state = manager.get_machine(machine_id).current_status.value
    await manager.reduce_machine_speed(machine_id, speed_factor=req.speed_factor)
    resp = build_machine_response(manager, machine_id)
    _sync_db_machine(event_service, manager, machine_id, resp.scenario)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_MANUAL_SLOW",
        operation_result="SUCCESS",
        metadata={"speed_factor": req.speed_factor},
    )
    notifs = notification_service.dispatch_for_incident(
        event_id=str(uuid.uuid4()),
        event_type="machine_slowed",
        severity=NotificationSeverity.WARNING.value,
        machine_id=machine_id,
        title_by_role={"DEFAULT": f"Speed Reduced — {machine_id}"},
        message_by_role={
            "WORKER": f"Speed for {machine_id} was reduced to {req.speed_factor:.0%} by {current_user['full_name']}.",
            "DEFAULT": f"{machine_id} speed reduced to {req.speed_factor:.0%} by {current_user['username']}.",
        },
        metadata={"machine_id": machine_id, "speed_factor": req.speed_factor},
    )
    await event_service.publish_event(
        event_type="machine_state_change",
        machine_id=resp.machine_id,
        severity=NotificationSeverity.WARNING.value,
        previous_state=prev_state,
        new_state=resp.current_status.value,
        action_source=current_user["role"],
        acting_user=current_user,
        data=resp.model_dump(by_alias=True),
        notifications=notifs,
    )
    return resp


@router.post(
    "/{machine_id}/maintenance",
    response_model=MachineResponse,
    summary="Place an IDLE or STOPPED machine into MAINTENANCE mode (Manager or assigned Technician)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
    },
)
async def enter_maintenance(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
    audit_service: AuditService = Depends(get_audit_service),
    notification_service: NotificationService = Depends(get_notification_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    ensure_machine_operation(current_user, "enter_maintenance", machine_id, assignments_repo)
    prev_state = manager.get_machine(machine_id).current_status.value
    await manager.enter_maintenance(machine_id)
    resp = build_machine_response(manager, machine_id)
    _sync_db_machine(event_service, manager, machine_id, resp.scenario)
    # Ensure at least one open maintenance request exists so technicians can log inspection/recovery records
    has_open_req = any(
        r.get("status") not in ("COMPLETED", "CANCELLED")
        for r in maint_service.maintenance_repo.list_requests(machine_id=machine_id, limit=25)
    )
    if not has_open_req:
        maint_service.create_or_update_ai_request(
            machine_id=machine_id,
            incident_key=f"maint-mode-{machine_id}",
            priority="MEDIUM",
            issue_category="PLANNED_MAINTENANCE",
            issue_description=f"Machine {machine_id} placed into MAINTENANCE by {current_user['username']}.",
        )
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_ENTER_MAINTENANCE",
        operation_result="SUCCESS",
        metadata={"previous_state": prev_state},
    )
    notifs = notification_service.dispatch_for_incident(
        event_id=str(uuid.uuid4()),
        event_type="maintenance_started",
        severity=NotificationSeverity.INFO.value,
        machine_id=machine_id,
        title_by_role={"DEFAULT": f"Maintenance Mode — {machine_id}"},
        message_by_role={
            "WORKER": f"Maintenance is in progress on {machine_id}.",
            "DEFAULT": f"{machine_id} placed into MAINTENANCE by {current_user['full_name']}.",
        },
        metadata={"machine_id": machine_id},
    )
    await event_service.publish_event(
        event_type="machine_state_change",
        machine_id=resp.machine_id,
        severity=NotificationSeverity.INFO.value,
        previous_state=prev_state,
        new_state=resp.current_status.value,
        action_source=current_user["role"],
        acting_user=current_user,
        data=resp.model_dump(by_alias=True),
        notifications=notifs,
    )
    return resp


@router.post(
    "/{machine_id}/recover",
    response_model=MachineResponse,
    summary="Approve maintenance recovery and clear emergency lockout (Assigned Technician ONLY)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Machine must be STOPPED/MAINTENANCE with inspection record"},
    },
)
async def approve_recovery(
    machine_id: str,
    payload: RecoverMachineRequest | None = Body(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    maint_service: MaintenanceService = Depends(get_maintenance_service),
) -> MachineResponse:
    req = payload or RecoverMachineRequest()
    result = await maint_service.approve_recovery(
        actor=current_user,
        machine_id=machine_id,
        request_id=req.request_id,
        notes=req.notes,
        reset_tool_wear=req.reset_tool_wear,
        resolve_fault_scenario=req.resolve_fault_scenario,
        allow_unresolved_override=req.allow_unresolved_override,
        confirm_recovery=req.confirm_recovery,
        build_machine_fn=build_machine_response,
    )
    return MachineResponse(**result)


@router.patch(
    "/{machine_id}/scenario",
    response_model=MachineResponse,
    summary="Change a machine's simulation scenario safely (Manager only)",
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def change_scenario(
    machine_id: str,
    payload: ScenarioUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
    audit_service: AuditService = Depends(get_audit_service),
    event_service: EventService = Depends(get_event_service),
) -> MachineResponse:
    ensure_machine_operation(current_user, "scenario", machine_id, assignments_repo)
    entry = manager._get_entry(machine_id)
    if entry.machine.emergency_lockout:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot change simulation scenario while machine is under emergency lockout.",
        )
    previous_scenario = entry.engine.scenario.value
    previous_rate = entry.machine.degradation_rate_multiplier
    await manager.set_scenario(machine_id, payload.scenario)
    if payload.degradation_rate_multiplier is not None:
        await manager.set_degradation_rate(machine_id, payload.degradation_rate_multiplier)
    async with entry.lock:
        if previous_scenario != payload.scenario.value:
            entry.engine.record_manual_control_event(
                previous_state=entry.machine.current_status.value,
                new_state=entry.machine.current_status.value,
                executed_action="SCENARIO_CHANGED",
                recommended_action=f"Switch simulation scenario to {payload.scenario.value}",
                reason=f"Scenario changed from '{previous_scenario}' to '{payload.scenario.value}' by {current_user['username']}",
            )
        elif payload.degradation_rate_multiplier is not None and payload.degradation_rate_multiplier != previous_rate:
            entry.engine.record_manual_control_event(
                previous_state=entry.machine.current_status.value,
                new_state=entry.machine.current_status.value,
                executed_action="DEGRADATION_RATE_CHANGED",
                recommended_action=f"Set synthetic degradation acceleration to {payload.degradation_rate_multiplier}x",
                reason=f"Degradation acceleration changed from {previous_rate}x to {payload.degradation_rate_multiplier}x by {current_user['username']}",
            )
    resp = build_machine_response(manager, machine_id)
    _sync_db_machine(event_service, manager, machine_id, resp.scenario)
    audit_service.record(
        acting_user_id=current_user["user_id"],
        acting_username=current_user["username"],
        acting_role=current_user["role"],
        machine_id=machine_id,
        operation="MACHINE_SCENARIO_CHANGE",
        operation_result="SUCCESS",
        metadata={"previous": previous_scenario, "new": payload.scenario.value},
    )
    await event_service.publish_event(
        event_type="machine_update",
        machine_id=resp.machine_id,
        severity=NotificationSeverity.INFO.value,
        action_source="MANAGER",
        acting_user=current_user,
        data=resp.model_dump(by_alias=True),
    )
    return resp


@router.get(
    "/{machine_id}/telemetry",
    response_model=TelemetryResponse,
    summary="Get latest sensor readings for a machine (role-scoped)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_latest_telemetry(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> TelemetryResponse:
    if current_user["role"] == UserRole.WORKER.value:
        ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=False)
    st = manager.get_machine_status(machine_id)
    readings = SensorReadingsModel(
        Type=str(st["machine_type"]),
        **{
            "Air temperature [K]": float(to_json_safe(st["air_temperature"]) or 0.0),
            "Process temperature [K]": float(
                to_json_safe(st["process_temperature"]) or 0.0
            ),
            "Rotational speed [rpm]": float(to_json_safe(st["rotational_speed"]) or 0.0),
            "Torque [Nm]": float(to_json_safe(st["torque"]) or 0.0),
            "Tool wear [min]": float(to_json_safe(st["tool_wear"]) or 0.0),
        },
    )
    return TelemetryResponse(
        machine_id=str(st["machine_id"]),
        tick_count=int(st["tick_count"]),
        current_status=st["current_status"],
        timestamp=normalize_utc_timestamp(st.get("last_updated")),
        readings=readings,
    )


@router.get(
    "/{machine_id}/telemetry/history",
    response_model=TelemetryHistoryResponse,
    summary="Get bounded historical sensor readings (Manager/Technician only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_telemetry_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> TelemetryHistoryResponse:
    ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=True)
    total, items = build_telemetry_history_items(manager, machine_id, limit)
    return TelemetryHistoryResponse(
        machine_id=machine_id,
        limit=limit,
        total_available=total,
        items=items,
    )


@router.get(
    "/{machine_id}/prediction",
    response_model=MachinePredictionResponse,
    summary="Get latest failure prediction and freshness (Manager/Technician only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_machine_prediction(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> MachinePredictionResponse:
    ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=True)
    return build_prediction_response(manager, machine_id)


@router.get(
    "/{machine_id}/prediction/history",
    response_model=PredictionHistoryResponse,
    summary="Get bounded historical AI predictions (Manager/Technician only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_machine_prediction_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> PredictionHistoryResponse:
    ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=True)
    total, items = build_prediction_history_items(manager, machine_id, limit)
    return PredictionHistoryResponse(
        machine_id=machine_id,
        limit=limit,
        total_available=total,
        items=items,
    )


@router.get(
    "/{machine_id}/explanation",
    response_model=MachineExplanationResponse,
    summary="Get latest SHAP explanation tied to prediction tick (Manager/Technician only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_machine_explanation(
    machine_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> MachineExplanationResponse:
    ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=True)
    return build_explanation_response(manager, machine_id)


@router.get(
    "/{machine_id}/control/history",
    response_model=ControlHistoryResponse,
    summary="Get bounded autonomous and manual control event history (Manager/Technician only)",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_machine_control_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> ControlHistoryResponse:
    ensure_machine_view_access(current_user, machine_id, assignments_repo, technical_read=True)
    total, items = build_control_history_items(manager, machine_id, limit)
    return ControlHistoryResponse(
        machine_id=machine_id,
        limit=limit,
        total_available=total,
        items=items,
    )
