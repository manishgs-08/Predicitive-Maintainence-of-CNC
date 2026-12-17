"""Time-dependent sensor generator calibrated to the AI4I 2020 dataset."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import numpy as np

from simulation.cnc_machine import CNCMachine, MachineState


class SimulationScenario(str, Enum):
    """Operating stress scenarios for virtual CNC sensor generation."""

    NORMAL = "normal"
    INCREASING_TOOL_WEAR = "increasing_tool_wear"
    HIGH_TORQUE = "high_torque"
    TEMPERATURE_STRESS = "temperature_stress"
    COMBINED_STRESS = "combined_stress"


# Empirical bounds & summary statistics observed in data/raw/ai4i2020.csv (10,000 rows).
AI4I_CALIBRATION: dict[str, dict[str, float]] = {
    "Air temperature [K]": {
        "min": 295.3,
        "p05": 297.1,
        "mean": 300.0,
        "std": 2.0,
        "p95": 303.5,
        "max": 304.5,
    },
    "Process temperature [K]": {
        "min": 305.7,
        "p05": 307.7,
        "mean": 310.01,
        "std": 1.48,
        "p95": 312.5,
        "max": 313.8,
    },
    "Rotational speed [rpm]": {
        "min": 1168.0,
        "p05": 1332.0,
        "mean": 1538.78,
        "std": 179.28,
        "p95": 1868.05,
        "max": 2886.0,
    },
    "Torque [Nm]": {
        "min": 3.8,
        "p05": 23.5,
        "mean": 39.99,
        "std": 9.97,
        "p95": 56.1,
        "max": 76.6,
    },
    "Tool wear [min]": {
        "min": 0.0,
        "p05": 9.95,
        "mean": 107.95,
        "std": 63.65,
        "p95": 206.05,
        "max": 253.0,
    },
}


@dataclass(frozen=True)
class _ScenarioTargets:
    ambient_air_temp: float
    process_delta_temp: float
    target_torque: float
    base_speed: float
    wear_rate_per_tick: float


_SCENARIO_CONFIGS: dict[SimulationScenario, _ScenarioTargets] = {
    SimulationScenario.NORMAL: _ScenarioTargets(
        ambient_air_temp=300.0,
        process_delta_temp=10.0,
        target_torque=40.0,
        base_speed=1538.0,
        wear_rate_per_tick=0.8,
    ),
    SimulationScenario.INCREASING_TOOL_WEAR: _ScenarioTargets(
        ambient_air_temp=300.3,
        process_delta_temp=10.2,
        target_torque=43.0,
        base_speed=1510.0,
        wear_rate_per_tick=3.5,
    ),
    SimulationScenario.HIGH_TORQUE: _ScenarioTargets(
        ambient_air_temp=300.5,
        process_delta_temp=10.6,
        target_torque=62.0,
        base_speed=1538.0,
        wear_rate_per_tick=1.5,
    ),
    SimulationScenario.TEMPERATURE_STRESS: _ScenarioTargets(
        ambient_air_temp=303.2,
        process_delta_temp=9.2,
        target_torque=42.0,
        base_speed=1510.0,
        wear_rate_per_tick=1.1,
    ),
    SimulationScenario.COMBINED_STRESS: _ScenarioTargets(
        ambient_air_temp=303.4,
        process_delta_temp=9.5,
        target_torque=64.0,
        base_speed=1538.0,
        wear_rate_per_tick=3.8,
    ),
}

# Dataset Type ("L", "M", "H") influences tool wear progression modestly.
_TYPE_WEAR_MULTIPLIER: dict[str, float] = {
    "H": 0.90,
    "M": 1.00,
    "L": 1.10,
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class SensorGenerator:
    """Generates time-correlated sensor readings for a CNCMachine."""

    def __init__(self, seed: int | None = 42) -> None:
        self.seed = seed
        self._rng = np.random.default_rng(seed)

    def reset_seed(self, seed: int | None) -> None:
        """Reset the internal random generator for reproducible runs."""
        self.seed = seed
        self._rng = np.random.default_rng(seed)

    def step(
        self,
        machine: CNCMachine,
        scenario: SimulationScenario | str = SimulationScenario.NORMAL,
    ) -> dict[str, float | str]:
        """Advance sensor readings by one simulation tick based on machine state."""
        active_scenario = (
            scenario
            if isinstance(scenario, SimulationScenario)
            else SimulationScenario(scenario)
        )

        if machine.current_status in (
            MachineState.STOPPED,
            MachineState.IDLE,
            MachineState.MAINTENANCE,
        ):
            return self._step_inactive(machine)

        return self._step_active(machine, active_scenario)

    def _step_inactive(self, machine: CNCMachine) -> dict[str, float | str]:
        """Zero speed/torque, pause tool wear, and gradually cool temperatures."""
        ambient_baseline = AI4I_CALIBRATION["Air temperature [K]"]["mean"]

        # Air temperature drifts slowly back toward room baseline (300.0 K).
        air_temp = machine.air_temperature + 0.12 * (
            ambient_baseline - machine.air_temperature
        )
        air_temp += float(self._rng.normal(0.0, 0.03))
        air_temp = _clamp(
            air_temp,
            AI4I_CALIBRATION["Air temperature [K]"]["min"],
            AI4I_CALIBRATION["Air temperature [K]"]["max"],
        )

        # Process temperature gradually cools toward air temperature without dropping below it.
        cooling_rate = 0.18
        process_temp = machine.process_temperature - cooling_rate * (
            machine.process_temperature - air_temp
        )
        process_temp = max(air_temp, process_temp)

        # Tool wear pauses strictly when inactive.
        tool_wear = machine.tool_wear

        machine.update_sensors(
            air_temperature=air_temp,
            process_temperature=process_temp,
            rotational_speed=0.0,
            torque=0.0,
            tool_wear=tool_wear,
        )
        return machine.to_model_input()

    def _step_active(
        self,
        machine: CNCMachine,
        scenario: SimulationScenario,
    ) -> dict[str, float | str]:
        """Simulate coupled thermal, mechanical, and tool-wear dynamics while running."""
        cfg = _SCENARIO_CONFIGS[scenario]
        speed_factor = (
            machine.speed_factor
            if machine.current_status == MachineState.SLOWED
            else 1.0
        )

        # Tool wear increases only while active; higher load/type factor increases wear rate.
        wear_mult = _TYPE_WEAR_MULTIPLIER.get(machine.machine_type, 1.0)
        wear_step = cfg.wear_rate_per_tick * wear_mult * speed_factor
        wear_step += float(self._rng.uniform(0.0, 0.15)) * speed_factor
        tool_wear = min(
            AI4I_CALIBRATION["Tool wear [min]"]["max"],
            machine.tool_wear + wear_step,
        )

        # Tool wear adds modest cutting resistance (torque), reduced when SLOWED.
        wear_torque_bump = 0.04 * max(0.0, tool_wear - 100.0)
        desired_torque = (cfg.target_torque + wear_torque_bump) * (
            0.80 + 0.20 * speed_factor
        )
        prev_torque = machine.torque if machine.torque > 0.0 else desired_torque
        torque = prev_torque + 0.35 * (desired_torque - prev_torque)
        torque += float(self._rng.normal(0.0, 1.2))
        torque = _clamp(
            torque,
            AI4I_CALIBRATION["Torque [Nm]"]["min"],
            AI4I_CALIBRATION["Torque [Nm]"]["max"],
        )

        # Speed and torque exhibit strong inverse coupling in AI4I (corr = -0.875).
        torque_deviation = torque - AI4I_CALIBRATION["Torque [Nm]"]["mean"]
        coupled_speed_target = (cfg.base_speed - 11.0 * torque_deviation) * speed_factor
        if machine.current_status == MachineState.RUNNING:
            min_speed = AI4I_CALIBRATION["Rotational speed [rpm]"]["min"]
        else:
            # In SLOWED mode, speed can legitimately sit below normal running minimum.
            min_speed = 400.0

        prev_speed = (
            machine.rotational_speed
            if machine.rotational_speed > 0.0
            else coupled_speed_target
        )
        rotational_speed = prev_speed + 0.45 * (coupled_speed_target - prev_speed)
        rotational_speed += float(self._rng.normal(0.0, 12.0 * speed_factor))
        rotational_speed = _clamp(
            rotational_speed,
            min_speed,
            AI4I_CALIBRATION["Rotational speed [rpm]"]["max"],
        )

        # Air temperature moves smoothly toward scenario ambient target.
        air_temp = machine.air_temperature + 0.20 * (
            cfg.ambient_air_temp - machine.air_temperature
        )
        air_temp += float(self._rng.normal(0.0, 0.08))
        air_temp = _clamp(
            air_temp,
            AI4I_CALIBRATION["Air temperature [K]"]["min"],
            AI4I_CALIBRATION["Air temperature [K]"]["max"],
        )

        # Process temperature tracks air temperature + operating thermal offset (~10 K in AI4I).
        load_heat = 0.03 * max(0.0, torque - 40.0) * speed_factor
        effective_delta = cfg.process_delta_temp * (0.70 + 0.30 * speed_factor) + load_heat
        target_process_temp = air_temp + effective_delta
        process_temp = machine.process_temperature + 0.30 * (
            target_process_temp - machine.process_temperature
        )
        process_temp += float(self._rng.normal(0.0, 0.06))
        process_temp = _clamp(
            process_temp,
            air_temp,
            AI4I_CALIBRATION["Process temperature [K]"]["max"],
        )

        machine.update_sensors(
            air_temperature=air_temp,
            process_temperature=process_temp,
            rotational_speed=rotational_speed,
            torque=torque,
            tool_wear=tool_wear,
        )
        return machine.to_model_input()
