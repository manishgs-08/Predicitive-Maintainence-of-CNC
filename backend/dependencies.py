"""Shared application state dependencies and serialization helpers."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from backend.schemas import (
    ControlEventModel,
    DegradationStateModel,
    FleetSummaryResponse,
    MachineExplanationResponse,
    MachinePredictionResponse,
    MachineResponse,
    PredictionHistoryItem,
    PredictionPayloadModel,
    SensorReadingsModel,
    ShapExplanationModel,
    TelemetryHistoryItem,
    normalize_utc_timestamp,
    to_json_safe,
)
from simulation.machine_manager import MachineManager
from src.control_system import determine_machine_action


def get_machine_manager(request: Request) -> MachineManager:
    """Retrieve the process-wide MachineManager stored on app.state."""
    return request.app.state.machine_manager


def get_websocket_manager(request: Request):
    """Retrieve the process-wide WebSocketManager stored on app.state."""
    return request.app.state.websocket_manager


def get_max_machines(request: Request) -> int:
    """Return configured machine registration capacity limit."""
    return int(getattr(request.app.state, "max_machines", 25))


def get_db_manager(request: Request):
    return request.app.state.db_manager


def get_assignments_repo(request: Request):
    return request.app.state.assignments_repo


def get_machines_repo(request: Request):
    return request.app.state.machines_repo


def get_user_service(request: Request):
    return request.app.state.user_service


def get_assignment_service(request: Request):
    return request.app.state.assignment_service


def get_maintenance_service(request: Request):
    return request.app.state.maintenance_service


def get_notification_service(request: Request):
    return request.app.state.notification_service


def get_audit_service(request: Request):
    return request.app.state.audit_service


def get_event_service(request: Request):
    return request.app.state.event_service


def _resolve_recommended_action(
    risk_level: str,
    failure_probability: float | None,
    emergency_lockout: bool,
    latest_control_event: dict[str, Any] | None,
) -> str:
    if emergency_lockout:
        return (
            "Emergency lockout active; perform maintenance inspection and recovery approval"
        )
    if (
        latest_control_event
        and latest_control_event.get("executed_action") == "RECOVERY_APPROVED"
        and failure_probability is None
    ):
        return "Recovery approved; manually start machine when ready"
    if latest_control_event and latest_control_event.get("recommended_action"):
        return str(latest_control_event["recommended_action"])
    if risk_level == "UNKNOWN":
        return "Inspect AI prediction pipeline; do not assume machine is healthy"
    if failure_probability is not None:
        try:
            return str(determine_machine_action(failure_probability)["action"])
        except ValueError:
            pass
    return "Awaiting simulation tick"


def _effective_latest_prediction_record(entry: Any) -> dict[str, Any] | None:
    """Return latest prediction record only if it belongs to the active post-recovery cycle."""
    pred_hist = entry.engine.prediction_history
    if not pred_hist:
        return None
    latest = pred_hist[-1]
    baseline = getattr(entry.engine, "recovery_tick_baseline", None)
    if (
        baseline is not None
        and entry.machine.latest_prediction is None
        and entry.machine.last_prediction_error is None
        and int(latest["tick_count"]) <= baseline
    ):
        return None
    return latest


def build_machine_response(
    manager: MachineManager,
    machine_id: str,
) -> MachineResponse:
    """Serialize a registered machine and its fresh/pending AI metadata cleanly."""
    status = manager.get_machine_status(machine_id)
    entry = manager._get_entry(machine_id)
    pred_hist = entry.engine.prediction_history
    latest_pred_rec = _effective_latest_prediction_record(entry)
    latest_ctrl_event = status.get("latest_control_event")

    tick_count = int(status["tick_count"])
    if not entry.engine.ai_enabled:
        shap_status = "disabled"
        pred_freshness = "unavailable"
        latest_pred_tick = None
    elif latest_pred_rec is None:
        shap_status = "disabled" if not entry.engine.shap_enabled else "unavailable"
        pred_freshness = "unavailable"
        latest_pred_tick = None
    else:
        latest_pred_tick = int(latest_pred_rec["tick_count"])
        if latest_pred_rec.get("prediction") is None:
            pred_freshness = "unavailable"
        elif latest_pred_tick == tick_count:
            pred_freshness = "current"
        else:
            pred_freshness = "stale"
        shap_status = (
            str(latest_pred_rec.get("shap_status", "unavailable"))
            if entry.engine.shap_enabled
            else "disabled"
        )

    baseline = getattr(entry.engine, "recovery_tick_baseline", None)
    latest_expl_tick: int | None = None
    if latest_pred_rec is not None:
        for rec in reversed(pred_hist):
            if baseline is not None and int(rec["tick_count"]) <= baseline:
                break
            if rec.get("explanation") is not None:
                latest_expl_tick = int(rec["tick_count"])
                break

    raw_prob = (
        to_json_safe(status.get("current_failure_probability"))
        if latest_pred_rec is not None and latest_pred_rec.get("prediction") is not None
        else None
    )
    risk_level = str(status.get("current_risk_level", "NORMAL"))
    emergency_lockout = bool(status.get("emergency_lockout"))

    readings = SensorReadingsModel(
        Type=str(status["machine_type"]),
        **{
            "Air temperature [K]": float(to_json_safe(status["air_temperature"]) or 0.0),
            "Process temperature [K]": float(
                to_json_safe(status["process_temperature"]) or 0.0
            ),
            "Rotational speed [rpm]": float(to_json_safe(status["rotational_speed"]) or 0.0),
            "Torque [Nm]": float(to_json_safe(status["torque"]) or 0.0),
            "Tool wear [min]": float(to_json_safe(status["tool_wear"]) or 0.0),
        },
    )

    return MachineResponse(
        machine_id=str(status["machine_id"]),
        machine_name=str(status["machine_name"]),
        machine_type=str(status["machine_type"]),
        scenario=str(status["scenario"]),
        current_status=status["current_status"],
        task_running=bool(status["task_running"]),
        speed_factor=float(to_json_safe(status["speed_factor"]) or 1.0),
        ai_slowed=bool(status.get("ai_slowed", False)),
        tick_count=tick_count,
        timestamp=normalize_utc_timestamp(status.get("last_updated")),
        latest_sensor_readings=readings,
        failure_probability=raw_prob,
        risk_level=risk_level,
        ai_recommended_action=_resolve_recommended_action(
            risk_level, raw_prob, emergency_lockout, latest_ctrl_event
        ),
        executed_action=str(status.get("current_control_action", "IDLE")),
        maintenance_required=bool(status.get("maintenance_required", False)),
        emergency_lockout=emergency_lockout,
        control_enabled=bool(status.get("control_enabled", True)),
        shap_enabled=bool(entry.engine.shap_enabled),
        shap_explanation_status=shap_status,  # type: ignore[arg-type]
        prediction_freshness=pred_freshness,  # type: ignore[arg-type]
        latest_prediction_tick=latest_pred_tick,
        latest_explanation_tick=latest_expl_tick,
        last_maintenance_notes=status.get("last_maintenance_notes"),
        last_error=status.get("last_error"),
        last_prediction_error=status.get("last_prediction_error"),
        last_explanation_error=status.get("last_explanation_error"),
        control_history_count=int(status.get("control_history_count", 0)),
        degradation_state=DegradationStateModel(
            mechanical_degradation=float(status.get("mechanical_degradation", 0.0)),
            thermal_degradation=float(status.get("thermal_degradation", 0.0)),
            wear_acceleration_factor=float(status.get("wear_acceleration_factor", 1.0)),
            operating_time_seconds=float(status.get("operating_time_seconds", 0.0)),
            degradation_profile=str(status.get("degradation_profile", "balanced")),
            degradation_rate_multiplier=float(status.get("degradation_rate_multiplier", 1.0)),
        ),
    )


def build_prediction_response(
    manager: MachineManager,
    machine_id: str,
) -> MachinePredictionResponse:
    """Serialize the latest prediction for a registered machine with freshness checks."""
    machine_resp = build_machine_response(manager, machine_id)
    entry = manager._get_entry(machine_id)
    latest_rec = _effective_latest_prediction_record(entry)

    pred_payload = None
    if latest_rec and isinstance(latest_rec.get("prediction"), dict):
        p = to_json_safe(latest_rec["prediction"])
        pred_payload = PredictionPayloadModel(
            prediction=int(p["prediction"]),
            failure_probability=p.get("failure_probability"),
            status=str(p["status"]),
        )

    return MachinePredictionResponse(
        machine_id=machine_resp.machine_id,
        current_tick=machine_resp.tick_count,
        prediction_tick=machine_resp.latest_prediction_tick,
        prediction_freshness=machine_resp.prediction_freshness,
        timestamp=(
            normalize_utc_timestamp(latest_rec.get("timestamp")) if latest_rec else None
        ),
        prediction=pred_payload,
        failure_probability=machine_resp.failure_probability,
        risk_level=machine_resp.risk_level,
        ai_recommended_action=machine_resp.ai_recommended_action,
        shap_explanation_status=machine_resp.shap_explanation_status,
        prediction_error=latest_rec.get("prediction_error") if latest_rec else None,
    )


def build_explanation_response(
    manager: MachineManager,
    machine_id: str,
) -> MachineExplanationResponse:
    """Return latest SHAP explanation strictly tied to the latest prediction tick."""
    entry = manager._get_entry(machine_id)
    machine_resp = build_machine_response(manager, machine_id)
    latest_rec = _effective_latest_prediction_record(entry)

    if latest_rec is None:
        return MachineExplanationResponse(
            machine_id=machine_resp.machine_id,
            current_tick=machine_resp.tick_count,
            prediction_tick=None,
            explanation_tick=None,
            shap_explanation_status=machine_resp.shap_explanation_status,
            explanation=None,
            explanation_error=None,
        )

    pred_tick = int(latest_rec["tick_count"])
    expl_raw = latest_rec.get("explanation")
    expl_model = (
        ShapExplanationModel(**to_json_safe(expl_raw))
        if isinstance(expl_raw, dict)
        else None
    )

    return MachineExplanationResponse(
        machine_id=machine_resp.machine_id,
        current_tick=machine_resp.tick_count,
        prediction_tick=pred_tick,
        explanation_tick=pred_tick if expl_model is not None else None,
        shap_explanation_status=machine_resp.shap_explanation_status,
        explanation=expl_model,
        explanation_error=latest_rec.get("explanation_error"),
    )


def build_telemetry_history_items(
    manager: MachineManager,
    machine_id: str,
    limit: int,
) -> tuple[int, list[TelemetryHistoryItem]]:
    history = manager.get_history(machine_id)
    total = len(history)
    sliced = history[-limit:] if limit > 0 else []
    items: list[TelemetryHistoryItem] = []
    for snap in sliced:
        st = snap["status"]
        rd = to_json_safe(snap["readings"])
        items.append(
            TelemetryHistoryItem(
                machine_id=str(st["machine_id"]),
                tick_count=int(st["tick_count"]),
                machine_status=st["current_status"],
                scenario=str(snap["scenario"]),
                timestamp=normalize_utc_timestamp(st.get("last_updated")),
                readings=SensorReadingsModel(**rd),
            )
        )
    return total, items


def build_prediction_history_items(
    manager: MachineManager,
    machine_id: str,
    limit: int,
) -> tuple[int, list[PredictionHistoryItem]]:
    history = manager.get_prediction_history(machine_id)
    total = len(history)
    sliced = history[-limit:] if limit > 0 else []
    items: list[PredictionHistoryItem] = []
    for rec in sliced:
        pred_raw = rec.get("prediction")
        pred_model = None
        prob = None
        risk_level = "UNKNOWN"
        if isinstance(pred_raw, dict):
            safe_pred = to_json_safe(pred_raw)
            prob = safe_pred.get("failure_probability")
            pred_model = PredictionPayloadModel(
                prediction=int(safe_pred["prediction"]),
                failure_probability=prob,
                status=str(safe_pred["status"]),
            )
            if prob is not None:
                try:
                    risk_level = str(determine_machine_action(prob)["status"])
                except ValueError:
                    risk_level = "UNKNOWN"
        items.append(
            PredictionHistoryItem(
                machine_id=str(rec["machine_id"]),
                tick_count=int(rec["tick_count"]),
                machine_status=rec["machine_status"],
                timestamp=normalize_utc_timestamp(rec.get("timestamp")),
                readings=SensorReadingsModel(**to_json_safe(rec["readings"])),
                prediction=pred_model,
                failure_probability=prob,
                risk_level=risk_level,
                shap_status=str(rec.get("shap_status", "unavailable")),  # type: ignore[arg-type]
                has_explanation=rec.get("explanation") is not None,
                prediction_error=rec.get("prediction_error"),
                explanation_error=rec.get("explanation_error"),
            )
        )
    return total, items


def build_control_history_items(
    manager: MachineManager,
    machine_id: str,
    limit: int,
) -> tuple[int, list[ControlEventModel]]:
    history = manager.get_control_history(machine_id)
    total = len(history)
    sliced = history[-limit:] if limit > 0 else []
    items = [
        ControlEventModel(
            **{
                **to_json_safe(evt),
                "timestamp": normalize_utc_timestamp(evt.get("timestamp")),
            }
        )
        for evt in sliced
    ]
    return total, items


def build_fleet_summary(
    manager: MachineManager,
    *,
    allowed_machine_ids: set[str] | None = None,
) -> FleetSummaryResponse:
    """Compute fleet-level statistics directly from live machine states within authorized scope."""
    statuses = manager.get_all_machines_status()
    if allowed_machine_ids is not None:
        statuses = [st for st in statuses if str(st["machine_id"]) in allowed_machine_ids]
    counts_by_state = {
        "RUNNING": 0,
        "SLOWED": 0,
        "STOPPED": 0,
        "IDLE": 0,
        "MAINTENANCE": 0,
    }
    counts_by_risk: dict[str, int] = {
        "NORMAL": 0,
        "WARNING": 0,
        "CRITICAL": 0,
        "EMERGENCY": 0,
        "UNKNOWN": 0,
    }
    emergency_lockouts = 0
    maintenance_required = 0
    active_tasks = 0
    latest_probs: dict[str, float | None] = {}

    for st in statuses:
        mid = str(st["machine_id"])
        state = str(st["current_status"])
        if state in counts_by_state:
            counts_by_state[state] += 1

        risk = str(st.get("current_risk_level", "NORMAL"))
        counts_by_risk[risk] = counts_by_risk.get(risk, 0) + 1

        if st.get("emergency_lockout"):
            emergency_lockouts += 1
        if st.get("maintenance_required"):
            maintenance_required += 1
        if st.get("task_running"):
            active_tasks += 1

        entry = manager._get_entry(mid)
        if entry.engine.prediction_history and entry.engine.prediction_history[-1].get(
            "prediction"
        ) is not None:
            latest_probs[mid] = to_json_safe(st.get("current_failure_probability"))
        else:
            latest_probs[mid] = None

    return FleetSummaryResponse(
        timestamp=normalize_utc_timestamp(None),
        total_registered_machines=len(statuses),
        running_machines=counts_by_state["RUNNING"],
        slowed_machines=counts_by_state["SLOWED"],
        stopped_machines=counts_by_state["STOPPED"],
        idle_machines=counts_by_state["IDLE"],
        maintenance_machines=counts_by_state["MAINTENANCE"],
        emergency_lockout_machines=emergency_lockouts,
        maintenance_required_machines=maintenance_required,
        active_simulation_tasks=active_tasks,
        counts_by_risk_level=counts_by_risk,
        latest_failure_probabilities=latest_probs,
    )
