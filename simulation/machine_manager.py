"""Central multi-machine manager for independent concurrent CNC simulations."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any
import zlib

import numpy as np

from simulation.cnc_machine import CNCMachine, MachineState
from simulation.sensor_generator import SensorGenerator, SimulationScenario, pick_degradation_profile
from simulation.simulation_engine import (
    AIPipelineFn,
    ExplainerFn,
    PredictorFn,
    SingleMachineSimulationEngine,
    TickCallback,
)
from src.control_system import ClosedLoopController

logger = logging.getLogger(__name__)


class MachineNotFoundError(LookupError):
    """Raised when an operation references an unregistered machine_id."""


class DuplicateMachineError(ValueError):
    """Raised when attempting to register a machine_id that already exists."""


@dataclass
class _ManagedMachine:
    """Internal per-machine container holding isolated state, engine, lock, and task."""

    machine: CNCMachine
    sensor_generator: SensorGenerator
    engine: SingleMachineSimulationEngine
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task[list[dict[str, Any]]] | None = None
    last_error: str | None = None
    auto_rotate_profile: bool = True


class MachineManager:
    """Coordinates multiple independent virtual CNC machine simulations."""

    def __init__(self) -> None:
        self._machines: dict[str, _ManagedMachine] = {}

    @staticmethod
    def _validate_machine_id(machine_id: str) -> str:
        if not isinstance(machine_id, str) or not machine_id.strip():
            raise ValueError("machine_id must be a non-empty string.")
        return machine_id.strip()

    def _get_entry(self, machine_id: str) -> _ManagedMachine:
        clean_id = self._validate_machine_id(machine_id)
        entry = self._machines.get(clean_id)
        if entry is None:
            raise MachineNotFoundError(f"Machine '{clean_id}' is not registered.")
        return entry

    def register_machine(
        self,
        machine_id: str,
        machine_name: str,
        machine_type: str = "M",
        scenario: SimulationScenario | str = SimulationScenario.NORMAL,
        seed: int | None = 42,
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
        critical_confirm_ticks: int = 2,
        recovery_confirm_ticks: int = 3,
        degradation_profile: str = "auto",
        degradation_rate_multiplier: float = 1.0,
    ) -> dict[str, Any]:
        """Register a new independent virtual CNC machine with its own generator and engine."""
        clean_id = self._validate_machine_id(machine_id)
        if clean_id in self._machines:
            raise DuplicateMachineError(f"Machine '{clean_id}' is already registered.")

        id_mix = zlib.crc32(clean_id.encode("utf-8"))
        effective_seed = id_mix if seed is None else int(seed)
        sensor_generator = SensorGenerator(seed=effective_seed)
        clean_prof = (degradation_profile or "auto").strip().lower()
        auto_rotate = clean_prof == "auto"
        profile_seed = (
            id_mix
            if seed is None
            else ((int(seed) * 2654435761) ^ id_mix) & 0xFFFFFFFF
        )
        profile_rng = np.random.default_rng(profile_seed)
        resolved_profile = (
            pick_degradation_profile(profile_rng)
            if auto_rotate
            else clean_prof
        )

        machine = CNCMachine(
            machine_id=clean_id,
            machine_name=machine_name,
            machine_type=machine_type,
            degradation_profile=resolved_profile,
            degradation_rate_multiplier=degradation_rate_multiplier,
        )
        active_controller = controller or ClosedLoopController(
            critical_confirm_ticks=critical_confirm_ticks,
            recovery_confirm_ticks=recovery_confirm_ticks,
        )
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=sensor_generator,
            scenario=scenario,
            tick_interval_seconds=tick_interval_seconds,
            max_history=max_history,
            on_tick=on_tick,
            ai_enabled=ai_enabled,
            ai_pipeline_fn=ai_pipeline_fn,
            control_enabled=control_enabled,
            controller=active_controller,
            predictor_fn=predictor_fn,
            explainer_fn=explainer_fn,
            shap_enabled=shap_enabled,
        )
        self._machines[clean_id] = _ManagedMachine(
            machine=machine,
            sensor_generator=sensor_generator,
            engine=engine,
            auto_rotate_profile=auto_rotate,
        )
        return machine.get_status()

    def get_machine(self, machine_id: str) -> CNCMachine:
        """Return the CNCMachine instance for the given machine_id."""
        return self._get_entry(machine_id).machine

    def get_machine_status(self, machine_id: str) -> dict[str, Any]:
        """Return the current status snapshot for one registered machine."""
        entry = self._get_entry(machine_id)
        return self._build_status_unlocked(entry)

    def get_all_machines_status(self) -> list[dict[str, Any]]:
        """Return status snapshots for all registered machines."""
        return [
            self.get_machine_status(machine_id)
            for machine_id in self._machines
        ]

    def list_machine_ids(self) -> list[str]:
        """Return all registered machine IDs."""
        return list(self._machines.keys())

    def is_task_running(self, machine_id: str) -> bool:
        """Return True if the machine has an active, unfinished asyncio simulation task."""
        entry = self._get_entry(machine_id)
        return entry.task is not None and not entry.task.done()

    async def _run_machine_loop(
        self,
        machine_id: str,
        entry: _ManagedMachine,
        max_ticks: int | None = None,
    ) -> list[dict[str, Any]]:
        """Run one machine's async tick loop with per-machine locking and error isolation."""
        if max_ticks is not None and max_ticks < 0:
            raise ValueError("max_ticks must be non-negative.")

        entry.engine._running_loop = True
        entry.last_error = None
        ticks_executed = 0
        try:
            while entry.engine._running_loop:
                if max_ticks is not None and ticks_executed >= max_ticks:
                    break
                try:
                    async with entry.lock:
                        await entry.engine.step_async()
                    entry.last_error = None
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    entry.last_error = f"{type(exc).__name__}: {exc}"
                    logger.exception(
                        "Simulation error on machine '%s'; stopping only this machine's loop.",
                        machine_id,
                    )
                    break

                ticks_executed += 1
                if not entry.engine._running_loop:
                    break
                if max_ticks is not None and ticks_executed >= max_ticks:
                    break
                await asyncio.sleep(entry.engine.tick_interval_seconds)
        except asyncio.CancelledError:
            pass
        finally:
            entry.engine._running_loop = False

        return (
            list(entry.engine.history[-ticks_executed:])
            if ticks_executed > 0
            else []
        )

    async def start_machine(
        self,
        machine_id: str,
        session_id: str | None = None,
        max_ticks: int | None = None,
    ) -> dict[str, Any]:
        """Start (or resume) a machine and ensure exactly one async simulation task runs."""
        entry = self._get_entry(machine_id)
        async with entry.lock:
            task_active = entry.task is not None and not entry.task.done()

            # Prevent duplicate tasks while still enforcing lockout/invalid-state rules.
            if entry.machine.current_status == MachineState.RUNNING:
                if not task_active:
                    entry.task = asyncio.create_task(
                        self._run_machine_loop(entry.machine.machine_id, entry, max_ticks=max_ticks),
                        name=f"sim-{entry.machine.machine_id}",
                    )
                return self._build_status_unlocked(entry)

            previous_state = entry.machine.current_status.value
            entry.machine.start(session_id=session_id)
            entry.engine.record_manual_control_event(
                previous_state=previous_state,
                new_state=entry.machine.current_status.value,
                executed_action="START",
                recommended_action="Start machine operation",
                reason=f"Operator started machine (session_id={session_id})",
            )
            if not task_active:
                entry.task = asyncio.create_task(
                    self._run_machine_loop(entry.machine.machine_id, entry, max_ticks=max_ticks),
                    name=f"sim-{entry.machine.machine_id}",
                )
            return self._build_status_unlocked(entry)

    async def stop_machine(
        self,
        machine_id: str,
        emergency: bool = False,
        reason: str | None = None,
        stop_task: bool = False,
    ) -> dict[str, Any]:
        """Stop a single machine without affecting any other machine."""
        entry = self._get_entry(machine_id)
        task_to_await: asyncio.Task[list[dict[str, Any]]] | None = None

        async with entry.lock:
            if entry.machine.current_status != MachineState.STOPPED or not stop_task:
                previous_state = entry.machine.current_status.value
                entry.machine.stop(emergency=emergency, reason=reason)
                entry.engine.controller.reset()
                entry.engine.record_manual_control_event(
                    previous_state=previous_state,
                    new_state=entry.machine.current_status.value,
                    executed_action="EMERGENCY_STOP" if emergency else "STOP",
                    recommended_action=(
                        "Emergency machine shutdown" if emergency else "Stop machine"
                    ),
                    reason=reason or ("Manual emergency stop" if emergency else "Manual stop"),
                )
            if stop_task and entry.task is not None and not entry.task.done():
                entry.engine.stop_engine()
                entry.task.cancel()
                task_to_await = entry.task

        if task_to_await is not None:
            await asyncio.gather(task_to_await, return_exceptions=True)
        if stop_task:
            await entry.engine.cleanup_async(wait_timeout=0.0 if emergency else 0.15)

        return self.get_machine_status(machine_id)

    async def stop_simulation_task(self, machine_id: str) -> dict[str, Any]:
        """Stop only the background asyncio task for a specific machine."""
        entry = self._get_entry(machine_id)
        task_to_await: asyncio.Task[list[dict[str, Any]]] | None = None

        async with entry.lock:
            if entry.task is not None and not entry.task.done():
                entry.engine.stop_engine()
                entry.task.cancel()
                task_to_await = entry.task

        if task_to_await is not None:
            await asyncio.gather(task_to_await, return_exceptions=True)
        await entry.engine.cleanup_async()

        return self.get_machine_status(machine_id)

    async def reduce_machine_speed(
        self,
        machine_id: str,
        speed_factor: float = 0.5,
    ) -> dict[str, Any]:
        """Put a single running machine into SLOWED state."""
        entry = self._get_entry(machine_id)
        async with entry.lock:
            previous_state = entry.machine.current_status.value
            entry.machine.reduce_speed(speed_factor=speed_factor, by_ai=False)
            entry.engine.record_manual_control_event(
                previous_state=previous_state,
                new_state=entry.machine.current_status.value,
                executed_action="MANUAL_REDUCE_SPEED",
                recommended_action=f"Operator speed reduction to {int(speed_factor * 100)}%",
                reason=f"Operator reduced speed factor to {speed_factor}",
            )
            return self._build_status_unlocked(entry)

    async def enter_maintenance(self, machine_id: str) -> dict[str, Any]:
        """Stop active background loop and transition an IDLE or STOPPED machine into MAINTENANCE."""
        entry = self._get_entry(machine_id)
        task_to_await: asyncio.Task[list[dict[str, Any]]] | None = None
        async with entry.lock:
            previous_state = entry.machine.current_status.value
            entry.machine.enter_maintenance()
            if entry.task is not None and not entry.task.done():
                entry.engine.stop_engine()
                entry.task.cancel()
                task_to_await = entry.task
            entry.engine.record_manual_control_event(
                previous_state=previous_state,
                new_state=entry.machine.current_status.value,
                executed_action="ENTER_MAINTENANCE",
                recommended_action="Perform machine inspection and maintenance",
                reason="Machine placed into MAINTENANCE mode",
            )

        if task_to_await is not None:
            await asyncio.gather(task_to_await, return_exceptions=True)
        await entry.engine.cleanup_async(wait_timeout=0.0)
        return self.get_machine_status(machine_id)

    async def approve_recovery(
        self,
        machine_id: str,
        notes: str | None = None,
        reset_tool_wear: bool = False,
        authorized_by: str | None = None,
        resolve_fault_scenario: bool = True,
        repair_mechanical: bool = False,
        repair_cooling: bool = False,
        resolve_degradation: bool = True,
        cool_temperatures: bool | None = None,
        rotate_profile_on_full_recovery: bool = True,
    ) -> dict[str, Any]:
        """Clear emergency lockout/maintenance, apply targeted repairs, and return to IDLE."""
        entry = self._get_entry(machine_id)
        task_to_await: asyncio.Task[list[dict[str, Any]]] | None = None
        async with entry.lock:
            if entry.task is not None and not entry.task.done():
                entry.engine.stop_engine()
                entry.task.cancel()
                task_to_await = entry.task

        if task_to_await is not None:
            await asyncio.gather(task_to_await, return_exceptions=True)
        await entry.engine.cleanup_async(wait_timeout=0.0)

        async with entry.lock:
            previous_state = entry.machine.current_status.value
            previous_scenario = entry.engine.scenario.value
            previous_profile = entry.machine.degradation_profile
            next_profile = (
                pick_degradation_profile(entry.sensor_generator._rng, exclude=previous_profile)
                if (
                    entry.auto_rotate_profile
                    and rotate_profile_on_full_recovery
                    and (resolve_degradation or repair_mechanical or repair_cooling)
                )
                else None
            )
            entry.machine.approve_recovery(
                notes=notes,
                reset_tool_wear=reset_tool_wear,
                authorized_by=authorized_by,
                resolve_fault_conditions=resolve_degradation,
                repair_mechanical=repair_mechanical,
                repair_cooling=repair_cooling,
                cool_temperatures=cool_temperatures,
                next_degradation_profile=next_profile,
            )
            scenario_reset = False
            if resolve_fault_scenario and entry.engine.scenario != SimulationScenario.NORMAL:
                entry.engine.set_scenario(SimulationScenario.NORMAL)
                scenario_reset = True
            entry.engine.mark_recovery_reset()

            reason_parts = [notes or "Authorized recovery approved"]
            if scenario_reset:
                reason_parts.append(f"fault scenario '{previous_scenario}' reset to 'normal'")
            if reset_tool_wear:
                reason_parts.append("tool wear reset to 0.0 min")
            if resolve_degradation or repair_mechanical:
                reason_parts.append("mechanical degradation repaired")
            if resolve_degradation or repair_cooling:
                reason_parts.append("cooling system restored")
            entry.engine.record_manual_control_event(
                previous_state=previous_state,
                new_state=entry.machine.current_status.value,
                executed_action="RECOVERY_APPROVED",
                recommended_action="Return machine to IDLE after maintenance",
                reason="; ".join(reason_parts),
            )
            return self._build_status_unlocked(entry)

    async def set_degradation_rate(self, machine_id: str, rate: float) -> dict[str, Any]:
        """Update synthetic degradation acceleration multiplier for demonstration speed."""
        if not (0.2 <= float(rate) <= 20.0):
            raise ValueError("degradation_rate_multiplier must be between 0.2 and 20.0.")
        entry = self._get_entry(machine_id)
        async with entry.lock:
            entry.machine.degradation_rate_multiplier = round(float(rate), 2)
            return self._build_status_unlocked(entry)

    async def set_scenario(
        self,
        machine_id: str,
        scenario: SimulationScenario | str,
    ) -> dict[str, Any]:
        """Update the simulation scenario for one machine only."""
        entry = self._get_entry(machine_id)
        async with entry.lock:
            entry.engine.set_scenario(scenario)
            return self._build_status_unlocked(entry)

    async def step_machine(self, machine_id: str) -> dict[str, Any]:
        """Manually advance a single machine by one tick under its lock."""
        entry = self._get_entry(machine_id)
        async with entry.lock:
            return await entry.engine.step_async()

    async def remove_machine(self, machine_id: str) -> dict[str, Any]:
        """Stop a machine's simulation task (if running) and unregister it."""
        entry = self._get_entry(machine_id)
        task_to_await: asyncio.Task[list[dict[str, Any]]] | None = None

        async with entry.lock:
            if entry.task is not None and not entry.task.done():
                entry.engine.stop_engine()
                entry.task.cancel()
                task_to_await = entry.task
            removed_status = self._build_status_unlocked(entry)
            del self._machines[entry.machine.machine_id]

        if task_to_await is not None:
            await asyncio.gather(task_to_await, return_exceptions=True)
        await entry.engine.cleanup_async(wait_timeout=0.0)

        return removed_status

    async def shutdown(self) -> None:
        """Stop all running machine simulation tasks and clean up SHAP tasks."""
        entries = list(self._machines.values())
        tasks: list[asyncio.Task[list[dict[str, Any]]]] = []
        for entry in entries:
            async with entry.lock:
                if entry.task is not None and not entry.task.done():
                    entry.engine.stop_engine()
                    entry.task.cancel()
                    tasks.append(entry.task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if entries:
            await asyncio.gather(
                *(entry.engine.cleanup_async(wait_timeout=0.25) for entry in entries),
                return_exceptions=True,
            )

    def get_history(self, machine_id: str) -> list[dict[str, Any]]:
        """Return recorded tick snapshots for a single machine."""
        entry = self._get_entry(machine_id)
        return list(entry.engine.history)

    def get_prediction_history(self, machine_id: str) -> list[dict[str, Any]]:
        """Return isolated AI prediction and SHAP history for a single machine."""
        entry = self._get_entry(machine_id)
        return list(entry.engine.prediction_history)

    def get_control_history(self, machine_id: str) -> list[dict[str, Any]]:
        """Return isolated closed-loop control event history for a single machine."""
        entry = self._get_entry(machine_id)
        return list(entry.engine.control_history)

    def get_latest_prediction(self, machine_id: str) -> dict[str, Any]:
        """Return the most recent prediction and SHAP explanation for a single machine."""
        entry = self._get_entry(machine_id)
        return {
            "machine_id": entry.machine.machine_id,
            "tick_count": entry.machine.tick_count,
            "failure_probability": entry.machine.current_failure_probability,
            "prediction": (
                dict(entry.machine.latest_prediction)
                if entry.machine.latest_prediction
                else None
            ),
            "explanation": (
                dict(entry.machine.latest_explanation)
                if entry.machine.latest_explanation
                else None
            ),
            "prediction_error": entry.machine.last_prediction_error,
            "explanation_error": entry.machine.last_explanation_error,
        }

    @staticmethod
    def _build_status_unlocked(entry: _ManagedMachine) -> dict[str, Any]:
        status = entry.machine.get_status()
        status["scenario"] = entry.engine.scenario.value
        status["task_running"] = entry.task is not None and not entry.task.done()
        status["last_error"] = entry.last_error
        status["control_enabled"] = entry.engine.control_enabled
        status["control_history_count"] = len(entry.engine.control_history)
        status["latest_control_event"] = (
            dict(entry.engine.control_history[-1])
            if entry.engine.control_history
            else None
        )
        return status
