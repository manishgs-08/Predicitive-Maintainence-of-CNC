"""System health, status, fleet summary, and scenario metadata endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend.dependencies import (
    build_fleet_summary,
    get_machine_manager,
    get_max_machines,
    get_websocket_manager,
)
from backend.schemas import (
    ErrorResponse,
    FleetSummaryResponse,
    HealthResponse,
    ScenarioInfo,
    ScenariosResponse,
    SystemStatusResponse,
    normalize_utc_timestamp,
)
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
        version="1.0.0",
        timestamp=normalize_utc_timestamp(None),
        registered_machines=len(statuses),
        active_simulation_tasks=active_tasks,
    )


@system_router.get(
    "/status",
    response_model=SystemStatusResponse,
    summary="Overall simulation and ML service status",
    responses={500: {"model": ErrorResponse}},
)
async def get_system_status(
    request: Request,
    manager: MachineManager = Depends(get_machine_manager),
    max_machines: int = Depends(get_max_machines),
    ws_manager=Depends(get_websocket_manager),
) -> SystemStatusResponse:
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
    summary="Fleet-level machine and risk statistics",
)
async def get_fleet_summary(
    manager: MachineManager = Depends(get_machine_manager),
) -> FleetSummaryResponse:
    return build_fleet_summary(manager)


@system_router.get(
    "/scenarios",
    response_model=ScenariosResponse,
    summary="Supported simulation scenarios, machine states, and machine types",
)
async def get_supported_scenarios() -> ScenariosResponse:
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
