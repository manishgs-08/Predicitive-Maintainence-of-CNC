"""System health, status, fleet summary, scenario metadata, and audit endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from backend.auth.authentication import get_current_user
from backend.auth.permissions import get_authorized_machine_ids, require_roles
from backend.database.models import UserRole
from backend.dependencies import (
    build_fleet_summary,
    get_assignments_repo,
    get_audit_service,
    get_machine_manager,
    get_max_machines,
    get_websocket_manager,
)
from backend.schemas import (
    AuditRecordResponse,
    ErrorResponse,
    FleetSummaryResponse,
    HealthResponse,
    ScenarioInfo,
    ScenariosResponse,
    SystemStatusResponse,
    normalize_utc_timestamp,
)
from backend.services.audit_service import AuditService
from simulation.cnc_machine import MachineState, VALID_MACHINE_TYPES
from simulation.machine_manager import MachineManager
from simulation.sensor_generator import SimulationScenario

health_router = APIRouter(tags=["System"])
system_router = APIRouter(prefix="/api/v1/system", tags=["System"])

_SCENARIO_DESCRIPTIONS: dict[SimulationScenario, str] = {
    SimulationScenario.NORMAL: "Baseline nominal CNC machining operation calibrated to AI4I 2020.",
    SimulationScenario.INCREASING_TOOL_WEAR: "Accelerated progressive tool wear scenario.",
    SimulationScenario.HIGH_TORQUE: "Elevated cutting torque load with inverse speed coupling.",
    SimulationScenario.TEMPERATURE_STRESS: "Elevated ambient and process thermal stress.",
    SimulationScenario.COMBINED_STRESS: "Combined thermal, torque, and accelerated tool wear stress.",
}


@health_router.get(
    "/health",
    response_model=HealthResponse,
    summary="Application health check",
)
async def get_health(
    manager: MachineManager = Depends(get_machine_manager),
) -> HealthResponse:
    statuses = manager.get_all_machines_status()
    active_tasks = sum(1 for st in statuses if st.get("task_running"))
    return HealthResponse(
        status="ok",
        service="CNC Predictive Maintenance Digital Twin API",
        version="2.0.0",
        timestamp=normalize_utc_timestamp(None),
        registered_machines=len(statuses),
        active_simulation_tasks=active_tasks,
    )


@system_router.get(
    "/status",
    response_model=SystemStatusResponse,
    summary="Overall simulation and ML service status (Manager only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
async def get_system_status(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    max_machines: int = Depends(get_max_machines),
    ws_manager=Depends(get_websocket_manager),
) -> SystemStatusResponse:
    require_roles(current_user, UserRole.MANAGER)
    statuses = manager.get_all_machines_status()
    active_tasks = sum(1 for st in statuses if st.get("task_running"))
    return SystemStatusResponse(
        status="running",
        timestamp=normalize_utc_timestamp(None),
        total_machines=len(statuses),
        max_machines=max_machines,
        active_simulation_tasks=active_tasks,
        websocket_clients=ws_manager.client_count,
        model_loaded=bool(getattr(request.app.state, "model_loaded", False)),
        explainer_warmed=bool(getattr(request.app.state, "explainer_warmed", False)),
    )


@system_router.get(
    "/summary",
    response_model=FleetSummaryResponse,
    summary="Role-scoped fleet machine and risk statistics",
)
async def get_fleet_summary(
    current_user: dict[str, Any] = Depends(get_current_user),
    manager: MachineManager = Depends(get_machine_manager),
    assignments_repo=Depends(get_assignments_repo),
) -> FleetSummaryResponse:
    role = current_user["role"]
    if role in (UserRole.MANAGER.value, UserRole.TECHNICIAN.value):
        allowed_ids = None
    else:
        allowed_ids = get_authorized_machine_ids(current_user, assignments_repo)
    return build_fleet_summary(manager, allowed_machine_ids=allowed_ids)


@system_router.get(
    "/scenarios",
    response_model=ScenariosResponse,
    summary="Supported simulation scenarios, machine states, and machine types",
)
async def get_supported_scenarios(
    _current_user: dict[str, Any] = Depends(get_current_user),
) -> ScenariosResponse:
    return ScenariosResponse(
        scenarios=[
            ScenarioInfo(
                name=scen.value,
                description=_SCENARIO_DESCRIPTIONS.get(scen, scen.value),
            )
            for scen in SimulationScenario
        ],
        machine_states=[state.value for state in MachineState],
        machine_types=list(VALID_MACHINE_TYPES),
    )


@system_router.get(
    "/audit",
    response_model=list[AuditRecordResponse],
    summary="List persistent security and operational audit records (Manager only)",
)
async def list_audit_records(
    machine_id: str | None = Query(default=None),
    operation: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: dict[str, Any] = Depends(get_current_user),
    audit_service: AuditService = Depends(get_audit_service),
) -> list[AuditRecordResponse]:
    require_roles(current_user, UserRole.MANAGER)
    items = audit_service.list_recent(machine_id=machine_id, operation=operation, limit=limit)
    return [AuditRecordResponse(**item) for item in items]
