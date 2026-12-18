"""Single-machine simulation loop orchestrating sensors, control, and async SHAP."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import inspect
import time
from typing import Any

from simulation.cnc_machine import CNCMachine
from simulation.sensor_generator import SensorGenerator, SimulationScenario
from src.control_system import ClosedLoopController

TickCallback = Callable[[dict[str, Any]], Awaitable[None] | None]
AIPipelineFn = Callable[[dict[str, Any]], dict[str, Any]]
PredictorFn = Callable[[dict[str, Any]], dict[str, Any]]
ExplainerFn = Callable[[dict[str, Any]], dict[str, Any]]

# Bounded thread pools prevent SHAP workloads from starving fast prediction or other machines.
_PREDICTION_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="cnc-pred")
_SHAP_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cnc-shap")


def _default_predict(readings: dict[str, Any]) -> dict[str, Any]:
    from src.prediction import predict_machine_failure

    return predict_machine_failure(readings)


def _default_explain(readings: dict[str, Any]) -> dict[str, Any]:
    from src.explainability import explain_prediction

    return explain_prediction(readings)


def _build_shap_reference(
    tick_count: int, explanation: dict[str, Any] | None
) -> dict[str, Any] | None:
    if not isinstance(explanation, dict):
        return None
    top = explanation.get("top_contributors") or []
    return {
        "tick_count": tick_count,
        "shap_probability": explanation.get("shap_probability"),
        "top_features": [
            {
                "feature": item.get("feature"),
                "shap_value": item.get("shap_value"),
                "direction": item.get("direction"),
                "impact_level": item.get("impact_level"),
            }
            for item in top[:3]
        ],
    }


class SingleMachineSimulationEngine:
    """Runs the time-stepped digital twin loop for a single CNCMachine."""

    def __init__(
        self,
        machine: CNCMachine,
        sensor_generator: SensorGenerator | None = None,
        scenario: SimulationScenario | str = SimulationScenario.NORMAL,
        tick_interval_seconds: float = 1.0,
        max_history: int = 500,
        on_tick: TickCallback | None = None,
        ai_enabled: bool = True,
        ai_pipeline_fn: AIPipelineFn | None = None,
        control_enabled: bool = True,
        controller: ClosedLoopController | None = None,
        predictor_fn: PredictorFn | None = None,
        explainer_fn: ExplainerFn | None = None,
        shap_enabled: bool = True,
    ) -> None:
        if tick_interval_seconds < 0:
            raise ValueError("tick_interval_seconds must be non-negative.")
        if max_history < 1:
            raise ValueError("max_history must be at least 1.")

        self.machine = machine
        self.sensor_generator = sensor_generator or SensorGenerator()
        self.scenario = (
            scenario
            if isinstance(scenario, SimulationScenario)
            else SimulationScenario(scenario)
        )
        self.tick_interval_seconds = float(tick_interval_seconds)
        self.max_history = max_history
        self.on_tick = on_tick
        self.ai_enabled = ai_enabled
        self.ai_pipeline_fn = ai_pipeline_fn
        self.control_enabled = control_enabled
        self.controller = controller or ClosedLoopController()
        self.predictor_fn: PredictorFn = predictor_fn or _default_predict
        self.explainer_fn: ExplainerFn = explainer_fn or _default_explain
        self.shap_enabled = shap_enabled

        if self.ai_enabled and self.ai_pipeline_fn is None:
            if predictor_fn is None:
                import src.prediction  # noqa: F401
            if self.shap_enabled and explainer_fn is None:
                from src.explainability import warm_up_explainer

                warm_up_explainer()

        self._running_loop = False
        self.history: list[dict[str, Any]] = []
        self.prediction_history: list[dict[str, Any]] = []
        self.control_history: list[dict[str, Any]] = []
        self._last_control_signature: tuple[Any, ...] | None = None
        self._control_event_seq = 0
        self.recovery_tick_baseline: int | None = None

        # Bounded per-machine async SHAP scheduling state (at most 1 running + 1 pending).
        self._shap_task: asyncio.Task[None] | None = None
        self._pending_shap_job: (
            tuple[int, dict[str, Any], dict[str, Any], dict[str, Any] | None] | None
        ) = None

    @property
    def is_loop_running(self) -> bool:
        """Return True while the async simulation loop is active."""
        return self._running_loop

    def set_scenario(self, scenario: SimulationScenario | str) -> None:
        """Change the active operating scenario for future ticks."""
        self.scenario = (
            scenario
            if isinstance(scenario, SimulationScenario)
            else SimulationScenario(scenario)
        )

    def mark_recovery_reset(self) -> None:
        """Clear pending SHAP work, controller hysteresis, and mark post-recovery tick baseline."""
        self.recovery_tick_baseline = self.machine.tick_count
        self._pending_shap_job = None
        self._last_control_signature = None
        self.controller.reset()

    def _run_prediction_safe(
        self, readings: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str | None, float]:
        pred_ts = time.monotonic()
        try:
            result = self.predictor_fn(readings)
            if not isinstance(result, dict):
                raise TypeError("predictor_fn must return a dictionary.")
            return result, None, pred_ts
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}", pred_ts

    def _run_explanation_safe(
        self, readings: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str | None]:
        try:
            result = self.explainer_fn(readings)
            if not isinstance(result, dict):
                raise TypeError("explainer_fn must return a dictionary.")
            return result, None
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"

    def _evaluate_ai_safe(self, readings: dict[str, Any]) -> dict[str, Any]:
        """Execute combined custom ai_pipeline_fn safely."""
        assert self.ai_pipeline_fn is not None
        try:
            result = self.ai_pipeline_fn(readings)
            if not isinstance(result, dict):
                raise TypeError("ai_pipeline_fn must return a dictionary.")
            return result
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            return {
                "input": dict(readings),
                "prediction": None,
                "explanation": None,
                "prediction_error": err,
                "explanation_error": err,
            }

    def _append_prediction_record(
        self,
        readings: dict[str, Any],
        ai_result: dict[str, Any],
        shap_status: str,
    ) -> dict[str, Any]:
        record = {
            "machine_id": self.machine.machine_id,
            "tick_count": self.machine.tick_count,
            "machine_status": self.machine.current_status.value,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "readings": dict(readings),
            "prediction": ai_result.get("prediction"),
            "explanation": ai_result.get("explanation"),
            "prediction_error": ai_result.get("prediction_error"),
            "explanation_error": ai_result.get("explanation_error"),
            "shap_status": shap_status,
        }
        self.prediction_history.append(record)
        if len(self.prediction_history) > self.max_history:
            self.prediction_history.pop(0)
        return record

    def _append_control_event(
        self,
        decision: dict[str, Any],
        *,
        shap_status: str,
        shap_reference: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        signature = (
            decision.get("risk_level"),
            decision.get("previous_state"),
            decision.get("new_state"),
            decision.get("recommended_action"),
            decision.get("executed_action"),
            bool(decision.get("emergency_lockout")),
        )
        if not force and signature == self._last_control_signature:
            return None

        self._last_control_signature = signature
        self._control_event_seq += 1
        event = {
            "event_id": f"{self.machine.machine_id}-evt-{self._control_event_seq}",
            "machine_id": self.machine.machine_id,
            "tick_count": self.machine.tick_count,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "failure_probability": decision.get("failure_probability"),
            "risk_level": decision.get("risk_level"),
            "previous_state": decision.get("previous_state"),
            "new_state": decision.get("new_state"),
            "recommended_action": decision.get("recommended_action"),
            "executed_action": decision.get("executed_action"),
            "reason": decision.get("reason"),
            "shap_status": shap_status,
            "shap_reference": shap_reference,
            "emergency_lockout": bool(decision.get("emergency_lockout")),
        }
        self.control_history.append(event)
        if len(self.control_history) > self.max_history:
            self.control_history.pop(0)
        return event

    def record_manual_control_event(
        self,
        *,
        previous_state: str,
        new_state: str,
        executed_action: str,
        recommended_action: str,
        reason: str,
    ) -> dict[str, Any]:
        """Record a manual operator or maintenance lifecycle transition event."""
        if self.machine.latest_explanation is not None:
            shap_status = "available"
            shap_ref = _build_shap_reference(
                self.machine.tick_count, self.machine.latest_explanation
            )
        elif self.machine.last_explanation_error is not None:
            shap_status = "error"
            shap_ref = None
        else:
            shap_status = "disabled" if not (self.ai_enabled and self.shap_enabled) else "unavailable"
            shap_ref = None

        decision = {
            "failure_probability": self.machine.current_failure_probability,
            "risk_level": self.machine.current_risk_level,
            "previous_state": previous_state,
            "new_state": new_state,
            "recommended_action": recommended_action,
            "executed_action": executed_action,
            "reason": reason,
            "emergency_lockout": self.machine.emergency_lockout,
        }
        event = self._append_control_event(
            decision,
            shap_status=shap_status,
            shap_reference=shap_ref,
            force=True,
        )
        assert event is not None
        return event

    def _record_snapshot(
        self,
        readings: dict[str, Any],
        ai_result: dict[str, Any] | None = None,
        control_decision: dict[str, Any] | None = None,
        control_event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        snapshot = {
            "status": self.machine.get_status(),
            "readings": readings,
            "scenario": self.scenario.value,
            "ai_result": ai_result,
            "control_decision": control_decision,
            "control_event": control_event,
        }
        self.history.append(snapshot)
        if len(self.history) > self.max_history:
            self.history.pop(0)
        return snapshot

    def _apply_control_if_enabled(
        self,
        *,
        prediction_result: dict[str, Any] | None,
        prediction_error: str | None,
        prediction_timestamp: float | None,
        shap_status: str,
        explanation: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if not self.control_enabled:
            return None, None

        decision = self.controller.evaluate_and_apply(
            self.machine,
            prediction_result,
            prediction_error=prediction_error,
            prediction_tick=self.machine.tick_count,
            current_tick=self.machine.tick_count,
            prediction_timestamp=prediction_timestamp,
        )
        shap_ref = (
            _build_shap_reference(self.machine.tick_count, explanation)
            if explanation is not None
            else None
        )
        event = self._append_control_event(
            decision,
            shap_status=shap_status,
            shap_reference=shap_ref,
        )
        return decision, event

    def _apply_shap_result(
        self,
        *,
        tick_count: int,
        explanation: dict[str, Any] | None,
        explanation_error: str | None,
        pred_record: dict[str, Any],
        control_event: dict[str, Any] | None,
    ) -> None:
        if explanation is not None:
            self.machine.latest_explanation = dict(explanation)
            self.machine.last_explanation_error = None
            shap_status = "available"
            shap_ref = _build_shap_reference(tick_count, explanation)
        else:
            self.machine.last_explanation_error = explanation_error
            shap_status = "error"
            shap_ref = None

        pred_record["explanation"] = dict(explanation) if explanation is not None else None
        pred_record["explanation_error"] = explanation_error
        pred_record["shap_status"] = shap_status

        if control_event is not None:
            control_event["shap_status"] = shap_status
            control_event["shap_reference"] = shap_ref

    async def _shap_worker_loop(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while self._pending_shap_job is not None:
                tick_count, readings, pred_record, control_event = self._pending_shap_job
                self._pending_shap_job = None
                explanation, explanation_error = await loop.run_in_executor(
                    _SHAP_EXECUTOR,
                    self._run_explanation_safe,
                    readings,
                )
                self._apply_shap_result(
                    tick_count=tick_count,
                    explanation=explanation,
                    explanation_error=explanation_error,
                    pred_record=pred_record,
                    control_event=control_event,
                )
        except asyncio.CancelledError:
            self._pending_shap_job = None
            raise

    def _schedule_async_shap(
        self,
        *,
        tick_count: int,
        readings: dict[str, Any],
        pred_record: dict[str, Any],
        control_event: dict[str, Any] | None,
    ) -> None:
        # Coalesce pending SHAP requests so at most 1 task runs and 1 job waits per machine.
        self._pending_shap_job = (tick_count, dict(readings), pred_record, control_event)
        if self._shap_task is None or self._shap_task.done():
            self._shap_task = asyncio.create_task(
                self._shap_worker_loop(),
                name=f"shap-{self.machine.machine_id}",
            )

    async def cleanup_async(self, wait_timeout: float = 0.25) -> None:
        """Wait briefly for active SHAP work, then cancel any lingering SHAP task cleanly."""
        task = self._shap_task
        if task is None:
            self._pending_shap_job = None
            return
        if not task.done():
            if wait_timeout > 0:
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=wait_timeout)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
            if not task.done():
                self._pending_shap_job = None
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        else:
            await asyncio.gather(task, return_exceptions=True)
        self._pending_shap_job = None

    def step(self) -> dict[str, Any]:
        """Advance the single machine simulation by one synchronous tick."""
        readings = self.sensor_generator.step(
            self.machine,
            scenario=self.scenario,
            tick_interval_seconds=self.tick_interval_seconds,
        )
        ai_result: dict[str, Any] | None = None
        control_decision: dict[str, Any] | None = None
        control_event: dict[str, Any] | None = None

        if self.ai_enabled:
            if self.ai_pipeline_fn is not None:
                ai_result = self._evaluate_ai_safe(readings)
                self.machine.update_ai_result(ai_result)
                shap_status = (
                    "available"
                    if ai_result.get("explanation") is not None
                    else ("error" if ai_result.get("explanation_error") else "disabled")
                )
                self._append_prediction_record(readings, ai_result, shap_status=shap_status)
                control_decision, control_event = self._apply_control_if_enabled(
                    prediction_result=ai_result.get("prediction"),
                    prediction_error=ai_result.get("prediction_error"),
                    prediction_timestamp=time.monotonic(),
                    shap_status=shap_status,
                    explanation=ai_result.get("explanation"),
                )
            else:
                pred_res, pred_err, pred_ts = self._run_prediction_safe(readings)
                ai_result = {
                    "input": dict(readings),
                    "prediction": pred_res,
                    "explanation": None,
                    "prediction_error": pred_err,
                    "explanation_error": None,
                }
                self.machine.update_ai_result(
                    ai_result, preserve_existing_explanation_when_pending=self.shap_enabled
                )
                initial_shap_status = "pending" if self.shap_enabled else "disabled"
                pred_record = self._append_prediction_record(
                    readings, ai_result, shap_status=initial_shap_status
                )
                # Execute closed-loop control BEFORE running SHAP so SHAP never delays control.
                control_decision, control_event = self._apply_control_if_enabled(
                    prediction_result=pred_res,
                    prediction_error=pred_err,
                    prediction_timestamp=pred_ts,
                    shap_status=initial_shap_status,
                )
                if self.shap_enabled:
                    expl, expl_err = self._run_explanation_safe(readings)
                    ai_result["explanation"] = expl
                    ai_result["explanation_error"] = expl_err
                    self._apply_shap_result(
                        tick_count=self.machine.tick_count,
                        explanation=expl,
                        explanation_error=expl_err,
                        pred_record=pred_record,
                        control_event=control_event,
                    )

        snapshot = self._record_snapshot(
            readings,
            ai_result=ai_result,
            control_decision=control_decision,
            control_event=control_event,
        )
        if self.on_tick is not None:
            result = self.on_tick(snapshot)
            if inspect.isawaitable(result):
                raise RuntimeError(
                    "Async on_tick callback used with synchronous step(); use step_async() or run()."
                )
        return snapshot

    async def step_async(self) -> dict[str, Any]:
        """Advance one asynchronous tick; fast prediction + control never wait on SHAP."""
        readings = self.sensor_generator.step(
            self.machine,
            scenario=self.scenario,
            tick_interval_seconds=self.tick_interval_seconds,
        )
        ai_result: dict[str, Any] | None = None
        control_decision: dict[str, Any] | None = None
        control_event: dict[str, Any] | None = None
        loop = asyncio.get_running_loop()

        if self.ai_enabled:
            if self.ai_pipeline_fn is not None:
                ai_result = await loop.run_in_executor(
                    _SHAP_EXECUTOR, self._evaluate_ai_safe, readings
                )
                self.machine.update_ai_result(ai_result)
                shap_status = (
                    "available"
                    if ai_result.get("explanation") is not None
                    else ("error" if ai_result.get("explanation_error") else "disabled")
                )
                self._append_prediction_record(readings, ai_result, shap_status=shap_status)
                control_decision, control_event = self._apply_control_if_enabled(
                    prediction_result=ai_result.get("prediction"),
                    prediction_error=ai_result.get("prediction_error"),
                    prediction_timestamp=time.monotonic(),
                    shap_status=shap_status,
                    explanation=ai_result.get("explanation"),
                )
            else:
                pred_res, pred_err, pred_ts = await loop.run_in_executor(
                    _PREDICTION_EXECUTOR, self._run_prediction_safe, readings
                )
                ai_result = {
                    "input": dict(readings),
                    "prediction": pred_res,
                    "explanation": None,
                    "prediction_error": pred_err,
                    "explanation_error": None,
                }
                self.machine.update_ai_result(
                    ai_result, preserve_existing_explanation_when_pending=self.shap_enabled
                )
                initial_shap_status = "pending" if self.shap_enabled else "disabled"
                pred_record = self._append_prediction_record(
                    readings, ai_result, shap_status=initial_shap_status
                )
                control_decision, control_event = self._apply_control_if_enabled(
                    prediction_result=pred_res,
                    prediction_error=pred_err,
                    prediction_timestamp=pred_ts,
                    shap_status=initial_shap_status,
                )
                if self.shap_enabled:
                    self._schedule_async_shap(
                        tick_count=self.machine.tick_count,
                        readings=readings,
                        pred_record=pred_record,
                        control_event=control_event,
                    )

        snapshot = self._record_snapshot(
            readings,
            ai_result=ai_result,
            control_decision=control_decision,
            control_event=control_event,
        )
        if self.on_tick is not None:
            result = self.on_tick(snapshot)
            if inspect.isawaitable(result):
                await result
        return snapshot

    async def run(self, max_ticks: int | None = None) -> list[dict[str, Any]]:
        """Continuously advance ticks asynchronously until stopped or max_ticks is reached."""
        if max_ticks is not None and max_ticks < 0:
            raise ValueError("max_ticks must be non-negative.")

        self._running_loop = True
        ticks_executed = 0
        try:
            while self._running_loop:
                if max_ticks is not None and ticks_executed >= max_ticks:
                    break
                await self.step_async()
                ticks_executed += 1
                if not self._running_loop:
                    break
                if max_ticks is not None and ticks_executed >= max_ticks:
                    break
                await asyncio.sleep(self.tick_interval_seconds)
        finally:
            self._running_loop = False
            await self.cleanup_async()

        return list(self.history[-ticks_executed:]) if ticks_executed > 0 else []

    def stop_engine(self) -> None:
        """Signal the async simulation loop to terminate after the current tick."""
        self._running_loop = False


SimulationEngine = SingleMachineSimulationEngine
