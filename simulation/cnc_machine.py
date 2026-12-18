"""Virtual CNC machine state model and lifecycle transitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class MachineState(str, Enum):
    """Supported operating states for a simulated CNC machine."""

    IDLE = "IDLE"
    RUNNING = "RUNNING"
    SLOWED = "SLOWED"
    STOPPED = "STOPPED"
    MAINTENANCE = "MAINTENANCE"


VALID_MACHINE_TYPES = ("L", "M", "H")
VALID_DEGRADATION_PROFILES = ("balanced", "mechanical", "thermal", "tool_wear")

ALLOWED_TRANSITIONS: dict[MachineState, set[MachineState]] = {
    MachineState.IDLE: {
        MachineState.RUNNING,
        MachineState.STOPPED,
        MachineState.MAINTENANCE,
    },
    MachineState.RUNNING: {
        MachineState.SLOWED,
        MachineState.STOPPED,
    },
    MachineState.SLOWED: {
        MachineState.RUNNING,
        MachineState.STOPPED,
    },
    MachineState.STOPPED: {
        MachineState.RUNNING,
        MachineState.MAINTENANCE,
    },
    MachineState.MAINTENANCE: {
        MachineState.IDLE,
        MachineState.STOPPED,
    },
}


class InvalidStateTransitionError(ValueError):
    """Raised when an invalid machine state transition is requested."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class CNCMachine:
    """Represents a single independent virtual CNC machine digital twin."""

    machine_id: str
    machine_name: str
    machine_type: str = "M"
    current_status: MachineState = MachineState.IDLE
    rotational_speed: float = 0.0
    air_temperature: float = 300.0
    process_temperature: float = 300.0
    torque: float = 0.0
    tool_wear: float = 0.0
    current_failure_probability: float = 0.0
    current_risk_level: str = "NORMAL"
    current_control_action: str = "IDLE"
    emergency_lockout: bool = False
    maintenance_required: bool = False
    current_session_id: str | None = None
    speed_factor: float = 1.0
    tick_count: int = 0
    last_updated: str = field(default_factory=_utc_now_iso)
    last_maintenance_notes: str | None = None
    ai_slowed: bool = False
    latest_prediction: dict[str, Any] | None = None
    latest_explanation: dict[str, Any] | None = None
    last_prediction_error: str | None = None
    last_explanation_error: str | None = None
    mechanical_degradation: float = 0.0
    thermal_degradation: float = 0.0
    wear_acceleration_factor: float = 1.0
    operating_time_seconds: float = 0.0
    degradation_profile: str = "balanced"
    degradation_rate_multiplier: float = 1.0

    def __post_init__(self) -> None:
        if not self.machine_id or not self.machine_id.strip():
            raise ValueError("machine_id must be a non-empty string.")
        if not self.machine_name or not self.machine_name.strip():
            raise ValueError("machine_name must be a non-empty string.")

        normalized_type = self.machine_type.strip().upper()
        if normalized_type not in VALID_MACHINE_TYPES:
            raise ValueError(
                f"Invalid machine_type '{self.machine_type}'. Must be one of {VALID_MACHINE_TYPES}."
            )
        self.machine_type = normalized_type

        if not isinstance(self.current_status, MachineState):
            self.current_status = MachineState(self.current_status)

        if not (0.1 <= self.speed_factor <= 1.0):
            raise ValueError("speed_factor must be between 0.1 and 1.0.")

        clean_profile = self.degradation_profile.strip().lower()
        if clean_profile not in VALID_DEGRADATION_PROFILES:
            raise ValueError(
                f"Invalid degradation_profile '{self.degradation_profile}'. "
                f"Must be one of {VALID_DEGRADATION_PROFILES}."
            )
        self.degradation_profile = clean_profile
        self.mechanical_degradation = round(max(0.0, min(1.0, float(self.mechanical_degradation))), 4)
        self.thermal_degradation = round(max(0.0, min(1.0, float(self.thermal_degradation))), 4)
        self.wear_acceleration_factor = round(max(1.0, min(3.0, float(self.wear_acceleration_factor))), 4)
        self.operating_time_seconds = round(max(0.0, float(self.operating_time_seconds)), 2)
        if not (0.2 <= float(self.degradation_rate_multiplier) <= 20.0):
            raise ValueError("degradation_rate_multiplier must be between 0.2 and 20.0.")
        self.degradation_rate_multiplier = round(float(self.degradation_rate_multiplier), 2)

    def _validate_transition(self, target_state: MachineState) -> None:
        allowed = ALLOWED_TRANSITIONS.get(self.current_status, set())
        if target_state not in allowed:
            raise InvalidStateTransitionError(
                f"Machine '{self.machine_id}' cannot transition from "
                f"{self.current_status.value} to {target_state.value}."
            )

    def start(self, session_id: str | None = None) -> MachineState:
        """Start or resume normal-speed operation (rejected during lockout or maintenance)."""
        if self.emergency_lockout:
            raise InvalidStateTransitionError(
                f"Machine '{self.machine_id}' is under emergency lockout and requires "
                "maintenance inspection and recovery approval before starting."
            )

        self._validate_transition(MachineState.RUNNING)
        self.current_status = MachineState.RUNNING
        self.speed_factor = 1.0
        self.ai_slowed = False
        self.current_control_action = "RUN"
        if session_id is not None:
            self.current_session_id = session_id
        self.last_updated = _utc_now_iso()
        return self.current_status

    def reduce_speed(self, speed_factor: float = 0.5, by_ai: bool = False) -> MachineState:
        """Reduce operating speed into SLOWED state."""
        if not (0.1 <= speed_factor < 1.0):
            raise ValueError("speed_factor for SLOWED state must be in [0.1, 1.0).")

        if self.current_status != MachineState.SLOWED:
            self._validate_transition(MachineState.SLOWED)

        self.current_status = MachineState.SLOWED
        self.speed_factor = float(speed_factor)
        self.ai_slowed = bool(by_ai)
        if self.rotational_speed > 0:
            self.rotational_speed = round(self.rotational_speed * self.speed_factor, 2)
        self.current_control_action = "REDUCE_SPEED"
        self.last_updated = _utc_now_iso()
        return self.current_status

    def stop(
        self,
        emergency: bool = False,
        reason: str | None = None,
    ) -> MachineState:
        """Stop the machine; sets speed and torque to zero and pauses tool wear."""
        self._validate_transition(MachineState.STOPPED)
        self.current_status = MachineState.STOPPED
        self.rotational_speed = 0.0
        self.torque = 0.0
        self.speed_factor = 1.0
        self.ai_slowed = False

        if emergency:
            self.emergency_lockout = True
            self.maintenance_required = True
            self.current_control_action = "EMERGENCY_STOP"
        else:
            self.current_control_action = "STOP"

        if reason:
            self.last_maintenance_notes = reason
        self.last_updated = _utc_now_iso()
        return self.current_status

    def enter_maintenance(self) -> MachineState:
        """Place an IDLE or STOPPED machine into MAINTENANCE state."""
        self._validate_transition(MachineState.MAINTENANCE)
        self.current_status = MachineState.MAINTENANCE
        self.rotational_speed = 0.0
        self.torque = 0.0
        self.current_control_action = "MAINTENANCE"
        self.last_updated = _utc_now_iso()
        return self.current_status

    def approve_recovery(
        self,
        notes: str | None = None,
        reset_tool_wear: bool = False,
        authorized_by: str | None = None,
        resolve_fault_conditions: bool = True,
        repair_mechanical: bool = False,
        repair_cooling: bool = False,
        cool_temperatures: bool | None = None,
        next_degradation_profile: str | None = None,
    ) -> MachineState:
        """Clear emergency lockout/maintenance flag, apply targeted repairs, and return to IDLE."""
        if self.current_status not in (MachineState.MAINTENANCE, MachineState.STOPPED):
            raise InvalidStateTransitionError(
                f"Machine '{self.machine_id}' cannot approve recovery from "
                f"{self.current_status.value}; machine must be STOPPED or in MAINTENANCE."
            )

        self.emergency_lockout = False
        self.maintenance_required = False
        self.ai_slowed = False
        self.speed_factor = 1.0
        self.rotational_speed = 0.0
        self.torque = 0.0
        if reset_tool_wear:
            self.tool_wear = 0.0
        if resolve_fault_conditions or repair_mechanical:
            self.mechanical_degradation = 0.0
        if resolve_fault_conditions or repair_cooling:
            self.thermal_degradation = 0.0
        should_cool = (
            bool(cool_temperatures)
            if cool_temperatures is not None
            else (resolve_fault_conditions or repair_cooling)
        )
        if should_cool:
            # Return residual thermal state to normal idle baseline after cooling service or stress scenario reset.
            self.air_temperature = 300.0
            self.process_temperature = 300.0

        self.wear_acceleration_factor = round(
            1.0 + 0.45 * self.mechanical_degradation + 0.20 * self.thermal_degradation,
            4,
        )
        if next_degradation_profile is not None:
            clean_next = next_degradation_profile.strip().lower()
            if clean_next in VALID_DEGRADATION_PROFILES:
                self.degradation_profile = clean_next

        # Clear stale pre-recovery prediction and risk metadata so IDLE awaits fresh telemetry.
        self.current_failure_probability = 0.0
        self.current_risk_level = "NORMAL"
        self.latest_prediction = None
        self.latest_explanation = None
        self.last_prediction_error = None
        self.last_explanation_error = None

        if notes is not None:
            self.last_maintenance_notes = (
                f"[{authorized_by}] {notes}" if authorized_by else notes
            )
        elif authorized_by is not None:
            self.last_maintenance_notes = f"Recovery approved by {authorized_by}"

        if self.current_status == MachineState.MAINTENANCE:
            self._validate_transition(MachineState.IDLE)
        self.current_status = MachineState.IDLE
        self.current_control_action = "RECOVERY_APPROVED"
        self.last_updated = _utc_now_iso()
        return self.current_status

    def update_sensors(
        self,
        air_temperature: float,
        process_temperature: float,
        rotational_speed: float,
        torque: float,
        tool_wear: float,
    ) -> None:
        """Apply updated sensor readings to the machine state."""
        self.air_temperature = round(float(air_temperature), 2)
        self.process_temperature = round(float(process_temperature), 2)
        self.rotational_speed = round(max(0.0, float(rotational_speed)), 2)
        self.torque = round(max(0.0, float(torque)), 2)
        self.tool_wear = round(max(0.0, float(tool_wear)), 2)
        self.tick_count += 1
        self.last_updated = _utc_now_iso()

    def update_state(
        self,
        failure_probability: float | None = None,
        risk_level: str | None = None,
        control_action: str | None = None,
        maintenance_required: bool | None = None,
    ) -> None:
        """Update AI prediction and control metadata on the machine."""
        if failure_probability is not None:
            self.current_failure_probability = round(float(failure_probability), 2)
        if risk_level is not None:
            self.current_risk_level = risk_level
        if control_action is not None:
            self.current_control_action = control_action
        if maintenance_required is not None:
            self.maintenance_required = bool(maintenance_required)
        self.last_updated = _utc_now_iso()

    def update_ai_result(
        self,
        ai_result: dict[str, Any],
        preserve_existing_explanation_when_pending: bool = False,
    ) -> None:
        """Store independent prediction and SHAP explanation results for this machine."""
        prediction = ai_result.get("prediction")
        explanation = ai_result.get("explanation")
        self.latest_prediction = dict(prediction) if isinstance(prediction, dict) else None
        if isinstance(explanation, dict):
            self.latest_explanation = dict(explanation)
        elif not preserve_existing_explanation_when_pending:
            self.latest_explanation = None
        self.last_prediction_error = ai_result.get("prediction_error")
        self.last_explanation_error = ai_result.get("explanation_error")
        if self.latest_prediction is not None and "failure_probability" in self.latest_prediction:
            self.current_failure_probability = round(
                float(self.latest_prediction["failure_probability"]), 2
            )
        self.last_updated = _utc_now_iso()

    def to_model_input(self) -> dict[str, Any]:
        """Return sensor readings keyed identically to the AI4I model's expected features."""
        return {
            "Type": self.machine_type,
            "Air temperature [K]": self.air_temperature,
            "Process temperature [K]": self.process_temperature,
            "Rotational speed [rpm]": self.rotational_speed,
            "Torque [Nm]": self.torque,
            "Tool wear [min]": self.tool_wear,
        }

    def get_status(self) -> dict[str, Any]:
        """Return a serializable snapshot of the machine's current state."""
        return {
            "machine_id": self.machine_id,
            "machine_name": self.machine_name,
            "machine_type": self.machine_type,
            "current_status": self.current_status.value,
            "rotational_speed": self.rotational_speed,
            "air_temperature": self.air_temperature,
            "process_temperature": self.process_temperature,
            "torque": self.torque,
            "tool_wear": self.tool_wear,
            "current_failure_probability": self.current_failure_probability,
            "current_risk_level": self.current_risk_level,
            "current_control_action": self.current_control_action,
            "emergency_lockout": self.emergency_lockout,
            "maintenance_required": self.maintenance_required,
            "current_session_id": self.current_session_id,
            "speed_factor": self.speed_factor,
            "ai_slowed": self.ai_slowed,
            "tick_count": self.tick_count,
            "last_updated": self.last_updated,
            "last_maintenance_notes": self.last_maintenance_notes,
            "latest_prediction": dict(self.latest_prediction) if self.latest_prediction else None,
            "latest_explanation": dict(self.latest_explanation) if self.latest_explanation else None,
            "last_prediction_error": self.last_prediction_error,
            "last_explanation_error": self.last_explanation_error,
            "mechanical_degradation": self.mechanical_degradation,
            "thermal_degradation": self.thermal_degradation,
            "wear_acceleration_factor": self.wear_acceleration_factor,
            "operating_time_seconds": self.operating_time_seconds,
            "degradation_profile": self.degradation_profile,
            "degradation_rate_multiplier": self.degradation_rate_multiplier,
        }
