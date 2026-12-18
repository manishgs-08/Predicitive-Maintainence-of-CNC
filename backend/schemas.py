"""Pydantic request/response models and JSON-safe serialization helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import math
import re
from typing import Any, Literal

import numpy as np
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from simulation.cnc_machine import MachineState, VALID_MACHINE_TYPES
from simulation.sensor_generator import SimulationScenario
from src.control_system import PROTOTYPE_SAFETY_NOTICE

_MACHINE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

SHAP_OUTPUT_SPACE_DOC = (
    "Raw SHAP values represent additive feature contributions in XGBoost log-odds "
    "(margin) space relative to base_value, NOT percentage changes in failure probability."
)


def to_json_safe(value: Any) -> Any:
    """Recursively convert NumPy/Enum/datetime values and sanitize non-finite floats."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, np.ndarray):
        return [to_json_safe(item) for item in value.tolist()]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {str(k): to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json_safe(item) for item in value]
    return value


def normalize_utc_timestamp(ts: str | None) -> str:
    """Ensure ISO-8601 timestamps always carry explicit UTC timezone info."""
    if not ts:
        return datetime.now(timezone.utc).isoformat()
    parsed = datetime.fromisoformat(ts)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class MachineRegisterRequest(BaseModel):
    """Request payload for registering a new virtual CNC machine."""

    model_config = ConfigDict(
        populate_by_name=True,
        json_schema_extra={
            "example": {
                "machine_id": "CNC-001",
                "machine_name": "Mill Alpha",
                "machine_type": "M",
                "scenario": "normal",
                "tick_interval": 1.0,
                "control_enabled": True,
                "shap_enabled": True,
            }
        },
    )

    machine_id: str = Field(..., description="Unique alphanumeric machine identifier.")
    machine_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Human-readable machine label; defaults to machine_id if omitted.",
    )
    machine_type: str = Field(
        default="M",
        description="AI4I machine quality variant: L (Low), M (Medium), or H (High).",
    )
    scenario: SimulationScenario = Field(
        default=SimulationScenario.NORMAL,
        description="Initial operating simulation scenario.",
    )
    tick_interval: float = Field(
        default=1.0,
        validation_alias=AliasChoices("tick_interval", "tick_interval_seconds"),
        gt=0.0,
        le=3600.0,
        description="Simulation step interval in seconds (must be > 0 and <= 3600).",
    )
    seed: int | None = Field(
        default=None,
        description="Optional RNG seed; if omitted, a deterministic per-machine seed is derived from machine_id.",
    )
    max_history: int = Field(
        default=500,
        ge=1,
        le=5000,
        description="Bounded in-memory history length per machine.",
    )
    ai_enabled: bool = Field(default=True, description="Enable AI failure prediction.")
    control_enabled: bool = Field(
        default=True, description="Enable autonomous closed-loop AI control."
    )
    shap_enabled: bool = Field(
        default=True, description="Enable asynchronous SHAP explanations."
    )
    critical_confirm_ticks: int = Field(
        default=2,
        ge=1,
        le=20,
        description="Consecutive CRITICAL ticks required before speed reduction.",
    )
    recovery_confirm_ticks: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Consecutive NORMAL ticks required to resume from AI slowdown.",
    )
    degradation_profile: Literal["auto", "balanced", "mechanical", "thermal", "tool_wear"] = Field(
        default="auto",
        description="Synthetic autonomous degradation tendency ('auto' selects deterministically from RNG seed).",
    )
    degradation_rate_multiplier: float = Field(
        default=1.0,
        ge=0.2,
        le=20.0,
        description="Simulation time-compression factor for synthetic degradation speed (1.0 = default).",
    )

    @field_validator("machine_id")
    @classmethod
    def validate_machine_id(cls, value: str) -> str:
        clean = value.strip()
        if not _MACHINE_ID_PATTERN.match(clean):
            raise ValueError(
                "machine_id must be 1-64 characters of letters, digits, '-' or '_' "
                "starting with a letter or digit."
            )
        return clean

    @field_validator("machine_name")
    @classmethod
    def validate_machine_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("machine_name must not be blank.")
        return clean

    @field_validator("machine_type")
    @classmethod
    def validate_machine_type(cls, value: str) -> str:
        clean = value.strip().upper()
        if clean not in VALID_MACHINE_TYPES:
            raise ValueError(f"machine_type must be one of {VALID_MACHINE_TYPES}.")
        return clean


class StartMachineRequest(BaseModel):
    """Optional parameters when starting a machine."""

    session_id: str | None = Field(default=None, max_length=120)
    max_ticks: int | None = Field(default=None, ge=1, le=100000)


class StopMachineRequest(BaseModel):
    """Optional parameters when stopping a machine."""

    emergency: bool = Field(
        default=False,
        description="If true, activates emergency lockout requiring maintenance recovery.",
    )
    reason: str | None = Field(default=None, max_length=500)
    stop_task: bool = Field(
        default=False,
        description="If true, also halts the background simulation loop.",
    )


class SlowMachineRequest(BaseModel):
    """Request parameters for reducing machine operating speed."""

    speed_factor: float = Field(
        default=0.5,
        ge=0.1,
        lt=1.0,
        description="Target speed multiplier in [0.1, 1.0).",
    )


class RecoverMachineRequest(BaseModel):
    """Request payload for maintenance recovery approval and lockout reset."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "notes": "Inspected spindle and replaced cutting insert",
                "reset_tool_wear": True,
                "confirm_recovery": True,
            }
        }
    )

    authorized_by: str | None = Field(
        default=None,
        max_length=120,
        description=(
            "Ignored for authorization; backend always records the authenticated technician identity."
        ),
    )
    request_id: str | None = Field(
        default=None,
        description="Optional maintenance request ID associated with this recovery.",
    )
    notes: str | None = Field(default=None, max_length=500)
    reset_tool_wear: bool | None = Field(
        default=None,
        description=(
            "Explicitly reset accumulated tool wear to 0.0 during maintenance. "
            "If omitted, automatically resets when the latest inspection record marks tool_replaced=True."
        ),
    )
    resolve_fault_scenario: bool = Field(
        default=True,
        description=(
            "Reset an abnormal fault simulation scenario (such as combined_stress) back to normal "
            "operating conditions when maintenance has resolved the fault."
        ),
    )
    allow_unresolved_override: bool = Field(
        default=False,
        description=(
            "Advanced simulation testing option allowing recovery approval even when underlying "
            "degradation/fault conditions have not been repaired."
        ),
    )
    confirm_recovery: bool = Field(
        default=True,
        description="Explicit technician confirmation that maintenance inspection is complete.",
    )


class ScenarioUpdateRequest(BaseModel):
    """Request payload for updating a machine's simulation scenario and/or demo degradation speed."""

    scenario: SimulationScenario
    degradation_rate_multiplier: float | None = Field(
        default=None,
        ge=0.2,
        le=20.0,
        description="Optional simulation degradation acceleration multiplier for demonstrations.",
    )


class ManualPredictRequest(BaseModel):
    """Manual prediction input matching the AI4I 2020 6-feature model schema."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={
            "example": {
                "Type": "M",
                "Air temperature [K]": 300.2,
                "Process temperature [K]": 310.4,
                "Rotational speed [rpm]": 1450,
                "Torque [Nm]": 42.5,
                "Tool wear [min]": 120,
                "include_shap": True,
            }
        },
    )

    machine_type: str = Field(..., alias="Type", description="Machine quality type: L, M, or H.")
    air_temperature: float = Field(..., alias="Air temperature [K]", ge=250.0, le=350.0)
    process_temperature: float = Field(..., alias="Process temperature [K]", ge=250.0, le=400.0)
    rotational_speed: float = Field(..., alias="Rotational speed [rpm]", ge=0.0, le=5000.0)
    torque: float = Field(..., alias="Torque [Nm]", ge=0.0, le=200.0)
    tool_wear: float = Field(..., alias="Tool wear [min]", ge=0.0, le=500.0)
    include_shap: bool = Field(default=True, description="Include SHAP feature contributions.")

    @field_validator("machine_type")
    @classmethod
    def validate_type(cls, value: str) -> str:
        clean = value.strip().upper()
        if clean not in VALID_MACHINE_TYPES:
            raise ValueError(f"Type must be one of {VALID_MACHINE_TYPES}.")
        return clean

    def to_model_input(self) -> dict[str, Any]:
        return {
            "Type": self.machine_type,
            "Air temperature [K]": float(self.air_temperature),
            "Process temperature [K]": float(self.process_temperature),
            "Rotational speed [rpm]": float(self.rotational_speed),
            "Torque [Nm]": float(self.torque),
            "Tool wear [min]": float(self.tool_wear),
        }


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    """Consistent API error envelope without internal stack traces."""

    detail: str
    error_code: str
    timestamp: str


class SensorReadingsModel(BaseModel):
    """AI4I-calibrated sensor snapshot."""

    model_config = ConfigDict(populate_by_name=True)

    machine_type: str = Field(..., alias="Type")
    air_temperature: float = Field(..., alias="Air temperature [K]")
    process_temperature: float = Field(..., alias="Process temperature [K]")
    rotational_speed: float = Field(..., alias="Rotational speed [rpm]")
    torque: float = Field(..., alias="Torque [Nm]")
    tool_wear: float = Field(..., alias="Tool wear [min]")


class ShapContributionModel(BaseModel):
    feature: str
    value: Any
    shap_value: float
    abs_shap_value: float
    direction: Literal["increases_risk", "decreases_risk", "neutral"]
    impact_share_pct: float
    impact_level: Literal["high", "moderate", "low"]


class ShapExplanationModel(BaseModel):
    base_value: float
    model_margin: float
    shap_probability: float
    output_space: str = SHAP_OUTPUT_SPACE_DOC
    contributions: list[ShapContributionModel]
    top_contributors: list[ShapContributionModel]
    raw_encoded_contributions: dict[str, float]
    disclaimer: str


class PredictionPayloadModel(BaseModel):
    prediction: int
    failure_probability: float | None
    status: str


class DegradationStateModel(BaseModel):
    """Synthetic per-machine physical degradation state (distinct from AI/SHAP outputs)."""

    mechanical_degradation: float
    thermal_degradation: float
    wear_acceleration_factor: float
    operating_time_seconds: float
    degradation_profile: str
    degradation_rate_multiplier: float
    synthetic_notice: str = (
        "Synthetic digital twin wear/thermal approximation; not a validated physical CNC failure model."
    )


class MachineResponse(BaseModel):
    """Serialized digital twin status, AI risk, control state, and freshness metadata."""

    machine_id: str
    machine_name: str
    machine_type: str
    scenario: str
    current_status: MachineState
    task_running: bool
    speed_factor: float
    ai_slowed: bool
    tick_count: int
    timestamp: str
    latest_sensor_readings: SensorReadingsModel
    failure_probability: float | None
    risk_level: str
    ai_recommended_action: str
    executed_action: str
    maintenance_required: bool
    emergency_lockout: bool
    control_enabled: bool
    shap_enabled: bool
    shap_explanation_status: Literal["available", "pending", "error", "disabled", "unavailable"]
    prediction_freshness: Literal["current", "stale", "unavailable"]
    latest_prediction_tick: int | None
    latest_explanation_tick: int | None
    last_maintenance_notes: str | None = None
    last_error: str | None = None
    last_prediction_error: str | None = None
    last_explanation_error: str | None = None
    control_history_count: int = 0
    degradation_state: DegradationStateModel | None = None
    prototype_notice: str = PROTOTYPE_SAFETY_NOTICE


class TelemetryResponse(BaseModel):
    machine_id: str
    tick_count: int
    current_status: MachineState
    timestamp: str
    readings: SensorReadingsModel


class TelemetryHistoryItem(BaseModel):
    machine_id: str
    tick_count: int
    machine_status: MachineState
    scenario: str
    timestamp: str
    readings: SensorReadingsModel


class TelemetryHistoryResponse(BaseModel):
    machine_id: str
    limit: int
    total_available: int
    items: list[TelemetryHistoryItem]


class MachinePredictionResponse(BaseModel):
    machine_id: str
    current_tick: int
    prediction_tick: int | None
    prediction_freshness: Literal["current", "stale", "unavailable"]
    timestamp: str | None
    prediction: PredictionPayloadModel | None
    failure_probability: float | None
    risk_level: str
    ai_recommended_action: str
    shap_explanation_status: Literal["available", "pending", "error", "disabled", "unavailable"]
    prediction_error: str | None = None


class PredictionHistoryItem(BaseModel):
    machine_id: str
    tick_count: int
    machine_status: MachineState
    timestamp: str
    readings: SensorReadingsModel
    prediction: PredictionPayloadModel | None
    failure_probability: float | None
    risk_level: str
    shap_status: Literal["available", "pending", "error", "disabled", "unavailable"]
    has_explanation: bool
    prediction_error: str | None = None
    explanation_error: str | None = None


class PredictionHistoryResponse(BaseModel):
    machine_id: str
    limit: int
    total_available: int
    items: list[PredictionHistoryItem]


class MachineExplanationResponse(BaseModel):
    machine_id: str
    current_tick: int
    prediction_tick: int | None
    explanation_tick: int | None
    shap_explanation_status: Literal["available", "pending", "error", "disabled", "unavailable"]
    output_space: str = SHAP_OUTPUT_SPACE_DOC
    explanation: ShapExplanationModel | None = None
    explanation_error: str | None = None


class ControlEventModel(BaseModel):
    event_id: str
    machine_id: str
    tick_count: int
    timestamp: str
    failure_probability: float | None
    risk_level: str
    previous_state: str
    new_state: str
    recommended_action: str
    executed_action: str
    reason: str
    shap_status: str
    shap_reference: dict[str, Any] | None = None
    emergency_lockout: bool


class ControlHistoryResponse(BaseModel):
    machine_id: str
    limit: int
    total_available: int
    items: list[ControlEventModel]


class ManualPredictResponse(BaseModel):
    input: dict[str, Any]
    prediction: PredictionPayloadModel
    failure_probability: float
    risk_level: str
    recommended_action: str
    speed_recommendation: str
    maintenance_required: bool
    explanation_status: Literal["available", "error", "disabled"]
    output_space: str = SHAP_OUTPUT_SPACE_DOC
    explanation: ShapExplanationModel | None = None
    explanation_error: str | None = None
    prototype_notice: str = PROTOTYPE_SAFETY_NOTICE


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    timestamp: str
    registered_machines: int
    active_simulation_tasks: int
    prototype_notice: str = PROTOTYPE_SAFETY_NOTICE


class SystemStatusResponse(BaseModel):
    status: str
    timestamp: str
    total_machines: int
    max_machines: int
    active_simulation_tasks: int
    websocket_clients: int
    model_loaded: bool
    explainer_warmed: bool
    prototype_notice: str = PROTOTYPE_SAFETY_NOTICE


class FleetSummaryResponse(BaseModel):
    timestamp: str
    total_registered_machines: int
    running_machines: int
    slowed_machines: int
    stopped_machines: int
    idle_machines: int
    maintenance_machines: int
    emergency_lockout_machines: int
    maintenance_required_machines: int
    active_simulation_tasks: int
    counts_by_risk_level: dict[str, int]
    latest_failure_probabilities: dict[str, float | None]


class ScenarioInfo(BaseModel):
    name: str
    description: str


class ScenariosResponse(BaseModel):
    scenarios: list[ScenarioInfo]
    machine_states: list[str]
    machine_types: list[str]


# ---------------------------------------------------------------------------
# Authentication, Users, Assignments, Maintenance, Notifications & Audit
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=1, max_length=256)


class UserResponse(BaseModel):
    user_id: str
    full_name: str
    username: str
    email: str | None = None
    role: Literal["WORKER", "MANAGER", "TECHNICIAN"]
    is_active: bool
    created_at: str
    updated_at: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: str
    session_id: str
    user: UserResponse


class WsTicketResponse(BaseModel):
    ticket: str
    expires_in_seconds: int


class CreateUserRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=120)
    username: str = Field(..., min_length=2, max_length=64)
    email: str | None = Field(default=None, max_length=160)
    password: str = Field(..., min_length=4, max_length=256)
    role: str = Field(default="WORKER")


class UpdateUserRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=160)
    is_active: bool | None = None
    role: str | None = None  # Explicitly rejected by service if supplied


class AssignmentCreateRequest(BaseModel):
    machine_id: str = Field(..., min_length=1, max_length=64)
    worker_id: str | None = None
    technician_id: str | None = None


class AssignmentUpdateRequest(BaseModel):
    worker_id: str | None = None
    technician_id: str | None = None


class AssignmentResponse(BaseModel):
    assignment_id: str
    machine_id: str
    worker_id: str | None = None
    technician_id: str | None = None
    worker_username: str | None = None
    worker_name: str | None = None
    technician_username: str | None = None
    technician_name: str | None = None
    assigned_by: str
    assigned_at: str
    updated_at: str
    is_active: bool


class MaintenanceRequestCreate(BaseModel):
    machine_id: str = Field(..., min_length=1, max_length=64)
    issue_category: str = Field(..., min_length=2, max_length=100)
    issue_description: str = Field(..., min_length=3, max_length=1000)
    notes: str | None = Field(default=None, max_length=500)
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"


class MaintenanceAssignRequest(BaseModel):
    technician_id: str = Field(..., min_length=1)
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None
    notes: str | None = Field(default=None, max_length=500)


class MaintenanceRecordCreate(BaseModel):
    inspection_notes: str = Field(..., min_length=3, max_length=1000)
    diagnosed_issue: str = Field(..., min_length=2, max_length=500)
    maintenance_performed: str = Field(..., min_length=2, max_length=1000)
    tool_replaced: bool = False
    mechanical_repair: bool = False
    cooling_serviced: bool = False
    full_overhaul: bool = False
    awaiting_recovery: bool = True


class MaintenanceCompleteRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=500)


class NotificationResponse(BaseModel):
    notification_id: str
    recipient_user_id: str
    machine_id: str | None = None
    maintenance_request_id: str | None = None
    incident_id: str | None = None
    event_id: str | None = None
    event_type: str
    severity: Literal["INFO", "SUCCESS", "WARNING", "HIGH", "CRITICAL"]
    title: str
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    is_read: bool
    read_at: str | None = None
    is_acknowledged: bool
    acknowledged_at: str | None = None


class UnreadCountResponse(BaseModel):
    unread_count: int


class AuditRecordResponse(BaseModel):
    audit_id: str
    acting_user_id: str | None = None
    acting_username: str | None = None
    acting_role: str | None = None
    machine_id: str | None = None
    operation: str
    operation_result: Literal["SUCCESS", "DENIED", "FAILED"]
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: str
