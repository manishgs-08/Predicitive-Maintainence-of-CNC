"""Machine lifecycle, control, telemetry, and history REST endpoints."""

from __future__ import annotations

import asyncio
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status

from backend.dependencies import (
    build_control_history_items,
    build_explanation_response,
    build_machine_response,
    build_prediction_history_items,
    build_prediction_response,
    build_telemetry_history_items,
    get_machine_manager,
    get_max_machines,
    get_websocket_manager,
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
from simulation.machine_manager import MachineManager
from simulation.simulation_engine import _SHAP_EXECUTOR

router = APIRouter(prefix="/api/v1/machines", tags=["Machines"])


@router.post(
    "",
    response_model=MachineResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new virtual CNC machine",
    responses={
        409: {"model": ErrorResponse, "description": "Duplicate machine_id"},
        422: {"model": ErrorResponse, "description": "Invalid registration parameters"},
        429: {"model": ErrorResponse, "description": "Machine capacity limit reached"},
    },
)
async def register_machine(
    payload: MachineRegisterRequest,
    request: Request,
    manager: MachineManager = Depends(get_machine_manager),
    max_machines: int = Depends(get_max_machines),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    if len(manager.list_machine_ids()) >= max_machines:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Machine capacity limit ({max_machines}) reached.",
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

    manager.register_machine(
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
    )
    resp = build_machine_response(manager, payload.machine_id)
    await ws_manager.emit_event(
        "machine_registered", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.get(
    "",
    response_model=list[MachineResponse],
    summary="List all registered CNC machines",
)
async def list_machines(
    manager: MachineManager = Depends(get_machine_manager),
) -> list[MachineResponse]:
    return [
        build_machine_response(manager, mid)
        for mid in manager.list_machine_ids()
    ]


@router.get(
    "/{machine_id}",
    response_model=MachineResponse,
    summary="Get detailed digital twin status for one machine",
    responses={404: {"model": ErrorResponse}},
)
async def get_machine_details(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
) -> MachineResponse:
    return build_machine_response(manager, machine_id)


@router.delete(
    "/{machine_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Safely stop and remove a registered CNC machine",
    responses={404: {"model": ErrorResponse}},
)
async def delete_machine(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> Response:
    removed = await manager.remove_machine(machine_id)
    await ws_manager.emit_event(
        "machine_removed",
        str(removed["machine_id"]),
        {"machine_id": str(removed["machine_id"]), "removed": True},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{machine_id}/start",
    response_model=MachineResponse,
    summary="Start or resume a CNC machine simulation",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Emergency lockout or invalid transition"},
    },
)
async def start_machine(
    machine_id: str,
    payload: StartMachineRequest | None = Body(default=None),
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    req = payload or StartMachineRequest()
    await manager.start_machine(
        machine_id, session_id=req.session_id, max_ticks=req.max_ticks
    )
    resp = build_machine_response(manager, machine_id)
    await ws_manager.emit_event(
        "machine_state_change", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.post(
    "/{machine_id}/stop",
    response_model=MachineResponse,
    summary="Stop a CNC machine (optionally activating emergency lockout)",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
    },
)
async def stop_machine(
    machine_id: str,
    payload: StopMachineRequest | None = Body(default=None),
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    req = payload or StopMachineRequest()
    await manager.stop_machine(
        machine_id,
        emergency=req.emergency,
        reason=req.reason,
        stop_task=req.stop_task,
    )
    resp = build_machine_response(manager, machine_id)
    event_name = "emergency_shutdown" if req.emergency else "machine_state_change"
    await ws_manager.emit_event(
        event_name, resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.post(
    "/{machine_id}/slow",
    response_model=MachineResponse,
    summary="Manually reduce operating speed into SLOWED state",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
        422: {"model": ErrorResponse, "description": "Invalid speed_factor"},
    },
)
async def slow_machine(
    machine_id: str,
    payload: SlowMachineRequest | None = Body(default=None),
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    req = payload or SlowMachineRequest()
    await manager.reduce_machine_speed(machine_id, speed_factor=req.speed_factor)
    resp = build_machine_response(manager, machine_id)
    await ws_manager.emit_event(
        "machine_state_change", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.post(
    "/{machine_id}/maintenance",
    response_model=MachineResponse,
    summary="Place an IDLE or STOPPED machine into MAINTENANCE mode",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Invalid state transition"},
    },
)
async def enter_maintenance(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    await manager.enter_maintenance(machine_id)
    resp = build_machine_response(manager, machine_id)
    await ws_manager.emit_event(
        "machine_state_change", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.post(
    "/{machine_id}/recover",
    response_model=MachineResponse,
    summary="Approve maintenance recovery and clear emergency lockout (returns to IDLE)",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Machine must be STOPPED or in MAINTENANCE"},
    },
)
async def approve_recovery(
    machine_id: str,
    payload: RecoverMachineRequest | None = Body(default=None),
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    req = payload or RecoverMachineRequest()
    await manager.approve_recovery(
        machine_id,
        notes=req.notes,
        reset_tool_wear=req.reset_tool_wear,
        authorized_by=req.authorized_by,
    )
    resp = build_machine_response(manager, machine_id)
    await ws_manager.emit_event(
        "recovery_approval", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.patch(
    "/{machine_id}/scenario",
    response_model=MachineResponse,
    summary="Change a machine's simulation scenario safely",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def change_scenario(
    machine_id: str,
    payload: ScenarioUpdateRequest,
    manager: MachineManager = Depends(get_machine_manager),
    ws_manager=Depends(get_websocket_manager),
) -> MachineResponse:
    entry = manager._get_entry(machine_id)
    previous_scenario = entry.engine.scenario.value
    await manager.set_scenario(machine_id, payload.scenario)
    async with entry.lock:
        entry.engine.record_manual_control_event(
            previous_state=entry.machine.current_status.value,
            new_state=entry.machine.current_status.value,
            executed_action="SCENARIO_CHANGED",
            recommended_action=f"Switch simulation scenario to {payload.scenario.value}",
            reason=f"Scenario changed from '{previous_scenario}' to '{payload.scenario.value}'",
        )
    resp = build_machine_response(manager, machine_id)
    await ws_manager.emit_event(
        "machine_update", resp.machine_id, resp.model_dump(by_alias=True)
    )
    return resp


@router.get(
    "/{machine_id}/telemetry",
    response_model=TelemetryResponse,
    summary="Get latest sensor readings for a machine",
    responses={404: {"model": ErrorResponse}},
)
async def get_latest_telemetry(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
) -> TelemetryResponse:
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
    summary="Get bounded historical sensor readings for a machine",
    responses={404: {"model": ErrorResponse}},
)
async def get_telemetry_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    manager: MachineManager = Depends(get_machine_manager),
) -> TelemetryHistoryResponse:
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
    summary="Get latest failure prediction and freshness for a machine",
    responses={404: {"model": ErrorResponse}},
)
async def get_machine_prediction(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
) -> MachinePredictionResponse:
    return build_prediction_response(manager, machine_id)


@router.get(
    "/{machine_id}/prediction/history",
    response_model=PredictionHistoryResponse,
    summary="Get bounded historical AI predictions for a machine",
    responses={404: {"model": ErrorResponse}},
)
async def get_machine_prediction_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    manager: MachineManager = Depends(get_machine_manager),
) -> PredictionHistoryResponse:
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
    summary="Get latest SHAP explanation tied explicitly to its prediction tick",
    responses={404: {"model": ErrorResponse}},
)
async def get_machine_explanation(
    machine_id: str,
    manager: MachineManager = Depends(get_machine_manager),
) -> MachineExplanationResponse:
    return build_explanation_response(manager, machine_id)


@router.get(
    "/{machine_id}/control/history",
    response_model=ControlHistoryResponse,
    summary="Get bounded autonomous and manual control event history",
    responses={404: {"model": ErrorResponse}},
)
async def get_machine_control_history(
    machine_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    manager: MachineManager = Depends(get_machine_manager),
) -> ControlHistoryResponse:
    total, items = build_control_history_items(manager, machine_id, limit)
    return ControlHistoryResponse(
        machine_id=machine_id,
        limit=limit,
        total_available=total,
        items=items,
    )
