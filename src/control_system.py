"""Threshold-based AI control recommendations and closed-loop CNC control policy.

Note: This module implements a software digital twin prototype for simulated
predictive maintenance control. It is NOT a certified industrial safety controller.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from simulation.cnc_machine import CNCMachine

PROTOTYPE_SAFETY_NOTICE = (
    "Software digital twin prototype control logic; not a certified industrial safety controller."
)


def validate_failure_probability(failure_probability: Any) -> float:
    """Validate that failure_probability is a finite percentage in [0.0, 100.0]."""
    if isinstance(failure_probability, bool) or failure_probability is None:
        raise ValueError(
            f"failure_probability must be a finite number in [0, 100], got {failure_probability!r}."
        )
    try:
        prob = float(failure_probability)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"failure_probability must be numeric, got {failure_probability!r}."
        ) from exc

    if not math.isfinite(prob) or prob < 0.0 or prob > 100.0:
        raise ValueError(
            f"failure_probability must be finite and within [0.0, 100.0], got {prob!r}."
        )
    return prob


def determine_machine_action(failure_probability: float) -> dict[str, Any]:
    """Map a validated failure probability (%) to risk level and recommended action."""
    prob = validate_failure_probability(failure_probability)

    if prob < 20.0:
        return {
            "status": "NORMAL",
            "action": "Continue normal machine operation",
            "speed_recommendation": "100%",
            "maintenance_required": False,
        }

    if prob < 50.0:
        return {
            "status": "WARNING",
            "action": "Schedule preventive maintenance",
            "speed_recommendation": "100%",
            "maintenance_required": True,
        }

    if prob < 80.0:
        return {
            "status": "CRITICAL",
            "action": "Recommend speed reduction and inspection",
            "speed_recommendation": "50%",
            "maintenance_required": True,
        }

    return {
        "status": "EMERGENCY",
        "action": "Recommend simulated machine shutdown",
        "speed_recommendation": "0%",
        "maintenance_required": True,
    }


class ClosedLoopController:
    """Closed-loop AI controller with hysteresis and fail-safe prediction checks.

    Software digital twin prototype only; not a certified industrial safety controller.
    """

    def __init__(
        self,
        critical_confirm_ticks: int = 2,
        recovery_confirm_ticks: int = 3,
        prediction_failure_slow_ticks: int = 3,
        slow_speed_factor: float = 0.5,
        max_prediction_age_seconds: float | None = 30.0,
    ) -> None:
        if critical_confirm_ticks < 1:
            raise ValueError("critical_confirm_ticks must be >= 1.")
        if recovery_confirm_ticks < 1:
            raise ValueError("recovery_confirm_ticks must be >= 1.")
        if prediction_failure_slow_ticks < 1:
            raise ValueError("prediction_failure_slow_ticks must be >= 1.")
        if not (0.1 <= slow_speed_factor < 1.0):
            raise ValueError("slow_speed_factor must be in [0.1, 1.0).")
        if max_prediction_age_seconds is not None and max_prediction_age_seconds <= 0:
            raise ValueError("max_prediction_age_seconds must be positive or None.")

        self.critical_confirm_ticks = critical_confirm_ticks
        self.recovery_confirm_ticks = recovery_confirm_ticks
        self.prediction_failure_slow_ticks = prediction_failure_slow_ticks
        self.slow_speed_factor = float(slow_speed_factor)
        self.max_prediction_age_seconds = max_prediction_age_seconds

        self._critical_streak = 0
        self._normal_streak = 0
        self._prediction_fault_streak = 0
        self._slowdown_count = 0
        self._warning_streak = 0
        self._hold_slowed_for_maintenance = False
        self._ticks_since_resume: int | None = None

    def reset(self) -> None:
        """Reset hysteresis and fault confirmation counters."""
        self._critical_streak = 0
        self._normal_streak = 0
        self._prediction_fault_streak = 0
        self._slowdown_count = 0
        self._warning_streak = 0
        self._hold_slowed_for_maintenance = False
        self._ticks_since_resume = None

    def _validate_prediction_payload(
        self,
        prediction_result: dict[str, Any] | None,
        *,
        prediction_error: str | None = None,
        prediction_tick: int | None = None,
        current_tick: int | None = None,
        prediction_timestamp: float | None = None,
        now_monotonic: float | None = None,
    ) -> tuple[bool, float | None, str | None]:
        if prediction_error:
            return False, None, f"Prediction error: {prediction_error}"
        if not isinstance(prediction_result, dict):
            return False, None, "Missing prediction result"
        if prediction_result.get("stale") is True:
            return False, None, "Prediction explicitly marked stale"
        if (
            prediction_tick is not None
            and current_tick is not None
            and prediction_tick != current_tick
        ):
            return (
                False,
                None,
                f"Stale prediction tick ({prediction_tick} != {current_tick})",
            )
        if (
            self.max_prediction_age_seconds is not None
            and prediction_timestamp is not None
        ):
            now_val = time.monotonic() if now_monotonic is None else now_monotonic
            age = now_val - prediction_timestamp
            if age > self.max_prediction_age_seconds:
                return (
                    False,
                    None,
                    f"Stale prediction age ({age:.2f}s > {self.max_prediction_age_seconds:.2f}s)",
                )

        try:
            prob = validate_failure_probability(
                prediction_result.get("failure_probability")
            )
        except ValueError as exc:
            return False, None, str(exc)

        return True, prob, None

    def evaluate_and_apply(
        self,
        machine: CNCMachine,
        prediction_result: dict[str, Any] | None,
        *,
        prediction_error: str | None = None,
        prediction_tick: int | None = None,
        current_tick: int | None = None,
        prediction_timestamp: float | None = None,
        now_monotonic: float | None = None,
    ) -> dict[str, Any]:
        """Evaluate AI risk decision and execute safe state transitions on the machine."""
        from simulation.cnc_machine import MachineState

        previous_state = machine.current_status.value
        is_valid, failure_probability, fault_reason = self._validate_prediction_payload(
            prediction_result,
            prediction_error=prediction_error,
            prediction_tick=prediction_tick,
            current_tick=current_tick,
            prediction_timestamp=prediction_timestamp,
            now_monotonic=now_monotonic,
        )

        if not is_valid or failure_probability is None:
            return self._handle_invalid_prediction(
                machine=machine,
                previous_state=previous_state,
                fault_reason=fault_reason or "Invalid or unavailable prediction",
            )

        self._prediction_fault_streak = 0
        decision = determine_machine_action(failure_probability)
        risk_level = decision["status"]
        recommended_action = decision["action"]
        state_changed = False

        if machine.current_status in (
            MachineState.IDLE,
            MachineState.STOPPED,
            MachineState.MAINTENANCE,
        ):
            self._critical_streak = 0
            self._normal_streak = 0
            if machine.emergency_lockout:
                executed_action = "LOCKOUT_HELD"
                control_action = "EMERGENCY_LOCKOUT"
                risk_level = "EMERGENCY"
                recommended_action = (
                    "Emergency lockout active; perform maintenance inspection and recovery approval"
                )
                maint_req = True
            else:
                executed_action = "NO_OP_INACTIVE"
                control_action = executed_action
                maint_req = bool(decision["maintenance_required"])
            machine.update_state(
                failure_probability=failure_probability,
                risk_level=risk_level,
                control_action=control_action,
                maintenance_required=maint_req,
            )
            reason = (
                f"Machine is {machine.current_status.value}; automatic start is disabled "
                f"(risk={risk_level}, prob={failure_probability:.2f}%)."
            )
        elif risk_level == "EMERGENCY":
            self._critical_streak = 0
            self._normal_streak = 0
            reason = (
                f"Emergency failure probability {failure_probability:.2f}% >= 80.0%; "
                "immediate simulated shutdown and emergency lockout activated."
            )
            machine.stop(emergency=True, reason=reason)
            machine.update_state(
                failure_probability=failure_probability,
                risk_level="EMERGENCY",
                control_action="EMERGENCY_STOP",
                maintenance_required=True,
            )
            executed_action = "EMERGENCY_STOP"
            state_changed = previous_state != machine.current_status.value
        elif risk_level == "CRITICAL":
            self._normal_streak = 0
            self._critical_streak += 1
            self._warning_streak += 1
            if machine.current_status == MachineState.RUNNING:
                if self._critical_streak >= self.critical_confirm_ticks:
                    machine.reduce_speed(
                        speed_factor=self.slow_speed_factor, by_ai=True
                    )
                    self._slowdown_count += 1
                    if self._slowdown_count >= 2 and (
                        self._ticks_since_resume is None or self._ticks_since_resume < 10
                    ):
                        self._hold_slowed_for_maintenance = True
                    self._ticks_since_resume = None
                    executed_action = "REDUCE_SPEED"
                    state_changed = True
                    reason = (
                        f"Sustained critical risk ({self._critical_streak} ticks, "
                        f"prob={failure_probability:.2f}%); reduced speed to "
                        f"{int(self.slow_speed_factor * 100)}%."
                    )
                else:
                    executed_action = "CRITICAL_CONFIRMATION_PENDING"
                    reason = (
                        f"Critical risk ({failure_probability:.2f}%, "
                        f"{self._critical_streak}/{self.critical_confirm_ticks} ticks); "
                        "awaiting confirmation before speed reduction."
                    )
            else:
                executed_action = (
                    "HOLD_SLOWED_MAINTENANCE"
                    if self._hold_slowed_for_maintenance
                    else "MAINTAIN_SLOWED"
                )
                reason = (
                    f"Critical risk persists ({failure_probability:.2f}%); "
                    "maintaining SLOWED operating state."
                )
            machine.update_state(
                failure_probability=failure_probability,
                risk_level="CRITICAL",
                control_action=executed_action,
                maintenance_required=True,
            )
        elif risk_level == "WARNING":
            self._critical_streak = 0
            self._normal_streak = 0
            self._warning_streak += 1
            if machine.current_status == MachineState.SLOWED:
                if self._hold_slowed_for_maintenance:
                    executed_action = "HOLD_SLOWED_MAINTENANCE"
                    reason = (
                        f"Warning risk ({failure_probability:.2f}%) with persistent degradation; "
                        "holding protective SLOWED speed until maintenance."
                    )
                else:
                    executed_action = "MAINTAIN_SLOWED_WARNING"
                    reason = (
                        f"Warning risk ({failure_probability:.2f}%); holding SLOWED state "
                        "and recommending preventive maintenance."
                    )
            else:
                executed_action = "WARN_MAINTENANCE"
                reason = (
                    f"Warning risk ({failure_probability:.2f}%); continuing operation "
                    "with preventive maintenance recommendation."
                )
            machine.update_state(
                failure_probability=failure_probability,
                risk_level="WARNING",
                control_action=executed_action,
                maintenance_required=True,
            )
        else:
            # NORMAL (< 20%)
            self._critical_streak = 0
            persistent_degradation = (
                machine.tool_wear >= 190.0
                or getattr(machine, "mechanical_degradation", 0.0) >= 0.45
                or getattr(machine, "thermal_degradation", 0.0) >= 0.45
            )
            if machine.current_status == MachineState.SLOWED:
                if machine.ai_slowed:
                    if self._hold_slowed_for_maintenance or persistent_degradation:
                        self._hold_slowed_for_maintenance = True
                        self._normal_streak = 0
                        executed_action = "HOLD_SLOWED_MAINTENANCE"
                        recommended_action = (
                            "Hold reduced speed and schedule maintenance; underlying degradation remains active"
                        )
                        reason = (
                            f"Risk reduced at 50% speed ({failure_probability:.2f}%), but persistent wear/degradation "
                            "or repeated critical slowdowns prevent safe return to 100% speed until maintenance."
                        )
                        machine.update_state(
                            failure_probability=failure_probability,
                            risk_level="NORMAL",
                            control_action=executed_action,
                            maintenance_required=True,
                        )
                    else:
                        self._normal_streak += 1
                        if self._normal_streak >= self.recovery_confirm_ticks:
                            machine.start()
                            self._normal_streak = 0
                            self._ticks_since_resume = 0
                            executed_action = "RESUME_NORMAL_SPEED"
                            state_changed = True
                            reason = (
                                f"Sustained normal risk ({self.recovery_confirm_ticks} ticks, "
                                f"prob={failure_probability:.2f}%); resumed RUNNING state."
                            )
                            machine.update_state(
                                failure_probability=failure_probability,
                                risk_level="NORMAL",
                                control_action=executed_action,
                                maintenance_required=False,
                            )
                        else:
                            executed_action = "RECOVERY_CONFIRMATION_PENDING"
                            reason = (
                                f"Normal risk ({failure_probability:.2f}%, "
                                f"{self._normal_streak}/{self.recovery_confirm_ticks} ticks); "
                                "holding SLOWED until stability is confirmed."
                            )
                            machine.update_state(
                                failure_probability=failure_probability,
                                risk_level="NORMAL",
                                control_action=executed_action,
                                maintenance_required=True,
                            )
                else:
                    executed_action = "MAINTAIN_MANUAL_SLOWED"
                    reason = (
                        f"Normal risk ({failure_probability:.2f}%), preserving "
                        "operator-requested SLOWED state."
                    )
                    machine.update_state(
                        failure_probability=failure_probability,
                        risk_level="NORMAL",
                        control_action=executed_action,
                    )
            else:
                self._normal_streak = 0
                if self._ticks_since_resume is not None:
                    self._ticks_since_resume += 1
                    if self._ticks_since_resume >= 10:
                        # Sustained healthy operation proves earlier disturbance was temporary.
                        self._slowdown_count = 0
                        self._ticks_since_resume = None
                if persistent_degradation or self._warning_streak >= 3:
                    executed_action = "CONTINUE_NORMAL"
                    reason = (
                        f"Normal instantaneous risk ({failure_probability:.2f}%), retaining preventive "
                        "maintenance flag due to accumulated wear or repeated prior warnings."
                    )
                    machine.update_state(
                        failure_probability=failure_probability,
                        risk_level="NORMAL",
                        control_action=executed_action,
                        maintenance_required=True,
                    )
                else:
                    self._warning_streak = 0
                    executed_action = "CONTINUE_NORMAL"
                    reason = (
                        f"Normal risk ({failure_probability:.2f}% < 20.0%); "
                        "continuing normal operation."
                    )
                    machine.update_state(
                        failure_probability=failure_probability,
                        risk_level="NORMAL",
                        control_action=executed_action,
                        maintenance_required=False,
                    )

        return {
            "machine_id": machine.machine_id,
            "failure_probability": round(failure_probability, 2),
            "risk_level": risk_level,
            "previous_state": previous_state,
            "new_state": machine.current_status.value,
            "state_changed": state_changed,
            "recommended_action": recommended_action,
            "executed_action": executed_action,
            "reason": reason,
            "emergency_lockout": machine.emergency_lockout,
            "maintenance_required": machine.maintenance_required,
            "controller_notice": PROTOTYPE_SAFETY_NOTICE,
        }

    def _handle_invalid_prediction(
        self,
        *,
        machine: CNCMachine,
        previous_state: str,
        fault_reason: str,
    ) -> dict[str, Any]:
        from simulation.cnc_machine import MachineState

        self._critical_streak = 0
        self._normal_streak = 0
        self._prediction_fault_streak += 1

        recommended_action = (
            "Inspect AI prediction pipeline; do not assume machine is healthy"
        )
        state_changed = False

        if machine.current_status in (
            MachineState.IDLE,
            MachineState.STOPPED,
            MachineState.MAINTENANCE,
        ):
            executed_action = (
                "LOCKOUT_HELD" if machine.emergency_lockout else "NO_OP_INACTIVE"
            )
            machine.update_state(
                risk_level="UNKNOWN",
                control_action=(
                    "EMERGENCY_LOCKOUT" if machine.emergency_lockout else executed_action
                ),
                maintenance_required=True,
            )
            reason = (
                f"Prediction unavailable/invalid ({fault_reason}); machine remains "
                f"{machine.current_status.value} with maintenance flag retained."
            )
        elif (
            machine.current_status == MachineState.RUNNING
            and self._prediction_fault_streak >= self.prediction_failure_slow_ticks
        ):
            machine.reduce_speed(speed_factor=self.slow_speed_factor, by_ai=True)
            executed_action = "FAILSAFE_REDUCE_SPEED"
            state_changed = True
            machine.update_state(
                risk_level="UNKNOWN",
                control_action=executed_action,
                maintenance_required=True,
            )
            reason = (
                f"Consecutive prediction failures ({self._prediction_fault_streak}): "
                f"{fault_reason}; reduced speed conservatively."
            )
        else:
            executed_action = "PREDICTION_FAULT_HOLD"
            machine.update_state(
                risk_level="UNKNOWN",
                control_action=executed_action,
                maintenance_required=True,
            )
            reason = (
                f"Prediction unavailable/invalid ({fault_reason}); holding state "
                "conservatively without assuming healthy operation."
            )

        return {
            "machine_id": machine.machine_id,
            "failure_probability": None,
            "risk_level": "UNKNOWN",
            "previous_state": previous_state,
            "new_state": machine.current_status.value,
            "state_changed": state_changed,
            "recommended_action": recommended_action,
            "executed_action": executed_action,
            "reason": reason,
            "emergency_lockout": machine.emergency_lockout,
            "maintenance_required": machine.maintenance_required,
            "controller_notice": PROTOTYPE_SAFETY_NOTICE,
        }